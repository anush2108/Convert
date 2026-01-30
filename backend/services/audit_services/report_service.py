# services/audit_services/report_service.py

import asyncio
import concurrent.futures
import io
import logging
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import ibm_db
import pandas as pd

from utils import credentials_store
# ✅ ABSOLUTE ZERO: Import centralized connection function
from connections.db2_connection import get_db2_connection
from services.audit_services.migration_audit_service import get_audit_service

log = logging.getLogger(__name__)

# ---------- Excel engine detection ----------

_EXCEL_ENGINE: Optional[str] = None
try:
    import openpyxl  # noqa: F401
    _EXCEL_ENGINE = "openpyxl"
except Exception:
    try:
        import xlsxwriter  # noqa: F401
        _EXCEL_ENGINE = "xlsxwriter"
    except Exception:
        _EXCEL_ENGINE = None

# Optional: basic logging if root logger has no handlers (in case main.py did not set it)
import sys
if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )

# ---------- Credentials & connections ----------

def _get_migration_creds(source_type: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Expect credentials_store.get_migration_credentials(source_type) to return:
    {
      "source": {... source DB creds ...},
      "target": {... db2 creds ...}
    }
    """
    entry = credentials_store.get_migration_credentials(source_type)
    if not entry:
        raise ValueError(
            f"No stored migration credentials found for {source_type}. "
            f"Expected entry like '{{\"source\": ..., \"target\": ...}}'."
        )
    return entry.get("source", {}), entry.get("target", {})


def _open_mssql_conn(creds: Dict[str, Any]):
    """
    ✅ CENTRALIZED: Fresh pyodbc connection (per worker).
    Uses centralized connection string builder for SSL/TLS compliance.
    """
    import pyodbc
    from connections.sql_connection import build_mssql_connection_string

    server = creds.get("host") or creds.get("server")
    database = creds.get("database")
    user = creds.get("username") or creds.get("user")
    password = creds.get("password")
    port = int(creds.get("port", 1433))
    if not all([server, database, user, password]):
        raise ValueError("Missing MSSQL required credentials (server/database/user/password).")
    
    # ✅ CENTRALIZED: Use centralized connection string builder
    conn_str = build_mssql_connection_string(
        server=server,
        database=database,
        user=user,
        password=password,
        port=port,
        encrypt=creds.get('encrypt', 'no'),
        trust_server_certificate=creds.get('trust_server_certificate', 'yes'),  # Driver 18 compliance
        ssl_cert_path=creds.get('ssl_cert_path')
    )
    conn = pyodbc.connect(conn_str, timeout=60)
    return conn


# Oracle connections now use centralized get_oracle_connection() directly
# No helper function needed - see _oracle_catalog_info() and _oracle_table_details()


# ✅ ABSOLUTE ZERO: Removed local _open_db2_conn() function
# Now using centralized get_db2_connection() context manager from connections.db2_connection
# Note: This function is no longer needed - callers should use get_db2_connection() directly

# ---------- Catalog queries (MSSQL / Oracle / DB2) ----------
def _mssql_catalog_info(creds: Dict[str, Any], schema: str) -> Tuple[Dict[str, int], List[str]]:
    """
    MSSQL dynamic schema support.
    Reads MAXOBJECT, MAXSEQUENCE, MAXVIEW, MAXSYSINDEXES inside the given schema.
    """
    conn = _open_mssql_conn(creds)
    try:
        cur = conn.cursor()

        # TABLES
        cur.execute(
            f"""
            SELECT m.objectname
            FROM {schema}.maxobject m
            INNER JOIN sys.tables t ON t.name = m.objectname COLLATE SQL_Latin1_General_CP1_CI_AS
            INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
            WHERE s.name = ? AND m.isview = 0
            ORDER BY m.objectname
            """,
            (schema,),
        )
        tables = [r[0] for r in cur.fetchall()]

        summary = {"tables": len(tables)}

        # SEQUENCES
        try:
            cur.execute(f"SELECT COUNT(sequencename) FROM {schema}.maxsequence")
            summary["sequences"] = int(cur.fetchone()[0] or 0)
        except Exception:
            summary["sequences"] = 0

        # VIEWS
        cur.execute(
            f"""
            SELECT COUNT(mv.viewname)
            FROM {schema}.maxview mv
            WHERE EXISTS (
                SELECT 1 FROM sys.views v
                WHERE v.name = mv.viewname
            )
            """
        )
        summary["views"] = int(cur.fetchone()[0] or 0)

        # INDEXES
        cur.execute(
            f"""
            SELECT COUNT(mi.name)
            FROM {schema}.maxsysindexes mi
            WHERE EXISTS (
                SELECT 1 FROM sys.indexes i
                WHERE i.name = mi.name COLLATE SQL_Latin1_General_CP1_CI_AS
                AND i.type > 0 AND i.is_hypothetical = 0
            )
            """
        )
        summary["indexes"] = int(cur.fetchone()[0] or 0)

        # TRIGGERS
        cur.execute(
            """
            SELECT COUNT(t.object_id)
            FROM sys.triggers t
            INNER JOIN sys.tables pt ON t.parent_id = pt.object_id
            WHERE pt.name IN (
                SELECT objectname FROM {schema}.maxobject
            )
            """.format(schema=schema)
        )
        summary["triggers"] = int(cur.fetchone()[0] or 0)

        return summary, tables

    finally:
        conn.close()


def _oracle_catalog_info(creds: Dict[str, Any], schema: str) -> Tuple[Dict[str, int], List[str]]:
    """
    Oracle MAXOBJECT/MAXSEQUENCE/MAXSYSINDEXES logic.
    Uses centralized Oracle connection with proper SSL support.
    """
    from connections.oracle_connection import get_oracle_connection
    
    with get_oracle_connection() as conn:
        cur = conn.cursor()
        s = schema.upper()

        # Sequences (prefer MAXSEQUENCE)
        try:
            cur.execute(f"SELECT COUNT(sequencename) FROM {schema}.MAXSEQUENCE")
            seq_count = int(cur.fetchone()[0] or 0)
        except Exception:
            cur.execute("SELECT COUNT(*) FROM ALL_SEQUENCES WHERE SEQUENCE_OWNER = :1", (s,))
            seq_count = int(cur.fetchone()[0] or 0)

        # Views
        cur.execute(
            f"""
            SELECT COUNT(mv.viewname)
            FROM {schema}.MAXVIEW mv
            WHERE EXISTS (
                SELECT 1 FROM ALL_VIEWS v
                WHERE v.OWNER = :1 AND v.VIEW_NAME = mv.VIEWNAME
            )
        """,
            (s,),
        )
        view_count = int(cur.fetchone()[0] or 0)

        # Indexes
        cur.execute(
            f"""
            SELECT COUNT(mi.name)
            FROM {schema}.MAXSYSINDEXES mi
            WHERE EXISTS (
                SELECT 1 FROM ALL_INDEXES i
                WHERE i.OWNER = :1 AND i.INDEX_NAME = mi.NAME
                AND i.INDEX_TYPE NOT LIKE '%LOB%'
                AND i.GENERATED = 'N'
            )
        """,
            (s,),
        )
        idx_count = int(cur.fetchone()[0] or 0)

        # Triggers
        cur.execute(
            f"""
            SELECT COUNT(t.trigger_name)
            FROM ALL_TRIGGERS t
            WHERE t.OWNER = :1
            AND t.TABLE_NAME IN (SELECT objectname FROM {schema}.MAXOBJECT)
        """,
            (s,),
        )
        trig_count = int(cur.fetchone()[0] or 0)

        # Tables list
        cur.execute(
            f"""
            SELECT m.objectname
            FROM {schema}.MAXOBJECT m
            WHERE m.isview = 0
            AND EXISTS (
                SELECT 1 FROM ALL_TABLES t
                WHERE t.OWNER = :1 AND t.TABLE_NAME = m.OBJECTNAME
            )
            ORDER BY m.objectname
        """,
            (s,),
        )
        tables = [r[0] for r in cur.fetchall()]

        summary = {
            "tables": len(tables),
            "sequences": seq_count,
            "views": view_count,
            "indexes": idx_count,
            "triggers": trig_count,
        }
        return summary, tables


def _db2_catalog_info(creds: Dict[str, Any], schema: str) -> Tuple[Dict[str, int], List[str]]:
    """
    ✅ ABSOLUTE ZERO: DB2 SYSCAT queries using centralized connection.
    """
    # ✅ ABSOLUTE ZERO: Use centralized connection context manager
    with get_db2_connection() as conn:
        s = schema.upper()
        summary: Dict[str, int] = {}

        stmt = ibm_db.exec_immediate(
            conn, f"SELECT COUNT(*) FROM SYSCAT.TABLES WHERE TABSCHEMA = '{s}' AND TYPE = 'T'"
        )
        summary["tables"] = int(ibm_db.fetch_tuple(stmt)[0] or 0)

        stmt = ibm_db.exec_immediate(
            conn, f"SELECT COUNT(*) FROM SYSCAT.SEQUENCES WHERE SEQSCHEMA = '{s}'"
        )
        summary["sequences"] = int(ibm_db.fetch_tuple(stmt)[0] or 0)

        stmt = ibm_db.exec_immediate(
            conn, f"SELECT COUNT(*) FROM SYSCAT.VIEWS WHERE VIEWSCHEMA = '{s}'"
        )
        summary["views"] = int(ibm_db.fetch_tuple(stmt)[0] or 0)

        stmt = ibm_db.exec_immediate(
            conn, f"SELECT COUNT(*) FROM SYSCAT.INDEXES WHERE INDSCHEMA = '{s}'"
        )
        summary["indexes"] = int(ibm_db.fetch_tuple(stmt)[0] or 0)

        stmt = ibm_db.exec_immediate(
            conn, f"SELECT COUNT(*) FROM SYSCAT.TRIGGERS WHERE TRIGSCHEMA = '{s}'"
        )
        summary["triggers"] = int(ibm_db.fetch_tuple(stmt)[0] or 0)

        # Table names
        stmt = ibm_db.exec_immediate(
            conn,
            f"SELECT TABNAME FROM SYSCAT.TABLES "
            f"WHERE TABSCHEMA = '{s}' AND TYPE = 'T' ORDER BY TABNAME",
        )
        tables: List[str] = []
        row = ibm_db.fetch_tuple(stmt)
        while row:
            tables.append(row[0])
            row = ibm_db.fetch_tuple(stmt)

        return summary, tables

# ---------- Per-table row/column counting + retry ----------

def _count_table_rows_cols_once(
    db_type: str, creds: Dict[str, Any], schema: str, table: str
) -> Tuple[Optional[int], Optional[int]]:
    """Single attempt to count rows and columns; exceptions are propagated."""
    if db_type in ("mssql", "sqlserver"):
        conn = _open_mssql_conn(creds)
        try:
            cur = conn.cursor()
            full = f"[{schema}].[{table}]"
            cur.execute(f"SELECT COUNT(*) FROM {full}")
            rows = int(cur.fetchone()[0])
            cur.execute(
                """
                SELECT COUNT(*)
                FROM sys.columns c
                JOIN sys.tables t ON c.object_id = t.object_id
                JOIN sys.schemas s ON t.schema_id = s.schema_id
                WHERE s.name = %s AND t.name = %s
            """,
                (schema, table),
            )
            cols = int(cur.fetchone()[0])
            return rows, cols
        finally:
            conn.close()

    if db_type == "oracle":
        from connections.oracle_connection import get_oracle_connection
        
        with get_oracle_connection() as conn:
            cur = conn.cursor()
            full = f'"{schema.upper()}"."{table.upper()}"'
            cur.execute(f"SELECT COUNT(*) FROM {full}")
            rows = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM ALL_TAB_COLUMNS WHERE OWNER = :1 AND TABLE_NAME = :2",
                (schema.upper(), table.upper()),
            )
            cols = int(cur.fetchone()[0])
            return rows, cols

    if db_type == "db2":
        # ✅ ABSOLUTE ZERO: Use centralized connection context manager
        with get_db2_connection() as conn:
            s = schema.upper()
            full = f"{s}.{table.upper()}"
            stmt = ibm_db.exec_immediate(conn, f"SELECT COUNT(*) FROM {full}")
            rows = int(ibm_db.fetch_tuple(stmt)[0] or 0)
            stmt2 = ibm_db.exec_immediate(
                conn,
                f"SELECT COUNT(*) FROM SYSCAT.COLUMNS "
                f"WHERE TABSCHEMA = '{s}' AND TABNAME = '{table.upper()}'",
            )
            cols = int(ibm_db.fetch_tuple(stmt2)[0] or 0)
            return rows, cols

    raise ValueError(f"Unsupported db_type: {db_type}")


def _count_table_rows_cols(
    db_type: str, creds: Dict[str, Any], schema: str, table: str
) -> Tuple[Optional[int], Optional[int]]:
    """
    Returns (rows, cols) or (None, None) on failure.
    Retries automatically for transient/connection errors.
    """
    max_attempts = 3
    backoff_base = 0.5
    for attempt in range(1, max_attempts + 1):
        try:
            return _count_table_rows_cols_once(db_type, creds, schema, table)
        except Exception as e:
            log.error(
                "Counting failed for %s.%s on %s (attempt %d/%d): %s",
                schema,
                table,
                db_type,
                attempt,
                max_attempts,
                e,
            )
            if attempt == max_attempts:
                return None, None
            time.sleep(backoff_base * attempt)

# ---------- Helper: pull failed objects from CouchDB audit ----------

def _collect_failed_objects_from_audit(audit_doc_id: Optional[str]) -> List[Dict[str, Any]]:
    """
    Flatten failure information from migration_audit_service audit document.
    Returns list[{object_type, object_name, status_tick, status_text, cause, extra}].
    """
    if not audit_doc_id:
        return []

    try:
        audit_service = get_audit_service()
        doc = audit_service.get_audit_document(audit_doc_id)
        if not doc:
            return []

        failed: List[Dict[str, Any]] = []
        for obj_type in ["tables", "sequences", "triggers", "views", "indexes"]:
            res = doc.get("results", {}).get(obj_type, {})
            for err in res.get("error", []):
                cause_parts = []
                if err.get("error_stage"):
                    cause_parts.append(f"Stage: {err['error_stage']}")
                if err.get("error_reason"):
                    cause_parts.append(f"Reason: {err['error_reason']}")
                cause = " | ".join(cause_parts) if cause_parts else "Unknown"
                failed.append(
                    {
                        "object_type": obj_type,
                        "object_name": err.get("object_name"),
                        "status_tick": "⚠️",
                        "status_text": "MIGRATION ERROR",
                        "cause": cause,
                        "error_time": err.get("error_time"),
                    }
                )
        return failed
    except Exception as e:
        log.error("Failed to load audit failures for %s: %s", audit_doc_id, e)
        return []

# ---------- Public async APIs ----------

async def generate_detailed_report(
    source_type: str,
    source_schema: str,
    target_schema: str,
    options: Dict[str, Any],
) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, _generate_report_sync, source_type, source_schema, target_schema, options
    )


async def generate_excel_report(
    source_type: str,
    source_schema: str,
    target_schema: str,
    options: Dict[str, Any],
) -> Tuple[bytes, str]:
    loop = asyncio.get_running_loop()
    report = await loop.run_in_executor(
        None, _generate_report_sync, source_type, source_schema, target_schema, options
    )
    xlsx_bytes = _build_excel_bytes(report)
    filename = (
        f"migration_report_{source_type}_{source_schema}_to_db2_"
        f"{target_schema}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    )
    return xlsx_bytes, filename

# ---------- Core sync generator ----------

def _generate_report_sync(
    source_type: str,
    source_schema: str,
    target_schema: str,
    options: Dict[str, Any],
) -> Dict[str, Any]:
    start = time.time()
    src_type = source_type.lower()
    src_schema = source_schema
    tgt_schema = target_schema

    audit_doc_id: Optional[str] = options.get("audit_doc_id")

    log.info(
        "Starting migration report | source_type=%s source_schema=%s target_schema=%s audit_doc=%s",
        src_type,
        src_schema,
        tgt_schema,
        audit_doc_id,
    )

    # Credentials
    src_creds, tgt_creds = _get_migration_creds(src_type)

    # Catalogs
    if src_type in ("mssql", "sqlserver"):
        src_summary, src_tables = _mssql_catalog_info(src_creds, src_schema)
    elif src_type == "oracle":
        src_summary, src_tables = _oracle_catalog_info(src_creds, src_schema)
    else:
        raise ValueError("Unsupported source type: " + src_type)

    tgt_summary, tgt_tables = _db2_catalog_info(tgt_creds, tgt_schema)

    log.info("Source catalog summary: %s", src_summary)
    log.info("Target catalog summary: %s", tgt_summary)
    log.info("Source tables discovered: %d", len(src_tables))
    log.info("Target tables discovered: %d", len(tgt_tables))

    # Summary comparison by object type with mismatch counts
    summary_comparison: Dict[str, Dict[str, Any]] = {}
    for key in ("tables", "sequences", "views", "indexes", "triggers"):
        s_val = int(src_summary.get(key, 0))
        t_val = int(tgt_summary.get(key, 0))
        match = s_val == t_val
        diff = abs(s_val - t_val)
        if diff == 0:
            missing_side = None
        else:
            missing_side = "target" if s_val > t_val else "source"
        status = "✅ MATCH" if match else "⚠️ MISMATCH"
        summary_comparison[key] = {
            "source": s_val,
            "target": t_val,
            "match": match,
            "status": status,
            "missing_count": diff,
            "missing_side": missing_side,
        }
        
            # Log object-type summary comparison
    for obj_type, vals in summary_comparison.items():
        log.info(
            "OBJECT_SUMMARY | type=%s source_count=%s target_count=%s status=%s missing_count=%s missing_side=%s",
            obj_type,
            vals["source"],
            vals["target"],
            vals["status"],
            vals["missing_count"],
            vals["missing_side"],
        )


    # Per-table details
    tgt_set_lower = {t.lower() for t in (tgt_tables or [])}
    details: List[Dict[str, Any]] = []
    failed_from_comparison: List[Dict[str, Any]] = []

    def worker(tbl_name: str) -> Dict[str, Any]:
        thread_name = threading.current_thread().name
        log.debug("Worker started for table=%s on thread=%s", tbl_name, thread_name)

        src_rows, src_cols = _count_table_rows_cols(src_type, src_creds, src_schema, tbl_name)

        candidate = None
        lower = tbl_name.lower()
        if lower in tgt_set_lower:
            for t in tgt_tables:
                if t.lower() == lower:
                    candidate = t
                    break

        tgt_rows: Optional[int] = None
        tgt_cols: Optional[int] = None
        if candidate:
            tgt_rows, tgt_cols = _count_table_rows_cols("db2", tgt_creds, tgt_schema, candidate)

        if candidate is None:
            status = "⚠️ MISSING_ON_TARGET"
            cause = "Table does not exist in target schema"
        else:
            if src_rows is None or tgt_rows is None:
                status = "❓ UNKNOWN"
                cause = "Row count could not be determined for source or target"
            elif src_rows == tgt_rows and src_cols == tgt_cols:
                status = "✅ MATCH"
                cause = ""
            else:
                status = "⚠️ ROWS/COLS MISMATCH"
                cause = (
                    f"Rows/columns differ "
                    f"(source_rows={src_rows}, target_rows={tgt_rows}, "
                    f"source_cols={src_cols}, target_cols={tgt_cols})"
                )

        
        
        log.info(
            "TABLE_COMPARISON | source=%s.%s rows=%s cols=%s | target=%s.%s rows=%s cols=%s | status=%s cause=%s",
            src_schema,
            tbl_name,
            src_rows,
            src_cols,
            tgt_schema,
            candidate or "<missing>",
            tgt_rows,
            tgt_cols,
            status,
            cause,
        )


        return {
            "table_name": tbl_name,
            "source_rows": src_rows,
            "source_columns": src_cols,
            "target_table": candidate,
            "target_rows": tgt_rows,
            "target_columns": tgt_cols,
            "status": status,
            "status_cause": cause,
        }

    max_workers = min(12, max(1, len(src_tables)))
    log.info("Launching ThreadPoolExecutor with max_workers=%d", max_workers)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(worker, tbl): tbl for tbl in src_tables}
        for fut in concurrent.futures.as_completed(futures):
            tbl = futures[fut]
            try:
                row = fut.result()
                details.append(row)
                if row["status"] != "✅ MATCH":
                    failed_from_comparison.append(
                        {
                            "object_type": "tables",
                            "object_name": row["table_name"],
                            "status_tick": "⚠️",
                            "status_text": row["status"],
                            "cause": row.get("status_cause", ""),
                        }
                    )
            except Exception as e:
                log.exception("Worker failed for table %s: %s", tbl, e)
                err_row = {
                    "table_name": tbl,
                    "source_rows": None,
                    "source_columns": None,
                    "target_table": None,
                    "target_rows": None,
                    "target_columns": None,
                    "status": "ERROR",
                    "status_cause": str(e),
                }
                details.append(err_row)
                failed_from_comparison.append(
                    {
                        "object_type": "tables",
                        "object_name": tbl,
                        "status_tick": "⚠️",
                        "status_text": "ERROR",
                        "cause": str(e),
                    }
                )

    # Grand totals
    source_total_rows = sum((d.get("source_rows") or 0) for d in details)
    target_total_rows = sum((d.get("target_rows") or 0) for d in details)
    rows_match = source_total_rows == target_total_rows

    # Grand total columns
    source_total_columns = sum((d.get("source_columns") or 0) for d in details)
    target_total_columns = sum((d.get("target_columns") or 0) for d in details)
    columns_match = source_total_columns == target_total_columns

    runtime = time.time() - start
    overall_ok = (
        all(v["match"] for v in summary_comparison.values())
        and rows_match
        and columns_match
    )
    overall_status = "✅ MIGRATION OK" if overall_ok else "⚠️ REVIEW REQUIRED"

    # Where to review
    review_reasons: List[str] = []
    for key, val in summary_comparison.items():
        if not val["match"]:
            review_reasons.append(f"{key}_count_mismatch")

    bad_tables = [
        d
        for d in details
        if d.get("status") in ("⚠️ ROWS/COLS MISMATCH", "❓ UNKNOWN", "ERROR", "⚠️ MISSING_ON_TARGET")
    ]
    if bad_tables:
        review_reasons.append("table_content_mismatch_or_unknown")

    # Merge failures from audit + comparison
    failed_from_audit = _collect_failed_objects_from_audit(audit_doc_id)
    failed_objects: List[Dict[str, Any]] = []
    failed_objects.extend(failed_from_comparison)
    failed_objects.extend(failed_from_audit)

    
    log.info(
        "REPORT_SUMMARY | source_total_rows=%s target_total_rows=%s rows_match=%s "
        "source_total_columns=%s target_total_columns=%s columns_match=%s "
        "overall_status=%s runtime=%.2fs review_reasons=%s failed_objects=%d",
        source_total_rows,
        target_total_rows,
        rows_match,
        source_total_columns,
        target_total_columns,
        columns_match,
        overall_status,
        runtime,
        review_reasons,
        len(failed_objects),
    )


    report: Dict[str, Any] = {
        "metadata": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "runtime_seconds": round(runtime, 2),
            "source": {"type": src_type, "schema": src_schema},
            "target": {"type": "db2", "schema": tgt_schema},
            "tables_scanned": len(details),
            "review_reasons": review_reasons,
            "audit_doc_id": audit_doc_id,
            "failed_object_count": len(failed_objects),
        },
        "summary_comparison": summary_comparison,
        "details": details,
        "failed_objects": failed_objects,
        "grand_totals": {
            "source_total_rows": source_total_rows,
            "target_total_rows": target_total_rows,
            "rows_match": rows_match,
            "source_total_columns": source_total_columns,
            "target_total_columns": target_total_columns,
            "columns_match": columns_match,
        },
        "overall_status": overall_status,
    }
    return report

# ---------- Excel builder ----------

def _build_excel_bytes(report: Dict[str, Any]) -> bytes:
    if _EXCEL_ENGINE is None:
        raise RuntimeError(
            "No Excel writer engine found. Install one of:\n"
            "  pip install openpyxl\n"
            "or\n"
            "  pip install XlsxWriter\n"
            "Then restart the app and retry."
        )

    meta = report.get("metadata", {})
    grand = report.get("grand_totals", {})
    summary = report.get("summary_comparison", {})
    src = meta.get("source", {})
    tgt = meta.get("target", {})
    review_reasons = meta.get("review_reasons", [])
    review_text = ", ".join(review_reasons) if review_reasons else "None"
    failed_objects = report.get("failed_objects", [])

    # 1) Compact sheet
    compact_rows = [
        ["source db", src.get("type"), "", "target db", tgt.get("type")],
        ["source schema", src.get("schema"), "", "target schema", tgt.get("schema")],
        ["overall status", report.get("overall_status"), "", "review reasons", review_text],
        ["failed objects", meta.get("failed_object_count", 0), "", "audit doc", meta.get("audit_doc_id")],
        ["source table count", summary.get("tables", {}).get("source", 0), "",
         "target table count", summary.get("tables", {}).get("target", 0)],
        ["source seq", summary.get("sequences", {}).get("source", 0), "",
         "target seq", summary.get("sequences", {}).get("target", 0)],
        ["source views", summary.get("views", {}).get("source", 0), "",
         "target views", summary.get("views", {}).get("target", 0)],
        ["source indexes", summary.get("indexes", {}).get("source", 0), "",
         "target indexes", summary.get("indexes", {}).get("target", 0)],
        ["source triggers", summary.get("triggers", {}).get("source", 0), "",
         "target triggers", summary.get("triggers", {}).get("target", 0)],
        [],
    ]

    details = report.get("details", [])

    # Grand total rows and columns (first visible table)
    compact_rows.append(
        [
            "total_row_source_count",
            grand.get("source_total_rows", 0),
            "",
            "total_row_target_count",
            grand.get("target_total_rows", 0),
        ]
    )
    compact_rows.append(
        [
            "total_column_source_count",
            grand.get("source_total_columns", 0),
            "",
            "total_column_target_count",
            grand.get("target_total_columns", 0),
        ]
    )

    # Per-table row + column counts
    compact_rows.append(
        ["table_name", "source_rows", "source_columns", "target_rows", "target_columns"]
    )
    for d in details:
        compact_rows.append(
            [
                d.get("table_name"),
                d.get("source_rows"),
                d.get("source_columns"),
                d.get("target_rows"),
                d.get("target_columns"),
            ]
        )

    df_compact = pd.DataFrame(compact_rows)

    # 2) Summary sheet – include match flag and missing counts
    summary_rows: List[Dict[str, Any]] = []
    for obj_type, vals in summary.items():
        tick = "✅" if vals["match"] else "⚠️"
        if vals["missing_count"] and vals["missing_side"]:
            missing_text = f"{vals['missing_count']} missing on {vals['missing_side']}"
        else:
            missing_text = ""
        summary_rows.append(
            {
                "object_type": obj_type.upper(),
                "source_count": vals["source"],
                "target_count": vals["target"],
                "status_tick": tick,
                "status_text": vals["status"],
                "missing_count": vals["missing_count"],
                "missing_side": vals["missing_side"],
                "missing_info": missing_text,
            }
        )
    df_summary = pd.DataFrame(summary_rows)

    # 3) Table details
    df_details = pd.DataFrame(details)
    if not df_details.empty:
        df_details["status_tick"] = df_details["status"].apply(
            lambda s: "✅" if s == "✅ MATCH" else "⚠️"
        )

    # 4) Failed objects sheet
    df_failed = pd.DataFrame(failed_objects)
    if not df_failed.empty:
        cols = [
            "object_type",
            "object_name",
            "status_tick",
            "status_text",
            "cause",
            "error_time",
        ]
        df_failed = df_failed.reindex(columns=[c for c in cols if c in df_failed.columns])

    # 5) Metadata
    df_meta = pd.DataFrame(
        [
            ["Generated At", meta.get("generated_at")],
            ["Runtime Seconds", meta.get("runtime_seconds")],
            ["Source", f"{src.get('type')} / {src.get('schema')}"],
            ["Target", f"{tgt.get('type')} / {tgt.get('schema')}"],
            ["Tables Scanned", meta.get("tables_scanned", 0)],
            ["Source detailed total rows", grand.get("source_total_rows", 0)],
            ["Target detailed total rows", grand.get("target_total_rows", 0)],
            ["Source detailed total columns", grand.get("source_total_columns", 0)],
            ["Target detailed total columns", grand.get("target_total_columns", 0)],
            ["Rows match", grand.get("rows_match", False)],
            ["Columns match", grand.get("columns_match", False)],
            ["Overall status", report.get("overall_status")],
            ["Review reasons", review_text],
            ["Failed objects", meta.get("failed_object_count", 0)],
            ["Audit document id", meta.get("audit_doc_id")],
        ],
        columns=["property", "value"],
    )

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine=_EXCEL_ENGINE) as writer:
        df_compact.to_excel(writer, sheet_name="CompactSummary", index=False, header=False)
        df_meta.to_excel(writer, sheet_name="Metadata", index=False)
        df_summary.to_excel(writer, sheet_name="Summary", index=False)
        df_details.to_excel(writer, sheet_name="TableDetails", index=False)
        if not df_failed.empty:
            df_failed.to_excel(writer, sheet_name="FailedObjects", index=False)
    buf.seek(0)
    return buf.read()