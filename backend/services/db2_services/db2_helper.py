# services/db2_services/db2_helper.py
"""
DB2 helper utilities for migration dependency validation.

This file provides:
- DB2Helper class for connection, table/column checks and schema introspection
- Convenience wrapper functions for single / batch checks
- Robust table-name extraction from DDL with optional stripping of conversion-introduced
  target_schema prefixes (e.g. MAXIMO_TEST123_siteauth -> SITEAUTH).
- validate_object_dependencies which uses the extractor and performs batch existence checks.

UPDATED: Validations now check for BOTH Tables ('T') and Views ('V') to support view-on-view dependencies.

✅ ABSOLUTE ZERO STANDARD: Uses centralized get_db2_connection() context manager
"""

import ibm_db
import logging
import re
from typing import Set, List, Dict, Optional, Tuple, Any

# ✅ ABSOLUTE ZERO: Import centralized connection function
from connections.db2_connection import get_db2_connection

logger = logging.getLogger(__name__)


class DB2Helper:
    """
    ✅ ABSOLUTE ZERO: Helper class for DB2 database operations and validations.
    No longer caches connections - uses centralized context manager for each operation.
    """

    def __init__(self, db2_credentials: dict, target_schema: Optional[str] = None):
        self.db2_credentials = db2_credentials
        self.target_schema = target_schema.upper() if target_schema else None
        # ✅ REMOVED: self._connection_cache (no longer needed)
        self._table_cache: Dict[str, bool] = {}
        self._column_cache: Dict[str, Set[str]] = {}

    # ---------------------
    # Schema / name helpers
    # ---------------------
    def validate_schema_name(self, schema: Optional[str]) -> str:
        """Validate and normalize a schema name (use stored target_schema as fallback)"""
        if not schema or not str(schema).strip():
            if self.target_schema:
                logger.warning("⚠️ Empty schema provided; using stored target schema: %s", self.target_schema)
                return self.target_schema
            raise ValueError("Schema name cannot be empty")
        normalized = str(schema).strip().upper()
        logger.debug("🎯 Using schema: %s", normalized)
        return normalized

    # ---------------------
    # Table/View existence checks
    # ---------------------
    def check_table_exists(self, schema: str, table_name: str) -> bool:
        """
        ✅ ABSOLUTE ZERO: Check whether a single object (Table OR View) exists in SYSCAT.TABLES.
        Updated to check TYPE IN ('T', 'V').
        """
        try:
            validated_schema = self.validate_schema_name(schema)
            validated_table = table_name.upper().strip()
            cache_key = f"{validated_schema}.{validated_table}"

            if cache_key in self._table_cache:
                logger.debug("🔍 Object check cached: %s -> %s", cache_key, self._table_cache[cache_key])
                return self._table_cache[cache_key]

            # ✅ ABSOLUTE ZERO: Use centralized connection context manager
            with get_db2_connection() as conn:
                # FIX: Check for 'T' (Table) OR 'V' (View)
                sql = """
                    SELECT COUNT(*) AS TABLE_COUNT
                    FROM SYSCAT.TABLES
                    WHERE TABSCHEMA = ? AND TABNAME = ? AND TYPE IN ('T', 'V')
                """
                stmt = ibm_db.prepare(conn, sql)
                ibm_db.bind_param(stmt, 1, validated_schema)
                ibm_db.bind_param(stmt, 2, validated_table)
                ibm_db.execute(stmt)
                row = ibm_db.fetch_assoc(stmt)
                exists = bool(row and int(row.get('TABLE_COUNT', 0)) > 0)
                self._table_cache[cache_key] = exists
                logger.info("🔍 Object %s.%s exists: %s", validated_schema, validated_table, exists)
                return exists
        except Exception as e:
            logger.error("❌ Error checking object existence %s.%s: %s", schema, table_name, e)
            return False

    def check_multiple_tables_exist(self, schema: str, table_names: List[str]) -> Dict[str, bool]:
        """
        ✅ ABSOLUTE ZERO: Batch-check multiple object names (Tables OR Views).
        Returns a dict mapping UPPER(name) -> bool.
        """
        try:
            validated_schema = self.validate_schema_name(schema)
            if not table_names:
                logger.warning("⚠️ Empty object list passed to batch checker")
                return {}

            results: Dict[str, bool] = {}
            uncached: List[str] = []

            for t in table_names:
                tn = t.upper().strip()
                key = f"{validated_schema}.{tn}"
                if key in self._table_cache:
                    results[tn] = self._table_cache[key]
                else:
                    uncached.append(tn)

            if uncached:
                # ✅ ABSOLUTE ZERO: Use centralized connection context manager
                with get_db2_connection() as conn:
                    placeholders = ','.join(['?' for _ in uncached])
                    # FIX: Check for 'T' (Table) OR 'V' (View)
                    sql = f"""
                        SELECT TABNAME FROM SYSCAT.TABLES
                        WHERE TABSCHEMA = ? AND TABNAME IN ({placeholders}) AND TYPE IN ('T', 'V')
                    """
                    stmt = ibm_db.prepare(conn, sql)
                    ibm_db.bind_param(stmt, 1, validated_schema)
                    for idx, tn in enumerate(uncached, start=2):
                        ibm_db.bind_param(stmt, idx, tn)
                    ibm_db.execute(stmt)

                    existing = set()
                    while row := ibm_db.fetch_assoc(stmt):
                        if row and 'TABNAME' in row and row['TABNAME']:
                            existing.add(row['TABNAME'].upper())

                    for tn in uncached:
                        exists = tn in existing
                        results[tn] = exists
                        self._table_cache[f"{validated_schema}.{tn}"] = exists

            logger.info("🔍 Batch dependency check for %d objects in %s: %d exist", len(table_names), validated_schema, sum(results.values()))
            return results
        except Exception as e:
            logger.error("❌ Error during batch object existence check for schema %s: %s", schema, e)
            # fallback to per-table checks (slower)
            return {t.upper(): self.check_table_exists(schema, t) for t in table_names}

    # ---------------------
    # Column checks
    # ---------------------
    def check_table_columns_exist(self, schema: str, table_name: str, column_names: List[str]) -> Dict[str, bool]:
        """✅ ABSOLUTE ZERO: Return mapping UPPER(column) -> bool indicating column existence."""
        try:
            validated_schema = self.validate_schema_name(schema)
            validated_table = table_name.upper().strip()
            cache_key = f"{validated_schema}.{validated_table}"

            if cache_key in self._column_cache:
                cols = self._column_cache[cache_key]
                return {c.upper(): (c.upper() in cols) for c in column_names}

            # ✅ ABSOLUTE ZERO: Use centralized connection context manager
            with get_db2_connection() as conn:
                # SYSCAT.COLUMNS works for both Tables and Views
                sql = """
                    SELECT COLNAME FROM SYSCAT.COLUMNS
                    WHERE TABSCHEMA = ? AND TABNAME = ?
                """
                stmt = ibm_db.prepare(conn, sql)
                ibm_db.bind_param(stmt, 1, validated_schema)
                ibm_db.bind_param(stmt, 2, validated_table)
                ibm_db.execute(stmt)
                existing = set()
                while row := ibm_db.fetch_assoc(stmt):
                    if row and 'COLNAME' in row and row['COLNAME']:
                        existing.add(row['COLNAME'].upper())
                self._column_cache[cache_key] = existing
                results = {c.upper(): (c.upper() in existing) for c in column_names}
                logger.info("🔍 Column check for %s.%s: %d/%d exist", validated_schema, validated_table, sum(results.values()), len(column_names))
                return results
        except Exception as e:
            logger.error("❌ Error checking columns for %s.%s: %s", schema, table_name, e)
            return {c.upper(): False for c in column_names}

    # ---------------------
    # List tables in schema
    # ---------------------
    def get_all_tables_in_schema(self, schema: str) -> Set[str]:
        """✅ ABSOLUTE ZERO: Return set of table/view names (UPPER) in the schema."""
        try:
            validated_schema = self.validate_schema_name(schema)
            # ✅ ABSOLUTE ZERO: Use centralized connection context manager
            with get_db2_connection() as conn:
                # Updated to return Tables and Views to be consistent
                sql = """
                    SELECT TABNAME FROM SYSCAT.TABLES
                    WHERE TABSCHEMA = ? AND TYPE IN ('T', 'V')
                    ORDER BY TABNAME
                """
                stmt = ibm_db.prepare(conn, sql)
                ibm_db.bind_param(stmt, 1, validated_schema)
                ibm_db.execute(stmt)
                res = set()
                while row := ibm_db.fetch_assoc(stmt):
                    if row and 'TABNAME' in row and row['TABNAME']:
                        res.add(row['TABNAME'].upper())
                logger.info("📋 Found %d objects (tables/views) in schema %s", len(res), validated_schema)
                return res
        except Exception as e:
            logger.error("❌ Error listing objects for schema %s: %s", schema, e)
            return set()

    # ---------------------
    # Schema existence
    # ---------------------
    def check_schema_exists(self, schema: str) -> bool:
        """✅ ABSOLUTE ZERO: Return True if the schema exists in SYSCAT.SCHEMATA"""
        try:
            validated_schema = self.validate_schema_name(schema)
            # ✅ ABSOLUTE ZERO: Use centralized connection context manager
            with get_db2_connection() as conn:
                sql = "SELECT COUNT(*) AS SCHEMA_COUNT FROM SYSCAT.SCHEMATA WHERE SCHEMANAME = ?"
                stmt = ibm_db.prepare(conn, sql)
                ibm_db.bind_param(stmt, 1, validated_schema)
                ibm_db.execute(stmt)
                row = ibm_db.fetch_assoc(stmt)
                exists = bool(row and int(row.get('SCHEMA_COUNT', 0)) > 0)
                logger.info("🏗️ Schema %s exists: %s", validated_schema, exists)
                return exists
        except Exception as e:
            logger.error("❌ Error checking schema existence %s: %s", schema, e)
            return False


# ---------------------
# Convenience functions (module-level)
# ✅ ABSOLUTE ZERO: No longer need close_connection() calls
# ---------------------
def check_table_exists_in_db2(db2_credentials: dict, target_schema: str, table_name: str) -> bool:
    """✅ ABSOLUTE ZERO: Check if table exists using centralized connection."""
    if not target_schema or not str(target_schema).strip():
        raise ValueError("Target schema must be provided")
    helper = DB2Helper(db2_credentials, target_schema)
    return helper.check_table_exists(target_schema, table_name)


def check_multiple_tables_exist_in_db2(db2_credentials: dict, target_schema: str, table_names: List[str]) -> Dict[str, bool]:
    """✅ ABSOLUTE ZERO: Batch check tables using centralized connection."""
    if not target_schema or not str(target_schema).strip():
        raise ValueError("Target schema must be provided")
    helper = DB2Helper(db2_credentials, target_schema)
    return helper.check_multiple_tables_exist(target_schema, table_names)


def check_target_schema_exists(db2_credentials: dict, target_schema: str) -> bool:
    """✅ ABSOLUTE ZERO: Check if schema exists using centralized connection."""
    if not target_schema or not str(target_schema).strip():
        raise ValueError("Target schema must be provided")
    helper = DB2Helper(db2_credentials, target_schema)
    return helper.check_schema_exists(target_schema)


# ---------------------
# DDL table-name extraction & normalization
# ---------------------
def extract_table_names_from_ddl(ddl: str, object_type: str, target_schema: Optional[str] = None) -> List[str]:
    """
    Extract referenced table names from DDL.
    - object_type: 'views', 'indexes', 'triggers', etc.
    - target_schema: optional; if conversion prefixed tokens with TARGETSCHEMA_, this attempts to strip it.
    Returns list of UPPER table names (no schema prefix).
    """

    table_names: List[str] = []
    if not ddl or not str(ddl).strip():
        logger.warning("⚠️ Empty DDL provided for extraction")
        return table_names

    ddl_clean = str(ddl).strip()
    # Keywords that should not be considered table names
    SQL_KEYWORDS = {
        'ASC', 'DESC', 'COMPRESS', 'YES', 'NO', 'ON', 'OFF', 'UNIQUE',
        'INDEX', 'CREATE', 'TABLE', 'PRIMARY', 'KEY', 'FOREIGN',
        'CONSTRAINT', 'NOT', 'NULL', 'DEFAULT', 'CHECK', 'BEFORE', 'AFTER',
        'INSERT', 'UPDATE', 'DELETE', 'SELECT', 'FROM', 'WHERE', 'ORDER', 'BY',
        'GROUP', 'HAVING', 'UNION', 'JOIN', 'LEFT', 'RIGHT', 'INNER', 'OUTER',
        'WITH', 'AS', 'AND', 'OR', 'IN', 'EXISTS', 'BETWEEN', 'LIKE', 'IS', 'VALUES'
    }

    logger.info("🔍 EXTRACTING TABLE REFERENCES FROM %s DDL", object_type.upper())
    # logger.debug("📄 DDL (first 500 chars): %s", ddl_clean[:500])

    def _normalize_and_strip_prefix(candidate: Optional[str]) -> Optional[str]:
        if not candidate:
            return None
        name = candidate.strip().upper()
        if target_schema:
            prefix = f"{target_schema.upper()}_"
            if name.startswith(prefix):
                stripped = name[len(prefix):]
                # sanity: ensure looks like identifier
                if re.match(r'^[A-Z][A-Z0-9_]*$', stripped):
                    logger.debug("↪ Stripped conversion prefix: %s -> %s", name, stripped)
                    return stripped
        return name

    # Triggers: look for ON <schema?>.<table> (take table)
    if object_type == "triggers":
        trigger_patterns = [
            r'(?:BEFORE|AFTER|INSTEAD\s+OF)\s+(?:INSERT|UPDATE|DELETE|INSERT\s+OR\s+UPDATE|UPDATE\s+OR\s+DELETE|INSERT\s+OR\s+UPDATE\s+OR\s+DELETE)\s+ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
            r'^.*?ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)(?:\s+REFERENCING|\s+FOR\s+EACH)',
        ]
        for pattern in trigger_patterns:
            matches = re.findall(pattern, ddl_clean, re.IGNORECASE | re.DOTALL)
            logger.debug("Trigger pattern `%s` matches=%d", pattern, len(matches))
            for m in matches:
                if isinstance(m, tuple):
                    # tuple of (schema?, table?) - pick last non-empty
                    table = None
                    for part in reversed(m):
                        if part and part.strip():
                            table = part.strip()
                            break
                else:
                    table = m
                normalized = _normalize_and_strip_prefix(table)
                if normalized and normalized not in SQL_KEYWORDS and normalized not in table_names:
                    table_names.append(normalized)

    # Views: extract FROM / JOIN tokens
    elif object_type == "views":
        patterns = [
            r'FROM\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
            r'JOIN\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
            r'LEFT\s+JOIN\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
            r'RIGHT\s+JOIN\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
            r'INNER\s+JOIN\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
        ]
        for pattern in patterns:
            matches = re.findall(pattern, ddl_clean, re.IGNORECASE)
            logger.debug("View pattern `%s` matches=%d", pattern, len(matches))
            for m in matches:
                if isinstance(m, tuple):
                    candidate = m[1] if m[1] else m[0]
                else:
                    candidate = m
                normalized = _normalize_and_strip_prefix(candidate)
                if normalized and normalized not in SQL_KEYWORDS and normalized not in table_names:
                    table_names.append(normalized)

    # Indexes: find ON <schema?>.<table> (stop at opening parenthesis)
    elif object_type == "indexes":
        patterns = [
            r'ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)\s*\(',
            r'ON\s+(?:\[?(\w+)\]?\.)?\[?(\w+)\]?\s*\(',
            r'ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)(?:\s|$)',
        ]
        for pattern in patterns:
            matches = re.findall(pattern, ddl_clean, re.IGNORECASE)
            logger.debug("Index pattern `%s` matches=%d", pattern, len(matches))
            for m in matches:
                if isinstance(m, tuple):
                    table = None
                    for part in reversed(m):
                        if part and part.strip():
                            table = part.strip()
                            break
                else:
                    table = m
                normalized = _normalize_and_strip_prefix(table)
                if normalized and normalized not in SQL_KEYWORDS and re.match(r'^[A-Z][A-Z0-9_]*$', normalized) and normalized not in table_names:
                    table_names.append(normalized)
            if table_names:
                break

    # Fallback generic: also try to capture comma-separated tables inside FROM clause (top-level)
    if not table_names and object_type == "views":
        # Attempt to extract the FROM clause and split top-level tokens
        m = re.search(r'FROM\s+(.*?)(?:\bWHERE\b|\bGROUP\b|\bORDER\b|$)', ddl_clean, re.IGNORECASE | re.DOTALL)
        if m:
            from_body = m.group(1)
            # remove subqueries / parentheses roughly by deleting (...) blocks
            simplified = re.sub(r'\([^()]*\)', ' ', from_body)
            # split on commas and whitespace/join keywords
            candidates = re.split(r',|\bJOIN\b|\bLEFT\b|\bRIGHT\b|\bINNER\b|\bOUTER\b', simplified, flags=re.IGNORECASE)
            for cand in candidates:
                cand = cand.strip()
                if not cand:
                    continue
                # token may be "schema.table alias" or "table alias"
                tok = cand.split()[0]
                # remove quotes/brackets
                tok = re.sub(r'^["\[]|["\]]$', '', tok)
                normalized = _normalize_and_strip_prefix(tok)
                if normalized and normalized not in SQL_KEYWORDS and normalized not in table_names:
                    table_names.append(normalized)

    logger.info("🎯 EXTRACTED %d TABLE REFERENCES: %s", len(table_names), table_names)
    return table_names


# ---------------------
# Dependency validation
# ---------------------
def validate_object_dependencies(db2_credentials: dict, target_schema: str, object_type: str, object_name: str, ddl: str) -> Dict[str, Any]:
    """
    Validate whether the tables referenced by an object (view/index/trigger) exist in target schema.
    Returns a dict with keys:
      - valid (bool)
      - missing_tables (list)
      - existing_tables (list)
      - required_tables (list)
      - target_schema (str)
      - error (optional)
    """
    try:
        if not target_schema or not str(target_schema).strip():
            return {"valid": False, "missing_tables": [], "error": "Target schema required"}

        validated_schema = str(target_schema).strip().upper()
        logger.info("🔍 Validating dependencies for %s %s in target schema %s", object_type, object_name, validated_schema)

        if object_type == "sequences":
            # sequences typically don't reference tables
            return {"valid": True, "missing_tables": [], "error": None}

        # Extract referenced tables; pass target_schema to allow stripping conversion prefixes
        required_tables = extract_table_names_from_ddl(ddl, object_type, validated_schema)

        if not required_tables:
            logger.debug("✅ No table references found for %s", object_name)
            return {"valid": True, "missing_tables": [], "required_tables": [], "existing_tables": [], "target_schema": validated_schema, "error": None}

        logger.info("🔍 Checking %d required objects (tables/views): %s", len(required_tables), required_tables)

        # Batch check existence
        table_status = check_multiple_tables_exist_in_db2(db2_credentials, validated_schema, required_tables)

        missing = [t for t, exists in table_status.items() if not exists]
        existing = [t for t, exists in table_status.items() if exists]

        if missing:
            err = f"{object_type[:-1].title()} {object_name} requires missing object(s) in {validated_schema}: {', '.join(missing)}"
            logger.warning("⚠️ %s", err)
            return {
                "valid": False,
                "missing_tables": missing,
                "existing_tables": existing,
                "required_tables": required_tables,
                "target_schema": validated_schema,
                "error": err
            }

        logger.info("✅ All %d required objects exist in %s", len(required_tables), validated_schema)
        return {
            "valid": True,
            "missing_tables": [],
            "existing_tables": existing,
            "required_tables": required_tables,
            "target_schema": validated_schema,
            "error": None
        }

    except Exception as e:
        logger.exception("❌ Validation error for %s: %s", object_name, e)
        return {"valid": False, "missing_tables": [], "required_tables": [], "target_schema": target_schema, "error": str(e)}


# ---------------------
# Optional CLI test block (will attempt DB connection if run directly)
# ---------------------
if __name__ == "__main__":
    test_creds = {
        'host': 'localhost',
        'port': 50000,
        'username': 'db2inst1',
        'password': 'password',
        'database': 'SAMPLE'
    }
    target_schema = "MAXIMO_TEST123"

    print("DB2 Helper quick test (may require DB connectivity)")
    print("=" * 60)
    try:
        print("Checking target schema exists:", check_target_schema_exists(test_creds, target_schema))
        print("Check ASSET table:", check_table_exists_in_db2(test_creds, target_schema, "ASSET"))
        print("Batch check:", check_multiple_tables_exist_in_db2(test_creds, target_schema, ["ASSET", "WORKORDER", "SITEAUTH"]))
        ddl_example = "CREATE VIEW MAXIMO_TEST123.ORGFILTER AS SELECT ... FROM MAXIMO_TEST123_siteauth, MAXIMO_TEST123.groupuser"
        print("Extracted tables:", extract_table_names_from_ddl(ddl_example, "views", target_schema))
        validation = validate_object_dependencies(test_creds, target_schema, "views", "ORGFILTER", ddl_example)
        print("Validation result:", validation)
    except Exception as e:
        print("Skipping live DB tests (no connection):", e)