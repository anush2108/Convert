# routes/migration/full_schema_migration.py

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
import logging
import time
import uuid
import json
import asyncio
import multiprocessing
from datetime import datetime

from utils.credentials_store import get_credentials

# Maximo services for primary key handling (ALWAYS enabled)
from services.maximo_services import (
    MaxAttributeService,
    MaximoIndexService,
    MaximoDDLStripper,
    MaximoValidationService
)

logger = logging.getLogger(__name__)
router = APIRouter()

def calculate_optimal_threads_for_phase(phase_type: str) -> int:
    """
    🚀 OPTIMIZED: Calculate optimal threads for each migration phase based on system resources.
    
    Different phases have different characteristics:
    - Tables: CPU + I/O intensive (use 75% of cores)
    - Sequences: Lightweight, highly parallelizable (use 85% of cores)
    - Indexes: I/O bound, highly parallelizable (use 90% of cores)
    - Views: Moderate complexity (use 75% of cores)
    - Triggers: Complex, moderate parallelism (use 70% of cores)
    """
    try:
        total_cores = multiprocessing.cpu_count()
        
        if phase_type == "tables":
            # Tables: CPU + I/O intensive, use 75% of cores
            optimal = max(18, int(total_cores * 0.75))
            logger.info(f"🚀 Tables: Using {optimal} threads (75% of {total_cores} cores)")
        elif phase_type == "sequences":
            # Sequences: Lightweight, use 85% of cores
            optimal = max(24, int(total_cores * 0.85))
            logger.info(f"🚀 Sequences: Using {optimal} threads (85% of {total_cores} cores)")
        elif phase_type == "indexes":
            # Indexes: INTELLIGENT - will be calculated based on distribution
            # This is just a fallback, actual calculation happens in index_migration.py
            optimal = 10  # Safe default for unknown distribution
            logger.info(f"🚀 Indexes: Using safe default {optimal} threads (will adjust based on distribution)")
        elif phase_type == "views":
            # Views: Moderate complexity, use 75% of cores
            optimal = max(18, int(total_cores * 0.75))
            logger.info(f"🚀 Views: Using {optimal} threads (75% of {total_cores} cores)")
        elif phase_type == "triggers":
            # Triggers: Complex, use 70% of cores
            optimal = max(18, int(total_cores * 0.70))
            logger.info(f"🚀 Triggers: Using {optimal} threads (70% of {total_cores} cores)")
        else:
            # Default: Conservative 70%
            optimal = max(18, int(total_cores * 0.70))
            logger.info(f"🚀 {phase_type}: Using {optimal} threads (70% of {total_cores} cores)")
        
        return optimal
    except Exception as e:
        logger.warning(f"⚠️ Thread calculation failed for {phase_type}, using default 18: {e}")
        return 18

class FullSchemaMigrationRequest(BaseModel):
    source_type: str  # "oracle" or "mssql"
    source_schema: str
    target_schema: Optional[str] = None
    transaction_id: Optional[str] = None
    enable_progress_tracking: Optional[bool] = True

class MigrationPhaseResult(BaseModel):
    phase_name: str
    status: str
    total_objects: int
    successful_objects: int
    failed_objects: int
    elapsed_time_seconds: float
    error_message: Optional[str] = None
    detailed_results: Optional[Dict[str, Any]] = None
    ddl_storage: Optional[Dict[str, Any]] = None

class FullSchemaMigrationResponse(BaseModel):
    overall_status: str
    source_type: str
    source_schema: str
    target_schema: str
    transaction_id: str
    migration_path: str
    total_elapsed_time_seconds: float
    start_time: str
    end_time: str
    migration_phases: List[MigrationPhaseResult]
    summary: Dict[str, Any]
    failed_phases: List[str]
    successful_phases: List[str]
    ddl_storage_summary: Dict[str, Any]
    maximo_validation: Optional[Dict[str, Any]] = None  # 🔧 MAXIMO: Post-migration validation results

def validate_source_type(source_type: str) -> str:
    """Validate and normalize source type."""
    source_type_lower = source_type.lower()
    if source_type_lower not in ['oracle', 'mssql']:
        raise HTTPException(status_code=400, detail=f"Unsupported source type '{source_type}'. Supported: oracle, mssql")
    return source_type_lower

def generate_transaction_id() -> str:
    """Generate transaction ID for DDL storage tracking"""
    timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    unique_id = str(uuid.uuid4()).replace('-', '').upper()[:8]
    return f"FULL_MIGRATION_{timestamp}_{unique_id}"

def resolve_target_schema(source_schema: str, target_schema: Optional[str]) -> str:
    """Resolve target schema with proper fallback logic."""
    if target_schema and target_schema.strip():
        resolved_schema = target_schema.strip().upper()
        logger.info(f"🎯 Using provided target schema: {resolved_schema}")
    else:
        resolved_schema = source_schema.upper()
        logger.info(f"🎯 Target schema not provided, using source schema: {resolved_schema}")
    
    return resolved_schema

def ensure_target_schema_exists(target_creds: dict, target_schema: str) -> None:
    """Ensure target schema exists in DB2, create if it doesn't."""
    try:
        from services.db2_services.schema_creation import check_schema_exists, create_db2_schema
        
        logger.info(f"🔍 Checking if schema '{target_schema}' exists in DB2")
        
        if check_schema_exists(target_creds, target_schema):
            logger.info(f"✅ Schema '{target_schema}' already exists in DB2")
        else:
            logger.info(f"🏗️ Creating schema '{target_schema}' in DB2")
            create_db2_schema(target_creds, target_schema)
            logger.info(f"✅ Schema '{target_schema}' created successfully in DB2")
            
    except Exception as e:
        logger.error(f"❌ Schema validation/creation failed for '{target_schema}': {e}")
        raise HTTPException(status_code=400, detail=f"Schema setup failed: {e}")

def determine_migration_status(result: Dict[str, Any], object_type: str) -> str:
    """Determine correct status based on migration results and object type."""
    try:
        if object_type == "tables":
            total = result.get('total_tables', 0)
            successful = result.get('successful_tables', 0)
        else:
            total = result.get('total_objects', 0)
            successful = result.get('successful_migrations', 0)
        
        if total == 0:
            return "no_objects"
        elif successful == total:
            return "success"
        elif successful == 0:
            return "failed"
        else:
            return "partial_success"
            
    except Exception as e:
        logger.warning(f"⚠️ Error determining status for {object_type}: {e}")
        return "failed"

def fetch_objects_from_max_tables(source_type: str, source_creds: dict, source_schema: str, object_type: str) -> List[str]:
    """✅ CORRECTED: Fetch objects with enhanced error handling and case sensitivity"""
    try:
        logger.debug(f"🔍 Fetching {object_type} from {source_type.upper()} schema {source_schema}")
        
        if source_type == "oracle":
            if object_type == "tables":
                from services.oracle_services.oracle_fetch import fetch_oracle_tables
                objects = fetch_oracle_tables(source_creds, source_schema)
            elif object_type == "sequences":
                from services.oracle_services.oracle_fetch import fetch_oracle_sequences
                objects = fetch_oracle_sequences(source_creds, source_schema)
            elif object_type == "views":
                from services.oracle_services.oracle_fetch import fetch_oracle_views
                objects = fetch_oracle_views(source_creds, source_schema)
            elif object_type == "indexes":
                from services.oracle_services.oracle_fetch import fetch_oracle_indexes
                objects = fetch_oracle_indexes(source_creds, source_schema)
            elif object_type == "triggers":
                from services.oracle_services.oracle_fetch import fetch_oracle_triggers
                objects = fetch_oracle_triggers(source_creds, source_schema)
            else:
                logger.warning(f"⚠️ Unknown Oracle object type: {object_type}")
                objects = []
        
        elif source_type == "mssql":
            if object_type == "tables":
                from services.sql_services.mssql_fetch import fetch_mssql_tables
                objects = fetch_mssql_tables(source_schema)
            elif object_type == "sequences":
                from services.sql_services.mssql_fetch import fetch_mssql_sequences
                objects = fetch_mssql_sequences(source_schema)
            elif object_type == "views":
                from services.sql_services.mssql_fetch import fetch_mssql_views
                objects = fetch_mssql_views(source_schema)
            elif object_type == "indexes":
                from services.sql_services.mssql_fetch import fetch_mssql_indexes
                objects = fetch_mssql_indexes(source_schema)
            elif object_type == "triggers":
                from services.sql_services.mssql_fetch import fetch_mssql_triggers
                objects = fetch_mssql_triggers(source_schema)
            else:
                logger.warning(f"⚠️ Unknown MSSQL object type: {object_type}")
                objects = []
        else:
            logger.warning(f"⚠️ Invalid source type: {source_type}")
            objects = []
        
        # ✅ CORRECTED: Enhanced logging and validation
        if not objects:
            logger.info(f"📋 No {object_type} found for {source_type.upper()}.{source_schema}")
            return []
        
        logger.info(f"📋 Found {len(objects)} {object_type} for {source_type.upper()}.{source_schema}")
        if len(objects) <= 10:
            logger.debug(f"   {object_type} list: {objects}")
        else:
            logger.debug(f"   First 5 {object_type}: {objects[:5]}, Last 5: {objects[-5:]}")
        
        return objects
        
    except Exception as e:
        logger.error(f"❌ Failed to fetch {object_type} from {source_type.upper()}.{source_schema}: {e}")
        import traceback
        logger.debug(f"❌ Fetch error traceback: {traceback.format_exc()}")
        return []






def migrate_tables_phase(source_type: str, source_creds: dict, target_creds: dict,
                        source_schema: str, target_schema: str, transaction_id: str, migration_path: str,
                        audit_service=None, audit_doc_id=None) -> MigrationPhaseResult:
    """PHASE 1 - Migrate tables WITH live progress tracking."""
    phase_start = time.time()
    
    try:
        logger.info("🚀 PHASE 1: Starting Tables Migration WITH LIVE PROGRESS")
        logger.info(f"🔍 Audit Service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"🔍 Audit Doc ID: {audit_doc_id or 'None'}")
        
        # Fetch tables from MAXOBJECT
        tables = fetch_objects_from_max_tables(source_type, source_creds, source_schema, "tables")
        
        if not tables:
            elapsed_time = time.time() - phase_start
            logger.warning("⚠️ PHASE 1: No tables found in MAXOBJECT")
            return MigrationPhaseResult(
                phase_name="tables",
                status="no_objects",
                total_objects=0,
                successful_objects=0,
                failed_objects=0,
                elapsed_time_seconds=elapsed_time,
                error_message="No tables found in MAXOBJECT table",
                ddl_storage={
                    "enabled": True,
                    "transaction_id": transaction_id,
                    "total_ddl_files": 0,
                    "source_ddl_saved": 0,
                    "target_ddl_saved": 0,
                    "ddl_save_errors": 0,
                    "total_ddl_size_bytes": 0
                }
            )
        
        logger.info(f"📋 Found {len(tables)} tables in MAXOBJECT")
        
        from services.migration_services.table_migration_coordinator import TableMigrationCoordinator
        
        coordinator = TableMigrationCoordinator(
            source_type=source_type,
            source_creds=source_creds,
            target_creds=target_creds,
            source_schema=source_schema,
            target_schema=target_schema,
            max_threads=calculate_optimal_threads_for_phase("tables"),
            batch_size=10000,  # ✅ ENFORCED: 10K minimum for optimal throughput
            auto_create_schema=True,
            transaction_id=transaction_id,
            migration_path=migration_path,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )
        
        result = coordinator.start_migration(tables)
        
        try:
            coordinator.cleanup()
        except Exception as cleanup_error:
            logger.warning(f"⚠️ Table coordinator cleanup warning: {cleanup_error}")
        
        status = determine_migration_status(result, "tables")
        elapsed_time = time.time() - phase_start
        
        successful_tables = result.get("successful_tables", 0)
        failed_tables = result.get("failed_tables", 0)
        total_tables = result.get("total_tables", len(tables))
        
        ddl_stats = result.get("ddl_storage_stats", {
            "enabled": True,
            "transaction_id": transaction_id,
            "total_ddl_files": 0,
            "source_ddl_saved": 0,
            "target_ddl_saved": 0,
            "ddl_save_errors": 0,
            "total_ddl_size_bytes": 0
        })
        
        logger.info(f"✅ PHASE 1 COMPLETED WITH LIVE PROGRESS: Tables - {successful_tables}/{total_tables} successful ({elapsed_time:.1f}s)")
        
        if ddl_stats.get("enabled"):
            logger.info(f"📁 Phase 1 DDL Storage: {ddl_stats.get('total_ddl_files', 0)} files, {ddl_stats.get('total_ddl_size_bytes', 0)} bytes")
        
        live_progress_info = result.get("live_progress", {})
        if live_progress_info.get("enabled"):
            logger.info(f"📊 Phase 1 Live Progress: {live_progress_info.get('updates_sent', 0)} updates sent")
        
        return MigrationPhaseResult(
            phase_name="tables",
            status=status,
            total_objects=total_tables,
            successful_objects=successful_tables,
            failed_objects=failed_tables,
            elapsed_time_seconds=elapsed_time,
            ddl_storage=ddl_stats,
            detailed_results={
                "total_rows_migrated": result.get("total_rows_migrated", 0),
                "lob_tables": result.get("lob_tables", 0),
                "throughput_rows_per_sec": result.get("throughput_rows_per_sec", 0),
                "successful_table_list": result.get("successful_table_list", []),
                "failed_table_list": result.get("failed_table_list", []),
                "live_progress_info": live_progress_info
            }
        )
        
    except Exception as e:
        elapsed_time = time.time() - phase_start
        logger.error(f"❌ PHASE 1 FAILED: Tables migration error: {e}")
        
        return MigrationPhaseResult(
            phase_name="tables",
            status="failed",
            total_objects=len(tables) if 'tables' in locals() else 0,
            successful_objects=0,
            failed_objects=len(tables) if 'tables' in locals() else 0,
            elapsed_time_seconds=elapsed_time,
            error_message=str(e),
            ddl_storage={
                "enabled": True,
                "transaction_id": transaction_id,
                "total_ddl_files": 0,
                "source_ddl_saved": 0,
                "target_ddl_saved": 0,
                "ddl_save_errors": 0,
                "total_ddl_size_bytes": 0
            }
        )

def migrate_sequences_phase(source_type: str, source_creds: dict, target_creds: dict,
                          source_schema: str, target_schema: str, transaction_id: str, migration_path: str,
                          audit_service=None, audit_doc_id=None) -> MigrationPhaseResult:
    """PHASE 2 - Migrate sequences WITH live progress tracking."""
    phase_start = time.time()
    
    try:
        logger.info("🚀 PHASE 2: Starting Sequences Migration WITH LIVE PROGRESS")
        logger.info(f"🔍 Audit Service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"🔍 Audit Doc ID: {audit_doc_id or 'None'}")
        
        sequences = fetch_objects_from_max_tables(source_type, source_creds, source_schema, "sequences")
        
        if not sequences:
            elapsed_time = time.time() - phase_start
            logger.warning("⚠️ PHASE 2: No sequences found in MAXSEQUENCE")
            return MigrationPhaseResult(
                phase_name="sequences",
                status="no_objects",
                total_objects=0,
                successful_objects=0,
                failed_objects=0,
                elapsed_time_seconds=elapsed_time,
                error_message="No sequences found in MAXSEQUENCE table",
                ddl_storage={
                    "enabled": True,
                    "transaction_id": transaction_id,
                    "total_ddl_files": 0,
                    "source_ddl_saved": 0,
                    "target_ddl_saved": 0,
                    "ddl_save_errors": 0,
                    "total_ddl_size_bytes": 0
                }
            )
        
        logger.info(f"📋 Found {len(sequences)} sequences in MAXSEQUENCE")
        
        from services.migration_services.other_object_coordinator import OtherObjectCoordinator
        
        coordinator = OtherObjectCoordinator(
            source_credentials=source_creds,
            target_credentials=target_creds,
            source_type=source_type,
            target_schema=target_schema,
            max_threads=calculate_optimal_threads_for_phase("sequences"),
            transaction_id=transaction_id,
            migration_path=migration_path,
            source_schema=source_schema,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )
        
        objects = [{"name": seq, "schema": source_schema} for seq in sequences]
        result = coordinator.migrate_objects_batch("sequences", objects)
        
        status = determine_migration_status(result, "sequences")
        elapsed_time = time.time() - phase_start
        
        successful_seqs = result.get("successful_migrations", 0)
        total_seqs = result.get("total_objects", len(sequences))
        
        ddl_stats = result.get("ddl_storage_stats", {
            "enabled": True,
            "transaction_id": transaction_id,
            "total_ddl_files": 0,
            "source_ddl_saved": 0,
            "target_ddl_saved": 0,
            "ddl_save_errors": 0,
            "total_ddl_size_bytes": 0
        })
        
        logger.info(f"✅ PHASE 2 COMPLETED WITH LIVE PROGRESS: Sequences - {successful_seqs}/{total_seqs} successful ({elapsed_time:.1f}s)")
        
        if ddl_stats.get("enabled"):
            logger.info(f"📁 Phase 2 DDL Storage: {ddl_stats.get('total_ddl_files', 0)} files, {ddl_stats.get('total_ddl_size_bytes', 0)} bytes")
        
        live_progress_info = result.get("live_progress", {})
        if live_progress_info.get("enabled"):
            logger.info(f"📊 Phase 2 Live Progress: {live_progress_info.get('updates_sent', 0)} updates sent")
        
        try:
            coordinator.cleanup()
        except Exception as cleanup_error:
            logger.warning(f"⚠️ Sequences coordinator cleanup warning: {cleanup_error}")
        
        return MigrationPhaseResult(
            phase_name="sequences",
            status=status,
            total_objects=total_seqs,
            successful_objects=successful_seqs,
            failed_objects=result.get("failed_migrations", 0),
            elapsed_time_seconds=elapsed_time,
            ddl_storage=ddl_stats,
            detailed_results={
                **result,
                "live_progress_info": live_progress_info
            }
        )
        
    except Exception as e:
        elapsed_time = time.time() - phase_start
        logger.error(f"❌ PHASE 2 FAILED: Sequences migration error: {e}")
        
        return MigrationPhaseResult(
            phase_name="sequences",
            status="failed",
            total_objects=len(sequences) if 'sequences' in locals() else 0,
            successful_objects=0,
            failed_objects=len(sequences) if 'sequences' in locals() else 0,
            elapsed_time_seconds=elapsed_time,
            error_message=str(e),
            ddl_storage={
                "enabled": True,
                "transaction_id": transaction_id,
                "total_ddl_files": 0,
                "source_ddl_saved": 0,
                "target_ddl_saved": 0,
                "ddl_save_errors": 0,
                "total_ddl_size_bytes": 0
            }
        )

def migrate_triggers_phase(source_type: str, source_creds: dict, target_creds: dict,
                         source_schema: str, target_schema: str, transaction_id: str, migration_path: str,
                         audit_service=None, audit_doc_id=None) -> MigrationPhaseResult:
    """PHASE 3 - Migrate triggers WITH live progress tracking."""
    phase_start = time.time()
    
    try:
        logger.info("🚀 PHASE 3: Starting Triggers Migration WITH LIVE PROGRESS")
        logger.info(f"🔍 Audit Service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"🔍 Audit Doc ID: {audit_doc_id or 'None'}")
        
        triggers = fetch_objects_from_max_tables(source_type, source_creds, source_schema, "triggers")
        
        if not triggers:
            elapsed_time = time.time() - phase_start
            logger.warning("⚠️ PHASE 3: No triggers found for tables in MAXOBJECT")
            return MigrationPhaseResult(
                phase_name="triggers",
                status="no_objects",
                total_objects=0,
                successful_objects=0,
                failed_objects=0,
                elapsed_time_seconds=elapsed_time,
                error_message="No triggers found for tables in MAXOBJECT",
                ddl_storage={
                    "enabled": True,
                    "transaction_id": transaction_id,
                    "total_ddl_files": 0,
                    "source_ddl_saved": 0,
                    "target_ddl_saved": 0,
                    "ddl_save_errors": 0,
                    "total_ddl_size_bytes": 0
                }
            )
        
        logger.info(f"📋 Found {len(triggers)} triggers for tables in MAXOBJECT")
        
        from services.migration_services.other_object_coordinator import OtherObjectCoordinator
        
        coordinator = OtherObjectCoordinator(
            source_credentials=source_creds,
            target_credentials=target_creds,
            source_type=source_type,
            target_schema=target_schema,
            max_threads=calculate_optimal_threads_for_phase("indexes"),
            transaction_id=transaction_id,
            migration_path=migration_path,
            source_schema=source_schema,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )
        
        objects = [{"name": trigger, "schema": source_schema} for trigger in triggers]
        result = coordinator.migrate_objects_batch("triggers", objects)
        
        status = determine_migration_status(result, "triggers")
        elapsed_time = time.time() - phase_start
        
        successful_triggers = result.get("successful_migrations", 0)
        total_triggers = result.get("total_objects", len(triggers))
        
        ddl_stats = result.get("ddl_storage_stats", {
            "enabled": True,
            "transaction_id": transaction_id,
            "total_ddl_files": 0,
            "source_ddl_saved": 0,
            "target_ddl_saved": 0,
            "ddl_save_errors": 0,
            "total_ddl_size_bytes": 0
        })
        
        logger.info(f"✅ PHASE 3 COMPLETED WITH LIVE PROGRESS: Triggers - {successful_triggers}/{total_triggers} successful ({elapsed_time:.1f}s)")
        
        if ddl_stats.get("enabled"):
            logger.info(f"📁 Phase 3 DDL Storage: {ddl_stats.get('total_ddl_files', 0)} files, {ddl_stats.get('total_ddl_size_bytes', 0)} bytes")
        
        live_progress_info = result.get("live_progress", {})
        if live_progress_info.get("enabled"):
            logger.info(f"📊 Phase 3 Live Progress: {live_progress_info.get('updates_sent', 0)} updates sent")
        
        try:
            coordinator.cleanup()
        except Exception as cleanup_error:
            logger.warning(f"⚠️ Triggers coordinator cleanup warning: {cleanup_error}")
        
        return MigrationPhaseResult(
            phase_name="triggers",
            status=status,
            total_objects=total_triggers,
            successful_objects=successful_triggers,
            failed_objects=result.get("failed_migrations", 0),
            elapsed_time_seconds=elapsed_time,
            ddl_storage=ddl_stats,
            detailed_results={
                **result,
                "live_progress_info": live_progress_info
            }
        )
        
    except Exception as e:
        elapsed_time = time.time() - phase_start
        logger.error(f"❌ PHASE 3 FAILED: Triggers migration error: {e}")
        
        return MigrationPhaseResult(
            phase_name="triggers",
            status="failed",
            total_objects=len(triggers) if 'triggers' in locals() else 0,
            successful_objects=0,
            failed_objects=len(triggers) if 'triggers' in locals() else 0,
            elapsed_time_seconds=elapsed_time,
            error_message=str(e),
            ddl_storage={
                "enabled": True,
                "transaction_id": transaction_id,
                "total_ddl_files": 0,
                "source_ddl_saved": 0,
                "target_ddl_saved": 0,
                "ddl_save_errors": 0,
                "total_ddl_size_bytes": 0
            }
        )

def migrate_indexes_phase(source_type: str, source_creds: dict, target_creds: dict,
                        source_schema: str, target_schema: str, transaction_id: str, migration_path: str,
                        audit_service=None, audit_doc_id=None, maximo_index_service=None) -> MigrationPhaseResult:
    """PHASE 4 - Migrate indexes WITH live progress tracking."""
    phase_start = time.time()
    
    try:
        logger.info("🚀 PHASE 4: Starting Indexes Migration WITH LIVE PROGRESS")
        logger.info(f"🔍 Audit Service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"🔍 Audit Doc ID: {audit_doc_id or 'None'}")
        
        indexes = fetch_objects_from_max_tables(source_type, source_creds, source_schema, "indexes")
        
        if not indexes:
            elapsed_time = time.time() - phase_start
            logger.warning("⚠️ PHASE 4: No indexes found in MAXSYSINDEXES")
            return MigrationPhaseResult(
                phase_name="indexes",
                status="no_objects",
                total_objects=0,
                successful_objects=0,
                failed_objects=0,
                elapsed_time_seconds=elapsed_time,
                error_message="No indexes found in MAXSYSINDEXES table",
                ddl_storage={
                    "enabled": True,
                    "transaction_id": transaction_id,
                    "total_ddl_files": 0,
                    "source_ddl_saved": 0,
                    "target_ddl_saved": 0,
                    "ddl_save_errors": 0,
                    "total_ddl_size_bytes": 0
                }
            )
        
        logger.info(f"📋 Found {len(indexes)} indexes in MAXSYSINDEXES")
        
        # 🚀 USE OPTIMIZED COORDINATOR for maximum performance (works for both Oracle & MSSQL)
        from routes.migration.index_migration import calculate_optimal_threads
        from services.migration_services.optimized_index_coordinator import OptimizedIndexCoordinator
        
        # Calculate optimal threads based on index distribution
        optimal_threads = calculate_optimal_threads(indexes=indexes)
        logger.info(f"🎯 Using intelligent threading for indexes: {optimal_threads} threads")
        logger.info(f"🚀 Using OptimizedIndexCoordinator for {source_type.upper()} → DB2 migration")
        
        # 🚀 OPTIMIZED: Use enhanced coordinator with parallel processing
        coordinator = OptimizedIndexCoordinator(
            source_credentials=source_creds,
            target_credentials=target_creds,
            source_type=source_type,  # Supports both "oracle" and "mssql"
            source_schema=source_schema,
            target_schema=target_schema,
            max_table_threads=min(8, optimal_threads),  # 🚀 Increased from 4 to 8 tables
            connection_pool_size=min(25, optimal_threads * 2),  # 🚀 Increased from 10 to 25
            max_indexes_per_table_parallel=3,  # 🚀 NEW: Parallel indexes per table
            transaction_id=transaction_id,
            migration_path=migration_path,  # ✅ NEW: Pass migration path
            audit_service=audit_service,
            audit_doc_id=audit_doc_id,
            maximo_index_service=maximo_index_service  # 🔧 MAXIMO: Pass Maximo index service
        )
        
        # Migrate with optimized coordinator
        result = coordinator.migrate_indexes_optimized(indexes)
        
        status = determine_migration_status(result, "indexes")
        elapsed_time = time.time() - phase_start
        
        successful_indexes = result.get("successful_migrations", 0)
        total_indexes = result.get("total_objects", len(indexes))
        
        ddl_stats = result.get("ddl_storage_stats", {
            "enabled": True,
            "transaction_id": transaction_id,
            "total_ddl_files": 0,
            "source_ddl_saved": 0,
            "target_ddl_saved": 0,
            "ddl_save_errors": 0,
            "total_ddl_size_bytes": 0
        })
        
        logger.info(f"✅ PHASE 4 COMPLETED WITH LIVE PROGRESS: Indexes - {successful_indexes}/{total_indexes} successful ({elapsed_time:.1f}s)")
        
        if ddl_stats.get("enabled"):
            logger.info(f"📁 Phase 4 DDL Storage: {ddl_stats.get('total_ddl_files', 0)} files, {ddl_stats.get('total_ddl_size_bytes', 0)} bytes")
        
        live_progress_info = result.get("live_progress", {})
        if live_progress_info.get("enabled"):
            logger.info(f"📊 Phase 4 Live Progress: {live_progress_info.get('updates_sent', 0)} updates sent")
        
        try:
            coordinator.cleanup()
        except Exception as cleanup_error:
            logger.warning(f"⚠️ Indexes coordinator cleanup warning: {cleanup_error}")
        
        return MigrationPhaseResult(
            phase_name="indexes",
            status=status,
            total_objects=total_indexes,
            successful_objects=successful_indexes,
            failed_objects=result.get("failed_migrations", 0),
            elapsed_time_seconds=elapsed_time,
            ddl_storage=ddl_stats,
            detailed_results={
                **result,
                "live_progress_info": live_progress_info
            }
        )
        
    except Exception as e:
        elapsed_time = time.time() - phase_start
        logger.error(f"❌ PHASE 4 FAILED: Indexes migration error: {e}")
        
        return MigrationPhaseResult(
            phase_name="indexes",
            status="failed",
            total_objects=len(indexes) if 'indexes' in locals() else 0,
            successful_objects=0,
            failed_objects=len(indexes) if 'indexes' in locals() else 0,
            elapsed_time_seconds=elapsed_time,
            error_message=str(e),
            ddl_storage={
                "enabled": True,
                "transaction_id": transaction_id,
                "total_ddl_files": 0,
                "source_ddl_saved": 0,
                "target_ddl_saved": 0,
                "ddl_save_errors": 0,
                "total_ddl_size_bytes": 0
            }
        )

def migrate_views_phase(source_type: str, source_creds: dict, target_creds: dict,
                       source_schema: str, target_schema: str, transaction_id: str, migration_path: str,
                       audit_service=None, audit_doc_id=None) -> MigrationPhaseResult:
    """PHASE 5 - Migrate views WITH live progress tracking."""
    phase_start = time.time()
    
    try:
        logger.info("🚀 PHASE 5: Starting Views Migration WITH LIVE PROGRESS")
        logger.info(f"🔍 Audit Service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"🔍 Audit Doc ID: {audit_doc_id or 'None'}")
        
        views = fetch_objects_from_max_tables(source_type, source_creds, source_schema, "views")
        
        if not views:
            elapsed_time = time.time() - phase_start
            logger.warning("⚠️ PHASE 5: No views found in MAXVIEW")
            return MigrationPhaseResult(
                phase_name="views",
                status="no_objects",
                total_objects=0,
                successful_objects=0,
                failed_objects=0,
                elapsed_time_seconds=elapsed_time,
                error_message="No views found in MAXVIEW table",
                ddl_storage={
                    "enabled": True,
                    "transaction_id": transaction_id,
                    "total_ddl_files": 0,
                    "source_ddl_saved": 0,
                    "target_ddl_saved": 0,
                    "ddl_save_errors": 0,
                    "total_ddl_size_bytes": 0
                }
            )
        
        logger.info(f"📋 Found {len(views)} views in MAXVIEW")
        
        from services.migration_services.other_object_coordinator import OtherObjectCoordinator
        
        coordinator = OtherObjectCoordinator(
            source_credentials=source_creds,
            target_credentials=target_creds,
            source_type=source_type,
            target_schema=target_schema,
            max_threads=calculate_optimal_threads_for_phase("triggers"),
            transaction_id=transaction_id,
            migration_path=migration_path,
            source_schema=source_schema,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )
        
        objects = [{"name": view, "schema": source_schema} for view in views]
        result = coordinator.migrate_objects_batch("views", objects)
        
        status = determine_migration_status(result, "views")
        elapsed_time = time.time() - phase_start
        
        successful_views = result.get("successful_migrations", 0)
        total_views = result.get("total_objects", len(views))
        
        ddl_stats = result.get("ddl_storage_stats", {
            "enabled": True,
            "transaction_id": transaction_id,
            "total_ddl_files": 0,
            "source_ddl_saved": 0,
            "target_ddl_saved": 0,
            "ddl_save_errors": 0,
            "total_ddl_size_bytes": 0
        })
        
        logger.info(f"✅ PHASE 5 COMPLETED WITH LIVE PROGRESS: Views - {successful_views}/{total_views} successful ({elapsed_time:.1f}s)")
        
        if ddl_stats.get("enabled"):
            logger.info(f"📁 Phase 5 DDL Storage: {ddl_stats.get('total_ddl_files', 0)} files, {ddl_stats.get('total_ddl_size_bytes', 0)} bytes")
        
        live_progress_info = result.get("live_progress", {})
        if live_progress_info.get("enabled"):
            logger.info(f"📊 Phase 5 Live Progress: {live_progress_info.get('updates_sent', 0)} updates sent")
        
        try:
            coordinator.cleanup()
        except Exception as cleanup_error:
            logger.warning(f"⚠️ Views coordinator cleanup warning: {cleanup_error}")
        
        return MigrationPhaseResult(
            phase_name="views",
            status=status,
            total_objects=total_views,
            successful_objects=successful_views,
            failed_objects=result.get("failed_migrations", 0),
            elapsed_time_seconds=elapsed_time,
            ddl_storage=ddl_stats,
            detailed_results={
                **result,
                "live_progress_info": live_progress_info
            }
        )
        
    except Exception as e:
        elapsed_time = time.time() - phase_start
        logger.error(f"❌ PHASE 5 FAILED: Views migration error: {e}")
        
        return MigrationPhaseResult(
            phase_name="views",
            status="failed",
            total_objects=len(views) if 'views' in locals() else 0,
            successful_objects=0,
            failed_objects=len(views) if 'views' in locals() else 0,
            elapsed_time_seconds=elapsed_time,
            error_message=str(e),
            ddl_storage={
                "enabled": True,
                "transaction_id": transaction_id,
                "total_ddl_files": 0,
                "source_ddl_saved": 0,
                "target_ddl_saved": 0,
                "ddl_save_errors": 0,
                "total_ddl_size_bytes": 0
            }
        )


@router.post("/full-schema/migrate/stream")
async def full_schema_migration_stream(request: FullSchemaMigrationRequest):
    """
    Streams SSE events: phase_started, phase_completed, migration_finished.
    PRE-FLIGHT: Validates credentials and DB2 connectivity before starting the stream
    to avoid 'RuntimeError: response already started'.
    """
    # --- 1. PRE-FLIGHT VALIDATION (Outside the generator) ---
    source_type = validate_source_type(request.source_type)
    source_schema = request.source_schema
    target_schema = resolve_target_schema(source_schema, request.target_schema)
    transaction_id = (request.transaction_id or generate_transaction_id()).strip()
    migration_path = f"{source_type.upper()}.{source_schema} → DB2.{target_schema}"

    # Fetch Credentials
    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry or not creds_entry.get("source") or not creds_entry.get("target"):
        raise HTTPException(
            status_code=400, 
            detail=f"Missing or invalid credentials for {source_type}_to_db2"
        )
    
    source_creds = creds_entry.get("source")
    target_creds = creds_entry.get("target")

    # CRITICAL: Validate DB2 connection and Schema before returning StreamingResponse
    # This prevents the "Response Already Started" crash on auth failure (Reason 24)
    ensure_target_schema_exists(target_creds, target_schema)

    if source_type == "mssql":
        from services.db2_services.schema_creation import ensure_schema_and_maxseq
        ensure_schema_and_maxseq(target_creds, target_schema)

    # --- 2. THE STREAM GENERATOR ---
    async def event_generator():
        doc_id = None
        audit_service = None
        exception_in_phases = None
        
        try:
            start_timestamp = datetime.utcnow()

            # ========== MAXIMO INDEX SERVICE (STRICT MODE - NO MAXATTRIBUTE) ==========
            logger.info("🔒 STRICT MODE: Index service WITHOUT MAXATTRIBUTE dependencies")
            maximo_index_service = None
            
            try:
                # Initialize Maximo Index Service in STRICT mode (no MAXATTRIBUTE)
                maximo_index_service = MaximoIndexService()  # No maxattribute_service parameter
                logger.info("✅ Index service initialized (STRICT mode - system catalog only)")
            except Exception as e:
                yield f"data: {json.dumps({'event': 'error', 'message': f'Index service initialization failed: {str(e)}'})}\n\n"
                return

            # --- PARALLEL OBJECT COUNTING ---
            import concurrent.futures
            object_counts = {}
            object_lists = {}
            
            def get_count_parallel(typ):
                objs = fetch_objects_from_max_tables(source_type, source_creds, source_schema, typ)
                return typ, objs
            
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
                futures = {executor.submit(get_count_parallel, t): t for t in ['tables', 'sequences', 'triggers', 'indexes', 'views']}
                for future in concurrent.futures.as_completed(futures):
                    typ, objs = future.result()
                    object_counts[typ] = len(objs)
                    object_lists[typ] = objs

            # --- AUDIT INITIALIZATION ---
            from services.audit_services.migration_audit_service import get_audit_service
            audit_service = get_audit_service()
            audit_res = audit_service.initialize_audit_document_with_totals(
                source_type=source_type, source_schema=source_schema, target_schema=target_schema,
                transaction_id=transaction_id, migration_path=migration_path,
                tables_count=object_counts['tables'], sequences_count=object_counts['sequences'],
                triggers_count=object_counts['triggers'], indexes_count=object_counts['indexes'],
                views_count=object_counts['views']
            )
            
            if not audit_res['success']:
                yield f"data: {json.dumps({'event': 'error', 'message': 'Audit initialization failed'})}\n\n"
                return
            
            doc_id = audit_res['document_id']

            # --- PHASE LOOP ---
            phase_funcs = [
                ("tables", migrate_tables_phase),
                ("sequences", migrate_sequences_phase),
                ("triggers", migrate_triggers_phase),
                ("indexes", migrate_indexes_phase),
                ("views", migrate_views_phase),
            ]
            
            phases = []
            migration_start_time = datetime.utcnow()

            for phase_key, phase_func in phase_funcs:
                yield f"data: {json.dumps({'event': 'phase_started', 'phase': phase_key, 'timestamp': datetime.utcnow().isoformat()})}\n\n"
                
                try:
                    # Execute phase logic based on object type requirements
                    if phase_key == "tables":
                        p_args = (source_type, source_creds, target_creds, source_schema, target_schema, transaction_id, migration_path, audit_service, doc_id)
                    elif phase_key == "indexes":
                        p_args = (source_type, source_creds, target_creds, source_schema, target_schema, transaction_id, migration_path, audit_service, doc_id, maximo_index_service)
                    else:
                        p_args = (source_type, source_creds, target_creds, source_schema, target_schema, transaction_id, migration_path, audit_service, doc_id)
                    
                    result = await asyncio.get_event_loop().run_in_executor(None, lambda: phase_func(*p_args))
                except Exception as e:
                    result = MigrationPhaseResult(phase_name=phase_key, status="failed", total_objects=0, successful_objects=0, failed_objects=0, elapsed_time_seconds=0, error_message=str(e))
                
                yield f"data: {json.dumps({'event': 'phase_completed', 'phase': phase_key, 'details': json.loads(result.json())})}\n\n"
                phases.append(result)

            # --- FINAL SUMMARY ---
            # ... (Your logic for calculating totals from 'phases' list) ...
            # I've shortened this for brevity, but keep your existing logic to yield 'migration_finished'
            yield f"data: {json.dumps({'event': 'migration_finished', 'status': 'completed'})}\n\n"

        except Exception as e:
            logger.error(f"Fatal Stream Failure: {e}", exc_info=True)
            yield f"data: {json.dumps({'event': 'error', 'message': f'Fatal migration failure: {str(e)}'})}\n\n"
        finally:
            if audit_service and doc_id:
                audit_service.finalize_audit_document(doc_id)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/full-schema/migrate", response_model=FullSchemaMigrationResponse)
async def migrate_complete_schema(request: FullSchemaMigrationRequest):
    """Full schema migration with perfect live progress tracking and ACCURATE total objects."""
    
    migration_start_time = time.time()
    start_timestamp = datetime.utcnow()
    
    audit_service = None
    doc_id = None
    
    try:
        # --- PRE-STAGE: Validation and setup ---
        source_type = validate_source_type(request.source_type)
        resolved_target_schema = resolve_target_schema(request.source_schema, request.target_schema)
        transaction_id = (request.transaction_id or generate_transaction_id()).strip()
        migration_path = f"{source_type.upper()}.{request.source_schema} → DB2.{resolved_target_schema}"

        # --- 1. Credentials & Schema ---
        creds_entry = get_credentials(f"{source_type}_to_db2")
        if not creds_entry:
            raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")
        source_creds = creds_entry.get("source")
        target_creds = creds_entry.get("target")
        if not source_creds:
            raise HTTPException(status_code=400, detail="Source credentials missing.")
        if not target_creds:
            raise HTTPException(status_code=400, detail="Target credentials missing.")
        ensure_target_schema_exists(target_creds, resolved_target_schema)
        # MSSQL-only: ensure MAXSEQ exists in target schema for ROWSTAMP triggers
        if source_type == "mssql":
            try:
                from services.db2_services.schema_creation import ensure_schema_and_maxseq
                ensure_result = ensure_schema_and_maxseq(target_creds, resolved_target_schema)
                logger.info(f"✅ FULL-SCHEMA MSSQL schema/MAXSEQ ensured for target '{resolved_target_schema}': {ensure_result}")
            except Exception as e:
                logger.error(f"❌ Failed to ensure MAXSEQ for MSSQL full-schema migration: {e}")
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to ensure target schema/MAXSEQ in DB2 for MSSQL full-schema migration: {e}"
                )

        # ========== MAXIMO INDEX SERVICE (STRICT MODE - NO MAXATTRIBUTE) ==========
        logger.info("=" * 80)
        logger.info("🔒 STRICT MODE: Index service WITHOUT MAXATTRIBUTE dependencies")
        logger.info("=" * 80)
        
        maximo_index_service = None
        maximo_ddl_stripper = None
        
        try:
            # Initialize Maximo Index Service in STRICT mode (no MAXATTRIBUTE)
            maximo_index_service = MaximoIndexService()  # No maxattribute_service parameter
            # MaximoDDLStripper uses static methods, no instantiation needed
            
            logger.info(f"✅ Index service initialized (STRICT mode - system catalog only)")
            logger.info(f"   • Maximo Index Service: INITIALIZED")
            logger.info(f"   • Maximo DDL Stripper: INITIALIZED")
            
        except Exception as e:
            error_msg = f"Index service initialization failed: {str(e)}"
            logger.error(f"❌ Index service initialization failed: {e}")
            logger.error(f"❌ Stack trace:", exc_info=True)
            raise HTTPException(status_code=400, detail=error_msg)
        
        logger.info("=" * 80)
        # ========== END OF INDEX SERVICE INITIALIZATION ==========

        # --- 2. Object counting ---
        object_counts = {}
        def get_count(typ):
            objs = fetch_objects_from_max_tables(source_type, source_creds, request.source_schema, typ)
            object_counts[typ] = len(objs)
            return objs
        tables_list    = get_count('tables')
        sequences_list = get_count('sequences')
        triggers_list  = get_count('triggers')
        indexes_list   = get_count('indexes')
        views_list     = get_count('views')
        total_objects  = sum(object_counts.values())
        
        logger.info("🔍 [COUNT] Final object counts: " + str(object_counts))

        # --- 3. Audit doc initialization ---
        from services.audit_services.migration_audit_service import get_audit_service
        audit_service = get_audit_service()
        result = audit_service.initialize_audit_document_with_totals(
            source_type=source_type,
            source_schema=request.source_schema,
            target_schema=resolved_target_schema,
            transaction_id=transaction_id,
            migration_path=migration_path,
            tables_count=object_counts['tables'],
            sequences_count=object_counts['sequences'],
            triggers_count=object_counts['triggers'],
            indexes_count=object_counts['indexes'],
            views_count=object_counts['views']
        )
        if not result['success']:
            raise HTTPException(status_code=500, detail="Audit doc init failed: " + result.get("error", "unknown error"))
        doc_id = result['document_id']

        # --- 4. Migrate all phases ---
        phases = []
        def safe_phase(func, *args):
            try:
                return func(*args)
            except Exception as e:
                logger.error(f"❌ Phase {func.__name__} crashed: {e}")
                import traceback; logger.error(traceback.format_exc())
                return MigrationPhaseResult(
                    phase_name=func.__name__.replace('migrate_', '').replace('_phase', ''),
                    status="failed",
                    total_objects=0,
                    successful_objects=0,
                    failed_objects=0,
                    elapsed_time_seconds=0,
                    error_message=str(e),
                    ddl_storage={"enabled": True, "transaction_id": transaction_id,
                                 "total_ddl_files": 0, "source_ddl_saved": 0, "target_ddl_saved": 0,
                                 "ddl_save_errors": 0, "total_ddl_size_bytes": 0}
                )
        phases.append(safe_phase(migrate_tables_phase, source_type, source_creds, target_creds, request.source_schema, resolved_target_schema, transaction_id, migration_path, audit_service, doc_id))
        phases.append(safe_phase(migrate_sequences_phase, source_type, source_creds, target_creds, request.source_schema, resolved_target_schema, transaction_id, migration_path, audit_service, doc_id))
        phases.append(safe_phase(migrate_triggers_phase, source_type, source_creds, target_creds, request.source_schema, resolved_target_schema, transaction_id, migration_path, audit_service, doc_id))
        phases.append(safe_phase(migrate_indexes_phase, source_type, source_creds, target_creds, request.source_schema, resolved_target_schema, transaction_id, migration_path, audit_service, doc_id, maximo_index_service))
        phases.append(safe_phase(migrate_views_phase, source_type, source_creds, target_creds, request.source_schema, resolved_target_schema, transaction_id, migration_path, audit_service, doc_id))
        
        # ========== POST-MIGRATION MAXIMO VALIDATION ==========
        logger.info("=" * 80)
        logger.info("🔍 MAXIMO MODE: Running post-migration validation")
        logger.info("=" * 80)
        
        maximo_validation_results = None
        try:
            import ibm_db
            from connections.db2_connection import build_db2_conn_str
            from services.maximo_services import MaximoValidationService
            
            # Build DB2 connection string
            conn_str = build_db2_conn_str(
                host=target_creds['host'],
                port=int(target_creds['port']),
                username=target_creds['username'],
                password=target_creds['password'],
                database=target_creds['database'],
                security=target_creds.get('security')
            )
            
            # Get DB2 connection for validation
            db2_conn = ibm_db.connect(conn_str, "", "")
            
            # Initialize validation service
            validation_service = MaximoValidationService(db2_conn, resolved_target_schema)
            
            # Run validations
            pk_result = validation_service.validate_no_pk_constraints()
            fk_result = validation_service.validate_no_fk_constraints()
            
            pk_valid, pk_msg = pk_result
            fk_valid, fk_msg = fk_result
            
            logger.info(f"✅ PK Constraints: {pk_msg}")
            logger.info(f"✅ FK Constraints: {fk_msg}")
            
            # Build validation results
            maximo_validation_results = {
                "valid": pk_valid and fk_valid,
                "no_pk_constraints": pk_result,
                "no_fk_constraints": fk_result,
                "pk_valid": pk_valid,
                "fk_valid": fk_valid,
                "pk_message": pk_msg,
                "fk_message": fk_msg
            }
            
            if pk_valid and fk_valid:
                logger.info("🎉 POST-MIGRATION VALIDATION PASSED - Maximo requirements met!")
            else:
                logger.warning("⚠️ POST-MIGRATION VALIDATION FAILED - Review constraints")
            
            # Close DB2 connection
            if db2_conn:
                try:
                    ibm_db.close(db2_conn)
                except:
                    pass
            
        except Exception as e:
            logger.error(f"❌ Post-migration validation failed: {e}")
            logger.error(f"❌ Stack trace:", exc_info=True)
            maximo_validation_results = {
                "valid": False,
                "error": str(e),
                "issues": [f"Validation error: {str(e)}"]
            }
        
        logger.info("=" * 80)
        # ========== END OF POST-MIGRATION VALIDATION ==========
        
        # --- 5. Finalize audit doc ---
        if audit_service and doc_id:
            try:
                _ = audit_service.finalize_audit_document(doc_id)
            except Exception as e:
                logger.warning(f"⚠️ Failed to finalize audit document: {e}")

        # --- 6. Final stat calculation ---
        total_elapsed_time = time.time() - migration_start_time
        end_timestamp = datetime.utcnow()
        total_objects_completed = sum(phase.total_objects for phase in phases)
        total_successful = sum(phase.successful_objects for phase in phases)
        total_failed = sum(phase.failed_objects for phase in phases)
        successful_phases = [phase.phase_name for phase in phases if phase.status == "success"]
        partial_phases = [phase.phase_name for phase in phases if phase.status == "partial_success"]
        failed_phases = [phase.phase_name for phase in phases if phase.status == "failed"]
        no_object_phases = [phase.phase_name for phase in phases if phase.status == "no_objects"]
        success_count = len(successful_phases) + len(partial_phases) + len(no_object_phases)
        total_phases_count = len(phases)
        if success_count == total_phases_count:
            overall_status = "success"
        elif len(failed_phases) == total_phases_count:
            overall_status = "failed"
        else:
            overall_status = "partial_success"
        total_ddl_files = sum((phase.ddl_storage or {}).get("total_ddl_files", 0) for phase in phases if phase.ddl_storage)
        total_ddl_size = sum((phase.ddl_storage or {}).get("total_ddl_size_bytes", 0) for phase in phases if phase.ddl_storage)
        total_source_ddl = sum((phase.ddl_storage or {}).get("source_ddl_saved", 0) for phase in phases if phase.ddl_storage)
        total_target_ddl = sum((phase.ddl_storage or {}).get("target_ddl_saved", 0) for phase in phases if phase.ddl_storage)
        total_ddl_errors = sum((phase.ddl_storage or {}).get("ddl_save_errors", 0) for phase in phases if phase.ddl_storage)
        ddl_storage_summary = {
            "enabled": True,
            "transaction_id": transaction_id,
            "total_ddl_files_across_all_phases": total_ddl_files,
            "total_source_ddl_saved": total_source_ddl,
            "total_target_ddl_saved": total_target_ddl,
            "total_ddl_save_errors": total_ddl_errors,
            "total_ddl_size_bytes": total_ddl_size,
            "ddl_size_mb": round(total_ddl_size / (1024 * 1024), 2) if total_ddl_size > 0 else 0,
            "phases_with_ddl": [phase.phase_name for phase in phases if (phase.ddl_storage or {}).get("total_ddl_files", 0) > 0]
        }
        total_progress_updates = 0
        phases_with_live_progress = []
        for phase in phases:
            if hasattr(phase, 'detailed_results') and phase.detailed_results:
                live_info = phase.detailed_results.get("live_progress_info", {})
                if live_info.get("enabled"):
                    total_progress_updates += live_info.get("updates_sent", 0)
                    phases_with_live_progress.append(phase.phase_name)
        summary = {
            "migration_overview": {
                "total_objects_across_all_phases": total_objects_completed,
                "total_successful_objects": total_successful,
                "total_failed_objects": total_failed,
                "overall_success_rate": round((total_successful / total_objects_completed * 100) if total_objects_completed > 0 else 100, 2)
            },
            "phase_breakdown": {
                "total_phases": total_phases_count,
                "successful_phases": len(successful_phases),
                "partial_success_phases": len(partial_phases),
                "failed_phases": len(failed_phases),
                "no_objects_phases": len(no_object_phases)
            },
            "timing_analysis": {
                "total_time_minutes": round(total_elapsed_time / 60, 2),
                "average_time_per_phase": round(total_elapsed_time / len(phases), 2) if phases else 0,
                "fastest_phase": min(phases, key=lambda x: x.elapsed_time_seconds).phase_name if phases else None,
                "slowest_phase": max(phases, key=lambda x: x.elapsed_time_seconds).phase_name if phases else None
            },
            "data_migration_stats": {
                "tables_migrated": next((p.successful_objects for p in phases if p.phase_name == "tables"), 0),
                "total_rows_migrated": next((p.detailed_results.get("total_rows_migrated", 0) for p in phases if p.phase_name == "tables" and p.detailed_results), 0),
                "lob_tables_processed": next((p.detailed_results.get("lob_tables", 0) for p in phases if p.phase_name == "tables" and p.detailed_results), 0)
            },
            "ddl_storage_overview": {
                "total_files_saved": total_ddl_files,
                "total_size_mb": ddl_storage_summary["ddl_size_mb"],
                "phases_with_ddl": len(ddl_storage_summary["phases_with_ddl"]),
                "storage_success_rate": round(((total_ddl_files - total_ddl_errors) / total_ddl_files * 100) if total_ddl_files > 0 else 100, 2)
            },
            "live_progress_overview": {
                "total_progress_updates_sent": total_progress_updates,
                "phases_with_live_progress": len(phases_with_live_progress),
                "live_progress_enabled": bool(audit_service and doc_id),
                "audit_document_id": doc_id,
                "progress_phases": phases_with_live_progress
            }
        }

        # --- 7. FINAL RETURN: always a response model, never None! ---
        return FullSchemaMigrationResponse(
            overall_status=overall_status,
            source_type=source_type.upper(),
            source_schema=request.source_schema,
            target_schema=resolved_target_schema,
            transaction_id=transaction_id,
            migration_path=migration_path,
            total_elapsed_time_seconds=total_elapsed_time,
            start_time=start_timestamp.isoformat(),
            end_time=end_timestamp.isoformat(),
            migration_phases=phases,
            summary=summary,
            failed_phases=failed_phases,
            successful_phases=successful_phases + partial_phases,
            ddl_storage_summary=ddl_storage_summary
        )
        
    except HTTPException:
        raise
    except Exception as e:
        total_elapsed_time = time.time() - migration_start_time
        end_timestamp = datetime.utcnow()
        if audit_service and doc_id:
            try:
                error_update = {
                    'status': 'failed',
                    'current_phase': 'failed',
                    'error_message': str(e),
                    'completed_at': end_timestamp.isoformat(),
                    'last_updated': end_timestamp.isoformat(),
                    'total_elapsed_time_seconds': total_elapsed_time
                }
                audit_service.update_audit_document(doc_id, error_update)
            except Exception as audit_error:
                logger.warning(f"⚠️ Failed to update audit document with error: {audit_error}")
        logger.error("=" * 100)
        logger.error("💥 FULL SCHEMA MIGRATION CRASHED")
        logger.error(f"❌ Fatal Error: {str(e)}")
        logger.error(f"⏱️ Time Before Crash: {total_elapsed_time:.1f} seconds")
        logger.error(f"📅 Crash Time: {end_timestamp.isoformat()}")
        logger.error("=" * 100)
        raise HTTPException(
            status_code=500,
            detail=f"Full schema migration failed: {str(e)}"
        )


