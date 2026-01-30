# routes/migration/table_migration.py
from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
import logging
import asyncio
from datetime import datetime

from services.db2_services.schema_creation import ensure_schema_and_maxseq
from services.migration_services.table_migration_coordinator import TableMigrationCoordinator
from utils.credentials_store import get_credentials

router = APIRouter()
logger = logging.getLogger(__name__)


class TableMigrationRequest(BaseModel):
    source_type: str
    source_schema: str
    tables: Optional[List[str]] = None
    target_schema: Optional[str] = None
    max_threads: Optional[int] = 28
    batch_size: Optional[int] = 10000
    force_mode: Optional[str] = "standard"
    size_threshold_gb: Optional[float] = 5.0
    enable_lob_processing: Optional[bool] = True
    skip_failed_tables: Optional[bool] = True
    transaction_id: Optional[str] = None  # :white_check_mark: NEW: Accept transaction ID from frontend
    enable_progress_tracking: Optional[bool] = True  # :white_check_mark: NEW: Enable live progress tracking
    selected_db2load_tables: Optional[List[str]] = None  # :white_check_mark: NEW: Tables selected for DB2 LOAD extraction


class MigrationStatusResponse(BaseModel):
    migration_id: str
    status: str
    progress_percentage: float
    current_table: Optional[str] = None
    completed_tables: List[str] = []
    failed_tables: List[str] = []
    total_rows_migrated: int = 0
    elapsed_time_seconds: float = 0
    estimated_remaining_seconds: Optional[float] = None


class TableInfoRequest(BaseModel):
    source_type: str
    source_schema: str
    tables: Optional[List[str]] = None
    transaction_id: Optional[str] = None  # :white_check_mark: NEW: Accept transaction ID for analysis


class DDLExtractionRequest(BaseModel):
    source_type: str
    source_schema: str
    table_name: str
    extract_constraints: Optional[bool] = True
    extract_indexes: Optional[bool] = True
    transaction_id: Optional[str] = None  # :white_check_mark: NEW: Accept transaction ID for DDL extraction


class DB2LoadAnalysisRequest(BaseModel):
    source_type: str
    source_schema: str
    # workorder_threshold is always read from migration_config.yaml


# :white_check_mark: ENHANCED: Global migration tracking
active_migrations: Dict[str, Dict[str, Any]] = {}


def get_supported_source_types() -> List[str]:
    """Get supported source database types"""
    return ['oracle', 'mssql']


def validate_source_type(source_type: str) -> str:
    """:white_check_mark: BULLETPROOF: Validate source type"""
    source_type_lower = source_type.lower()
    supported = get_supported_source_types()

    if source_type_lower not in supported:
        raise ValueError(f"Unsupported source type '{source_type}'. Supported: {supported}")

    return source_type_lower


def estimate_migration_time(total_rows: int, lob_columns: int, source_type: str) -> float:
    """:white_check_mark: ENHANCED: Estimate migration time with LOB consideration"""
    base_rate = 2000  # rows per second baseline

    # Adjust for LOBs
    if lob_columns > 0:
        base_rate = max(200, base_rate // (lob_columns + 1))

    # Adjust for source type
    if source_type.lower() == 'oracle':
        base_rate = int(base_rate * 0.9)  # Oracle slightly slower

    return max(10, total_rows / base_rate)  # Minimum 10 seconds


def estimate_tables_size_enhanced(source_type: str, source_creds: dict, source_schema: str, tables: List[str]) -> Dict[str, Any]:
    """:white_check_mark: FIXED: Size estimation with proper credential passing"""
    try:
        source_type = validate_source_type(source_type)

        if source_type == "oracle":
            from services.oracle_services.oracle_fetch import estimate_oracle_tables_size
            size_info = estimate_oracle_tables_size(source_creds, source_schema, tables)
        elif source_type == "mssql":
            from services.sql_services.mssql_fetch import estimate_mssql_tables_size
            size_info = estimate_mssql_tables_size(source_schema, tables)
        else:
            return {"total_size_gb": 0.0, "total_rows": 0, "lob_tables": 0}

        # Enhanced size info with LOB detection
        enhanced_info = {
            "total_size_gb": size_info.get("total_size_gb", 0.0),
            "total_rows": size_info.get("total_rows", 0),
            "lob_tables": size_info.get("lob_tables", 0),
            "avg_lob_columns_per_table": size_info.get("avg_lob_columns_per_table", 0),
            "estimated_time_minutes": estimate_migration_time(
                size_info.get("total_rows", 0),
                size_info.get("avg_lob_columns_per_table", 0),
                source_type
            ) / 60
        }

        return enhanced_info

    except Exception as e:
        logger.warning(f"Size estimation failed for {source_type}: {e}")
        return {"total_size_gb": 0.5, "total_rows": 1000, "lob_tables": 0}


def fetch_tables_by_source_type(source_type: str, source_creds: dict, source_schema: str) -> List[str]:
    """:white_check_mark: FIXED: Dynamic table fetching with proper credential passing"""
    source_type = validate_source_type(source_type)

    if source_type == "oracle":
        from services.oracle_services.oracle_fetch import fetch_oracle_tables
        return fetch_oracle_tables(source_creds, source_schema)
    elif source_type == "mssql":
        from services.sql_services.mssql_fetch import fetch_mssql_tables
        return fetch_mssql_tables(source_schema)
    else:
        raise ValueError(f"Table fetching not implemented for {source_type}")


# :white_check_mark: NEW: Helper function to initialize live progress tracking
def initialize_progress_tracking(source_type: str, source_schema: str, target_schema: str,
                                 transaction_id: str, enable_progress: bool, tables_count: int):
    """Initialize live progress tracking for table migration, with accurate totals!"""
    if not enable_progress or not transaction_id:
        return None, None

    try:
        logger.info(f":mag: [PROGRESS] Initializing live progress tracking for table migration...")
        logger.info(f"   • transaction_id: {transaction_id}")
        logger.info(f"   • enable_progress: {enable_progress}")
        logger.info(f"   • tables_count: {tables_count}")

        from services.audit_services.migration_audit_service import get_audit_service
        audit_service = get_audit_service()
        logger.info(f":white_check_mark: [PROGRESS] Audit service obtained successfully")

        migration_path = f"{source_type.upper()}.{source_schema} → DB2.{target_schema}"

        result = audit_service.initialize_audit_document_with_totals(
            source_type=source_type,
            source_schema=source_schema,
            target_schema=target_schema,
            transaction_id=transaction_id,
            migration_path=migration_path,
            tables_count=tables_count,  # <-- New, accurate!
            sequences_count=0,
            triggers_count=0,
            indexes_count=0,
            views_count=0
        )

        logger.info(f":mag: [PROGRESS] Audit initialization result: {result}")

        if result['success']:
            doc_id = result['document_id']
            action = result.get('action', 'unknown')
            logger.info(f":dart: [PROGRESS] Live progress tracking SUCCESSFULLY initialized: {doc_id} ({action})")
            return audit_service, doc_id
        else:
            logger.error(f":x: [PROGRESS] Live progress initialization failed: {result.get('error')}")
            return None, None

    except Exception as e:
        logger.error(f":x: [PROGRESS] Live progress initialization crashed: {e}")
        import traceback
        logger.error(f":x: [PROGRESS] Full traceback: {traceback.format_exc()}")
        return None, None


@router.get("/health")
def health_check():
    """:white_check_mark: Health check endpoint"""
    return {
        "status": "healthy",
        "service": "table_migration",
        "supported_sources": get_supported_source_types(),
        "timestamp": datetime.utcnow().isoformat(),
        "active_migrations": len(active_migrations),
        "features": {
            "transaction_id_support": True,
            "ddl_storage": True,
            "live_progress_tracking": True,  # :white_check_mark: NEW
            "lob_processing": True,
            "concurrent_migration": True,
            "maxobject_integration": True,
            "real_time_updates": True  # :white_check_mark: NEW
        }
    }


@router.get("/supported-sources")
def get_supported_sources():
    """:white_check_mark: Get supported source databases"""
    return {
        "supported_sources": get_supported_source_types(),
        "capabilities": {
            "oracle": {
                "ddl_extraction": True,
                "data_migration": True,
                "lob_support": True,
                "date_handling": True,
                "concurrent_processing": True,
                "maxobject_filtering": True,
                "transaction_tracking": True,
                "ddl_storage": True,
                "live_progress_tracking": True  # :white_check_mark: NEW
            },
            "mssql": {
                "ddl_extraction": True,
                "data_migration": True,
                "lob_support": True,
                "date_handling": True,
                "concurrent_processing": True,
                "maxobject_filtering": True,
                "transaction_tracking": True,
                "ddl_storage": True,
                "live_progress_tracking": True  # :white_check_mark: NEW
            }
        }
    }


@router.post("/analyze-tables")
def analyze_tables(request: TableInfoRequest):
    """:white_check_mark: ENHANCED: Analyze tables before migration with transaction tracking"""
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # :white_check_mark: NEW: Log transaction ID if provided
    if request.transaction_id:
        logger.info(f":dart: Table analysis with transaction ID: {request.transaction_id}")

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")

    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    try:
        # Get tables from MAXOBJECT or provided list
        if request.tables:
            tables = request.tables
            logger.info(f":clipboard: Using provided table list: {len(tables)} tables")
        else:
            tables = fetch_tables_by_source_type(source_type, source_creds, request.source_schema)
            logger.info(f":clipboard: Fetched from MAXOBJECT: {len(tables)} tables")

        if not tables:
            raise HTTPException(status_code=404, detail=f"No tables found for {source_type}.{request.source_schema}")

        # Analyze size and complexity
        size_info = estimate_tables_size_enhanced(source_type, source_creds, request.source_schema, tables)

        return {
            "source_type": source_type,
            "source_schema": request.source_schema,
            "transaction_id": request.transaction_id,
            "analysis": {
                "total_tables": len(tables),
                "total_estimated_size_gb": size_info["total_size_gb"],
                "total_estimated_rows": size_info["total_rows"],
                "tables_with_lobs": size_info["lob_tables"],
                "estimated_migration_time_minutes": size_info["estimated_time_minutes"],
                "recommended_batch_size": 500 if size_info["lob_tables"] > 0 else 1000,
                "recommended_threads": min(6, max(2, len(tables) // 3)),
                "complexity_score": min(10, (size_info["lob_tables"] * 2 + len(tables)) // 5),
                "data_source": "MAXOBJECT" if not request.tables else "PROVIDED_LIST",
                "complexity_indicators": {
                    "has_lob_data": size_info["lob_tables"] > 0,
                    "size_threshold_exceeded": size_info["total_size_gb"] > 5.0,
                    "high_table_count": len(tables) > 50,
                    "complexity_score": min(10, (size_info["lob_tables"] * 3 + len(tables)) // 10)
                }
            },
            "tables": tables[:100],  # Limit response size
            "sample_size": min(len(tables), 100),
            "truncated": len(tables) > 100,
            "live_progress_tracking": {
                "supported": True,
                "enabled_when_transaction_id_provided": bool(request.transaction_id),
                "will_track_individual_tables": bool(request.transaction_id)
            }
        }

    except Exception as e:
        logger.error(f":x: Table analysis failed: {e}")
        raise HTTPException(status_code=500, detail=f"Table analysis failed: {e}")


@router.post("/extract-ddl")
def extract_table_ddl(request: DDLExtractionRequest):
    """:white_check_mark: ENHANCED: Extract DDL for single table with transaction tracking"""
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # :white_check_mark: NEW: Log transaction ID if provided
    if request.transaction_id:
        logger.info(f":dart: DDL extraction with transaction ID: {request.transaction_id}")

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")

    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    try:
        if source_type == "oracle":
            from services.oracle_services.oracle_ddl import fetch_oracle_table_ddl
            ddl = fetch_oracle_table_ddl(source_creds, request.source_schema, request.table_name)
        elif source_type == "mssql":
            from services.sql_services.sql_ddl import fetch_mssql_table_ddl
            ddl = fetch_mssql_table_ddl(request.source_schema, request.table_name)
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported source type {source_type}")

        if not ddl:
            raise HTTPException(
                status_code=404,
                detail=f"DDL not found for {request.source_schema}.{request.table_name}. "
                       f"Check if table exists in MAXOBJECT or verify permissions."
            )

        # Convert to DB2 for preview
        try:
            from services.db2_services.table_ddl_conversion import convert_table_ddl
            db2_ddl = convert_table_ddl(ddl, request.table_name, source_type, "PREVIEW_SCHEMA")
            conversion_successful = True
            conversion_error = None
        except Exception as conv_error:
            db2_ddl = f"-- Conversion failed: {conv_error}\n-- Original DDL:\n{ddl}"
            conversion_successful = False
            conversion_error = str(conv_error)

        return {
            "source_type": source_type,
            "source_schema": request.source_schema,
            "table_name": request.table_name,
            "transaction_id": request.transaction_id,
            "source_ddl": ddl,
            "db2_preview_ddl": db2_ddl,
            "ddl_length": len(ddl),
            "conversion_successful": conversion_successful,
            "conversion_error": conversion_error,
            "timestamp": datetime.utcnow().isoformat()
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f":x: DDL extraction failed for {request.source_schema}.{request.table_name}: {e}")
        raise HTTPException(status_code=500, detail=f"DDL extraction failed: {e}")


from fastapi.responses import StreamingResponse
import json
import time
import asyncio


async def _run_coordinator_in_thread(coordinator, tables):
    """Run coordinator.start_migration in thread and return result dict."""
    return await asyncio.to_thread(coordinator.start_migration, tables)


def _sse_format(obj: dict) -> str:
    return f"data: {json.dumps(obj, default=str)}\n\n"


@router.post("/migrate-tables")
def migrate_selected_tables(request: TableMigrationRequest):
    """Advanced table migration with optional SSE live progress streaming."""
    if not request.tables:
        raise HTTPException(
            status_code=400,
            detail="No tables provided. Use /migrate-all-tables to migrate all tables from MAXOBJECT."
        )

    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Credential checks
    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry or not creds_entry.get("target"):
        raise HTTPException(status_code=400, detail=f"DB2 credentials not found for {source_type}_to_db2")
    db2_creds = creds_entry["target"]
    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    target_schema = request.target_schema or request.source_schema

    # NEW: For MSSQL, ensure target schema and MAXSEQ exist before migration
    if source_type == "mssql":
        try:
            logger.info(f"🔌 Testing DB2 connection before schema creation...")
            logger.info(f"   Host: {db2_creds.get('host')}")
            logger.info(f"   Port: {db2_creds.get('port')}")
            logger.info(f"   Database: {db2_creds.get('database')}")
            
            ensure_result = ensure_schema_and_maxseq(db2_creds, target_schema)
            logger.info(f"✅ MSSQL schema/MAXSEQ ensured for target '{target_schema}': {ensure_result}")
        except Exception as e:
            error_msg = str(e)
            logger.error(f"❌ Failed to ensure schema/MAXSEQ for target '{target_schema}': {error_msg}")
            
            # Provide user-friendly error message
            if "SQL30081N" in error_msg or "communication error" in error_msg.lower():
                detail_msg = (
                    f"Cannot connect to DB2 server at {db2_creds.get('host')}:{db2_creds.get('port')}. "
                    f"Please verify:\n"
                    f"1. DB2 server is running\n"
                    f"2. Host and port are correct\n"
                    f"3. Network/firewall allows connection\n"
                    f"4. DB2 credentials are valid\n\n"
                    f"Technical details: {error_msg}"
                )
            else:
                detail_msg = f"Failed to ensure target schema/MAXSEQ in DB2: {error_msg}"
            
            raise HTTPException(status_code=500, detail=detail_msg)

    # Prepare progress/audit if requested
    audit_service = None
    audit_doc_id = None
    requested_tables_count = len(request.tables or [])

    if request.transaction_id and request.enable_progress_tracking:
        audit_service, audit_doc_id = initialize_progress_tracking(
            source_type, request.source_schema, target_schema,
            request.transaction_id, request.enable_progress_tracking,
            requested_tables_count  # <-- Now passes true total!
        )

    # Instantiate coordinator as before
    try:
        # Log DB2 LOAD tables selection
        if request.selected_db2load_tables:
            logger.info(f"📦 DB2 LOAD extraction requested for {len(request.selected_db2load_tables)} tables: {request.selected_db2load_tables}")
        else:
            logger.info("📦 No DB2 LOAD extraction requested (selected_db2load_tables is empty or None)")
        
        coordinator = TableMigrationCoordinator(
            source_type=source_type,
            source_creds=source_creds,
            target_creds=db2_creds,
            source_schema=request.source_schema,
            target_schema=target_schema,
            max_threads=request.max_threads,
            batch_size=request.batch_size,
            auto_create_schema=True,
            transaction_id=request.transaction_id,
            migration_path=f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
            audit_service=audit_service,
            audit_doc_id=audit_doc_id,
            selected_db2load_tables=request.selected_db2load_tables  # ✅ NEW: Pass DB2 LOAD tables
        )
    except Exception as e:
        logger.error(f"Failed to initialize coordinator: {e}")
        raise HTTPException(status_code=500, detail=f"Coordinator init failed: {e}")

    # If progress tracking with transaction_id requested -> stream SSE
    if request.transaction_id and request.enable_progress_tracking and audit_service and audit_doc_id:
        async def event_generator():
            # Emit migration_started
            yield _sse_format({
                "event": "migration_started",
                "transaction_id": request.transaction_id,
                "migration_path": coordinator.migration_path if hasattr(coordinator, "migration_path") else f"{source_type}.{request.source_schema}→DB2.{target_schema}",
                "timestamp": datetime.utcnow().isoformat()
            })

            # Kick off migration in separate thread
            migration_task = asyncio.create_task(_run_coordinator_in_thread(coordinator, request.tables))

            # We'll poll the audit doc and emit changes
            prev_snapshot = {}
            poll_interval = 0.5
            try:
                while True:
                    try:
                        # fetch latest audit doc snapshot
                        doc = audit_service.get_audit_document(audit_doc_id)
                    except Exception:
                        doc = None

                    # Build snapshot values to compare
                    snapshot = {
                        "completed_objects": doc.get("progress", {}).get("completed_objects", 0) if doc else 0,
                        "successful_objects": doc.get("progress", {}).get("successful_objects", 0) if doc else 0,
                        "failed_objects": doc.get("progress", {}).get("failed_objects", 0) if doc else 0,
                        "completion_percentage": doc.get("progress", {}).get("completion_percentage", 0.0) if doc else 0.0,
                        "current_phase": doc.get("current_phase") if doc else None,
                        "current_table": None
                    }

                    # Try derive current_table from last success/error if available:
                    try:
                        last_success = (doc or {}).get("results", {}).get("tables", {}).get("success", [])
                        last_error = (doc or {}).get("results", {}).get("tables", {}).get("error", [])
                        if last_error:
                            snapshot["current_table"] = last_error[-1].get("object_name")
                        elif last_success:
                            snapshot["current_table"] = last_success[-1].get("object_name")
                    except Exception:
                        pass

                    # If snapshot changed, emit event
                    if snapshot != prev_snapshot:
                        yield _sse_format({
                            "event": "progress_update",
                            "snapshot": snapshot,
                            "timestamp": datetime.utcnow().isoformat()
                        })
                        prev_snapshot = snapshot

                    # If migration finished, break loop and send final result
                    if migration_task.done():
                        try:
                            result = migration_task.result()
                        except Exception as e:
                            result = {"error": str(e)}
                        try:
                            audit_service.finalize_audit_document(audit_doc_id)
                        except Exception as fe:
                            logger.exception(f"Failed to finalize audit doc {audit_doc_id}: {fe}")

                        final_doc = None
                        try:
                            final_doc = audit_service.get_audit_document(audit_doc_id)
                        except Exception:
                            pass

                        yield _sse_format({
                            "event": "migration_finished",
                            "summary": {"coordinator_result": result},
                            "audit_doc": final_doc or {},
                            "timestamp": datetime.utcnow().isoformat()
                        })
                        break

                    await asyncio.sleep(poll_interval)

            finally:
                try:
                    coordinator.cleanup()
                except Exception as cleanup_error:
                    logger.warning(f":warning: Coordinator cleanup warning: {cleanup_error}")

        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Content-Type": "text/event-stream"
        }
        return StreamingResponse(event_generator(), media_type="text/event-stream", headers=headers)

    # If not streaming, run synchronously as before
    try:
        start_time = datetime.utcnow()
        result = coordinator.start_migration(request.tables)
        end_time = datetime.utcnow()

        response = {
            "status": "success",
            "migration_mode": "stream_disabled",
            "source_type": source_type,
            "source_schema": request.source_schema,
            "target_schema": target_schema,
            "transaction_id": request.transaction_id,
            "performance_stats": {
                "total_tables": result.get("total_tables", 0),
                "successful_tables": result.get("successful_tables", 0),
                "failed_tables": result.get("failed_tables", 0),
                "elapsed_time_seconds": result.get("elapsed_time", 0),
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat()
            },
            "ddl_storage": result.get("ddl_storage_stats", {}),
            "live_progress": result.get("live_progress", {}),
            "size_analysis": None,
            "successful_tables": result.get("successful_table_list", []),
            "failed_tables": result.get("failed_table_list", []),
            "message": f"Migration completed: {result.get('successful_tables', 0)}/{len(request.tables)}"
        }
        try:
            coordinator.cleanup()
        except Exception:
            pass
        return response

    except Exception as e:
        logger.error(f"Enhanced migration failed: {e}")
        try:
            coordinator.cleanup()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Migration failed: {e}")


@router.post("/migrate-all-tables")
def migrate_all_tables(request: TableMigrationRequest):
    """Fetches all tables and delegates to /migrate-tables (streaming if requested)."""
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")
    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    try:
        tables = fetch_tables_by_source_type(source_type, source_creds, request.source_schema)
    except Exception as e:
        logger.error(f"Failed to fetch tables from MAXOBJECT: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch tables from MAXOBJECT: {e}")

    if not tables:
        raise HTTPException(status_code=404, detail=f"No tables found in MAXOBJECT for {source_type}.{request.source_schema}")

    # For MSSQL, ensure target schema and MAXSEQ before delegating
    target_schema = request.target_schema or request.source_schema
    if source_type == "mssql":
        try:
            db2_creds = creds_entry.get("target")
            if not db2_creds:
                raise HTTPException(status_code=400, detail=f"DB2 credentials not found for {source_type}_to_db2")
            ensure_result = ensure_schema_and_maxseq(db2_creds, target_schema)
            logger.info(f"✅ MSSQL schema/MAXSEQ ensured for target '{target_schema}' (all tables): {ensure_result}")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"❌ Failed to ensure schema/MAXSEQ for target '{target_schema}' (all tables): {e}")
            raise HTTPException(
                status_code=500,
                detail=f"Failed to ensure target schema/MAXSEQ in DB2 for MSSQL migration: {e}"
            )

    request.tables = tables
    # Delegate - will return StreamingResponse if requested, or JSON if not
    return migrate_selected_tables(request)


@router.post("/check-migration-size")
def check_migration_size(request: TableMigrationRequest):
    """:white_check_mark: ENHANCED: Advanced size checking with LOB analysis and transaction tracking"""
    if not request.tables:
        raise HTTPException(status_code=400, detail="No tables provided")

    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # :white_check_mark: NEW: Log transaction ID if provided
    if request.transaction_id:
        logger.info(f":dart: Size check with transaction ID: {request.transaction_id}")

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")

    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    # Enhanced size analysis
    try:
        size_info = estimate_tables_size_enhanced(
            source_type, source_creds, request.source_schema, request.tables
        )
    except Exception as e:
        logger.warning(f":warning: Size estimation failed, using defaults: {e}")
        size_info = {
            "total_size_gb": 1.0,
            "total_rows": len(request.tables) * 1000,
            "lob_tables": 0,
            "avg_lob_columns_per_table": 0
        }

    threshold = request.size_threshold_gb or 5.0
    has_lobs = size_info["lob_tables"] > 0
    estimated_size_gb = size_info["total_size_gb"]

    # Advanced recommendations
    if has_lobs or estimated_size_gb > threshold:
        recommended_mode = "enhanced_lob"
        recommended_threads = min(6, max(2, len(request.tables)))
        recommended_batch_size = 500
    else:
        recommended_mode = "standard"
        recommended_threads = min(10, max(2, len(request.tables)))
        recommended_batch_size = 10000  # ✅ ENFORCED: 10K minimum for optimal throughput

    # Calculate special considerations
    special_considerations = []
    if has_lobs:
        special_considerations.append("LOB processing enabled - expect longer processing times")
    if estimated_size_gb > 10:
        special_considerations.append("Large dataset - consider off-peak migration")
    if len(request.tables) > 30:
        special_considerations.append("High table count - parallel processing recommended")
    if estimated_size_gb < 0.1:
        special_considerations.append("Small dataset - migration should complete quickly")
    if request.transaction_id:
        special_considerations.append("DDL storage enabled - source and target DDL will be preserved")
        if request.enable_progress_tracking:
            special_considerations.append("Live progress tracking enabled - real-time updates available")

    return {
        "source_type": source_type,
        "source_schema": request.source_schema,
        "transaction_id": request.transaction_id,
        "analysis": {
            "table_count": len(request.tables),
            "estimated_size_gb": round(estimated_size_gb, 2),
            "estimated_total_rows": size_info["total_rows"],
            "tables_with_lobs": size_info["lob_tables"],
            "avg_lob_columns_per_table": size_info["avg_lob_columns_per_table"],
            "complexity_indicators": {
                "size_threshold_exceeded": estimated_size_gb > threshold,
                "has_lob_data": has_lobs,
                "high_table_count": len(request.tables) > 50,
                "complexity_score": min(10, (size_info["lob_tables"] * 3 + len(request.tables)) // 10)
            }
        },
        "recommendations": {
            "recommended_mode": recommended_mode,
            "recommended_threads": recommended_threads,
            "recommended_batch_size": recommended_batch_size,
            "estimated_time_minutes": round(size_info.get("estimated_time_minutes", 5), 1),
            "estimated_time_hours": round(size_info.get("estimated_time_minutes", 5) / 60, 2),
            "special_considerations": special_considerations
        },
        "thresholds": {
            "size_threshold_gb": threshold,
            "will_use_enhanced_mode": has_lobs or estimated_size_gb > threshold
        },
        "estimated_performance": {
            "standard_mode_time_minutes": round(size_info["total_rows"] / 2000 / 60, 1),
            "enhanced_mode_time_minutes": round(size_info.get("estimated_time_minutes", 5), 1),
            "performance_impact_of_lobs": f"{((size_info.get('estimated_time_minutes', 5) / max(1, size_info['total_rows'] / 2000 / 60)) - 1) * 100:.0f}% slower" if has_lobs else "No LOB impact"
        },
        "ddl_storage": {
            "enabled": request.transaction_id is not None,
            "transaction_id": request.transaction_id,
            "expected_files": len(request.tables) * 2 if request.transaction_id else 0  # source + target per table
        },
        "live_progress": {  # :white_check_mark: NEW: Live progress information
            "supported": True,
            "enabled": bool(request.transaction_id and request.enable_progress_tracking),
            "will_track_individual_tables": bool(request.transaction_id and request.enable_progress_tracking),
            "progress_api_compatible": True
        },
        "data_source": "MAXOBJECT",
        "timestamp": datetime.utcnow().isoformat()
    }


@router.get("/migrations/{migration_id}/status")
def get_migration_status(migration_id: str):
    """:white_check_mark: Get migration status (for future async support)"""
    if migration_id not in active_migrations:
        raise HTTPException(status_code=404, detail=f"Migration {migration_id} not found")

    migration_info = active_migrations[migration_id]

    return MigrationStatusResponse(
        migration_id=migration_id,
        status=migration_info["status"],
        progress_percentage=migration_info.get("progress", 0),
        current_table=migration_info.get("current_table"),
        completed_tables=migration_info.get("completed_tables", []),
        failed_tables=migration_info.get("failed_tables", []),
        total_rows_migrated=migration_info.get("total_rows", 0),
        elapsed_time_seconds=migration_info.get("elapsed_time", 0)
    )


@router.delete("/migrations/{migration_id}")
def cancel_migration(migration_id: str):
    """:white_check_mark: Cancel running migration (for future async support)"""
    if migration_id not in active_migrations:
        raise HTTPException(status_code=404, detail=f"Migration {migration_id} not found")

    # Future: Implement actual cancellation logic
    migration_info = active_migrations[migration_id]
    migration_info["status"] = "cancelled"

    return {
        "migration_id": migration_id,
        "status": "cancelled",
        "message": "Migration cancellation requested",
        "timestamp": datetime.utcnow().isoformat()
    }


@router.get("/tables/{source_type}/{source_schema}")
def list_available_tables(source_type: str, source_schema: str):
    """:white_check_mark: NEW: List all tables available for migration from MAXOBJECT"""
    try:
        source_type = validate_source_type(source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")

    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    try:
        tables = fetch_tables_by_source_type(source_type, source_creds, source_schema)

        return {
            "source_type": source_type,
            "source_schema": source_schema,
            "total_tables": len(tables),
            "tables": tables,
            "data_source": "MAXOBJECT",
            "live_progress_support": True,  # :white_check_mark: NEW
            "timestamp": datetime.utcnow().isoformat()
        }

    except Exception as e:
        logger.error(f":x: Failed to list tables: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list tables: {e}")


@router.get("/schemas/{source_type}")
def list_available_schemas(source_type: str):
    """:white_check_mark: NEW: List all schemas available for migration"""
    try:
        source_type = validate_source_type(source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        if source_type == "oracle":
            from services.oracle_services.oracle_fetch import fetch_oracle_schemas_from_saved
            schemas = fetch_oracle_schemas_from_saved()
        elif source_type == "mssql":
            from services.sql_services.mssql_fetch import fetch_mssql_schemas_from_saved
            schemas = fetch_mssql_schemas_from_saved()
        else:
            schemas = []

        return {
            "source_type": source_type,
            "total_schemas": len(schemas),
            "schemas": schemas,
            "live_progress_support": True,  # :white_check_mark: NEW
            "timestamp": datetime.utcnow().isoformat()
        }

    except Exception as e:
        logger.error(f"❌ Failed to list schemas: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list schemas: {e}")


@router.post("/analyze-db2-load-eligibility")
def analyze_db2_load_eligibility(request: DB2LoadAnalysisRequest):
    """
    ✅ NEW: Analyze DB2 LOAD eligibility and return top 10 largest tables.
    
    This endpoint:
    1. Checks WORKORDER row count against threshold
    2. Returns top 10 largest tables by size (GB)
    3. Provides recommendation for DB2 LOAD usage
    
    Used by UI to display table selection dialog for DB2 LOAD preparation.
    """
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")
    
    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")
    
    try:
        from services.migration_services.table_size_analyzer import (
            analyze_db2_load_eligibility as analyze_eligibility,
            DEFAULT_WORKORDER_THRESHOLD
        )
        
        # Load threshold from config (ALWAYS from YAML, never hardcoded)
        import yaml
        from pathlib import Path
        config_path = Path(__file__).parent.parent.parent / "config" / "migration_config.yaml"
        
        # Load threshold from config, with module-level default as fallback
        workorder_threshold = DEFAULT_WORKORDER_THRESHOLD
        if config_path.exists():
            try:
                with open(config_path, 'r') as f:
                    config = yaml.safe_load(f)
                    workorder_threshold = config.get("migration", {}).get("workorder_threshold", DEFAULT_WORKORDER_THRESHOLD)
                    logger.info(f"✅ Loaded workorder_threshold from config: {workorder_threshold:,}")
            except Exception as e:
                logger.warning(f"⚠️ Could not load config, using default threshold: {e}")
        else:
            logger.warning(f"⚠️ Config file not found at {config_path}, using default threshold")
        
        # Perform analysis
        analysis = analyze_eligibility(
            source_type=source_type,
            creds=source_creds,
            schema=request.source_schema,
            workorder_threshold=workorder_threshold
        )
        
        return {
            "source_type": source_type,
            "source_schema": request.source_schema,
            "db2_load_eligible": analysis["eligible"],
            "workorder_count": analysis["workorder_count"],
            "workorder_threshold": analysis["workorder_threshold"],
            "top_10_largest_tables": analysis["top_tables"],
            "total_size_gb": analysis["total_size_gb"],
            "recommendation": analysis["recommendation"],
            "timestamp": datetime.utcnow().isoformat()
        }
        
    except Exception as e:
        logger.error(f"❌ DB2 LOAD eligibility analysis failed: {e}")
        raise HTTPException(status_code=500, detail=f"DB2 LOAD analysis failed: {e}")
        logger.error(f":x: Failed to list schemas: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list schemas: {e}")
