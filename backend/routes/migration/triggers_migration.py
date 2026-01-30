from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
import logging
from datetime import datetime
import multiprocessing
import asyncio
import json

from utils.credentials_store import get_credentials

router = APIRouter()
logger = logging.getLogger(__name__)

class TriggerMigrationRequest(BaseModel):
    source_type: str
    source_schema: str
    triggers: Optional[List[str]] = None
    target_schema: Optional[str] = None
    max_threads: Optional[int] = None
    force_mode: Optional[str] = "standard"
    skip_failed_triggers: Optional[bool] = True
    transaction_id: Optional[str] = None
    enable_progress_tracking: Optional[bool] = True

class TriggerInfoRequest(BaseModel):
    source_type: str
    source_schema: str
    triggers: Optional[List[str]] = None
    transaction_id: Optional[str] = None

def get_supported_source_types() -> List[str]:
    return ['oracle', 'mssql']

def validate_source_type(source_type: str) -> str:
    st = source_type.lower()
    if st not in get_supported_source_types():
        raise ValueError(f"Unsupported source type '{source_type}'. Supported: {get_supported_source_types()}")
    return st

def calculate_optimal_threads(requested_threads: Optional[int] = None, min_threads: int = 5) -> int:
    try:
        total_cores = multiprocessing.cpu_count()
        max_allowed = max(min_threads, int(total_cores * 0.6))
        if requested_threads:
            optimal = max(min_threads, min(requested_threads, max_allowed))
        else:
            if total_cores >= 32:
                optimal = min(max_allowed, 16)
            elif total_cores >= 16:
                optimal = min(max_allowed, 8)
            else:
                optimal = min_threads
        return optimal
    except Exception as e:
        logger.warning(f"Thread calc failed, using min={min_threads}: {e}")
        return min_threads

def fetch_triggers_by_source_type(source_type: str, source_creds: dict, source_schema: str) -> List[str]:
    source_type = validate_source_type(source_type)
    if source_type == "oracle":
        from services.oracle_services.oracle_fetch import fetch_oracle_triggers
        return fetch_oracle_triggers(source_creds, source_schema)
    elif source_type == "mssql":
        from services.sql_services.mssql_fetch import fetch_mssql_triggers
        return fetch_mssql_triggers(source_schema)
    else:
        raise ValueError(f"Trigger fetching not implemented for {source_type}")

def initialize_progress_tracking(source_type: str, source_schema: str, target_schema: str, transaction_id: str, enable_progress: bool, triggers_count: int):
    """✅ FIXED: Initialize progress tracking with accurate totals (like tables/sequences)"""
    if not enable_progress or not transaction_id:
        return None, None
    try:
        from services.audit_services.migration_audit_service import get_audit_service
        audit_service = get_audit_service()
        migration_path = f"{source_type.upper()}.{source_schema} → DB2.{target_schema}"
        
        # ✅ CRITICAL FIX: Use initialize_audit_document_with_totals (like tables/sequences)
        result = audit_service.initialize_audit_document_with_totals(
            source_type=source_type,
            source_schema=source_schema,
            target_schema=target_schema,
            transaction_id=transaction_id,
            migration_path=migration_path,
            tables_count=0,
            sequences_count=0,
            triggers_count=triggers_count,  # ✅ Set correct total
            indexes_count=0,
            views_count=0
        )
        if result['success']:
            return audit_service, result['document_id']
        return None, None
    except Exception as e:
        logger.error(f"Progress tracking initialization failed: {e}")
        return None, None

def _sse_format(obj: dict) -> str:
    return f"data: {json.dumps(obj, default=str)}\n\n"

async def _run_coordinator_in_thread(coordinator, objects):
    return await asyncio.to_thread(coordinator.migrate_objects_batch, "triggers", objects)

@router.get("/health", operation_id="triggers_health_check")
def triggers_health_check():
    total_cores = multiprocessing.cpu_count()
    optimal_threads = calculate_optimal_threads()
    return {
        "status": "healthy",
        "service": "triggers_migration",
        "supported_sources": get_supported_source_types(),
        "timestamp": datetime.utcnow().isoformat(),
        "system_info": {
            "total_cpu_cores": total_cores,
            "optimal_threads": optimal_threads,
            "min_threads": 5,
            "max_threads": int(total_cores * 0.6),
            "thread_utilization": f"{(optimal_threads/total_cores)*100:.1f}%"
        },
        "features": {
            "transaction_id_support": True,
            "ddl_storage": True,
            "live_progress_tracking": True,
            "concurrent_migration": True,
            "dependency_validation": True,
            "intelligent_threading": True,
            "multi_ddl_support": True,
            "real_time_updates": True
        }
    }

@router.get("/triggers/{source_type}/{source_schema}")
def list_available_triggers(source_type: str, source_schema: str):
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
        triggers = fetch_triggers_by_source_type(source_type, source_creds, source_schema)
        return {
            "source_type": source_type,
            "source_schema": source_schema,
            "total_triggers": len(triggers),
            "triggers": triggers,
            "data_source": "MAXTRIGGER",
            "live_progress_support": True,
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        logger.error(f"Failed to list triggers: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list triggers: {e}")

@router.post("/analyze-triggers")
def analyze_triggers(request: TriggerInfoRequest):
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
        triggers = (request.triggers 
                    if request.triggers
                    else fetch_triggers_by_source_type(source_type, source_creds, request.source_schema))
        if not triggers:
            raise HTTPException(status_code=404, detail=f"No triggers found for {source_type}.{request.source_schema}")
        optimal_threads = calculate_optimal_threads()
        return {
            "source_type": source_type,
            "source_schema": request.source_schema,
            "transaction_id": request.transaction_id,
            "analysis": {
                "total_triggers": len(triggers),
                "estimated_migration_time_minutes": max(2, len(triggers) * 0.5),
                "complexity_score": min(10, (len(triggers) // 2) + 5),
                "recommended_threads": optimal_threads,
                "data_source": "MAXTRIGGER" if not request.triggers else "PROVIDED_LIST",
                "ddl_storage_expected_files": len(triggers) * 2 if request.transaction_id else 0,
                "complexity_factors": {
                    "ddl_conversion": "Complex trigger syntax conversion required",
                    "dependency_validation": "Table existence validation performed",
                    "multi_statement_support": "Triggers may generate multiple DDL statements"
                }
            },
            "system_recommendations": {
                "optimal_threads": optimal_threads,
                "cpu_cores": multiprocessing.cpu_count(),
                "thread_utilization": f"{(optimal_threads/multiprocessing.cpu_count())*100:.1f}%",
                "threading_strategy": "Conservative (60% CPU) due to trigger complexity"
            },
            "live_progress_tracking": {
                "supported": True,
                "enabled_when_transaction_id_provided": bool(request.transaction_id),
                "will_track_individual_triggers": bool(request.transaction_id),
                "includes_dependency_validation": True
            },
            "triggers": triggers[:100],
            "sample_size": min(len(triggers), 100),
            "truncated": len(triggers) > 100
        }
    except Exception as e:
        logger.error(f"Trigger analysis failed: {e}")
        raise HTTPException(status_code=500, detail=f"Trigger analysis failed: {e}")

@router.post("/migrate-triggers")
async def migrate_selected_triggers(request: TriggerMigrationRequest):
    if not request.triggers:
        raise HTTPException(status_code=400, detail="No triggers provided. Use /migrate-all-triggers to migrate all triggers from MAXTRIGGER.")
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry or not creds_entry.get("target"):
        raise HTTPException(status_code=400, detail=f"DB2 credentials not found for {source_type}_to_db2")
    db2_creds = creds_entry["target"]
    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")
    target_schema = request.target_schema or request.source_schema
    optimal_threads = calculate_optimal_threads(request.max_threads, min_threads=5)
    audit_service = None
    audit_doc_id = None
    if request.transaction_id and request.enable_progress_tracking:
        triggers_count = len(request.triggers)
        audit_service, audit_doc_id = initialize_progress_tracking(
            source_type, request.source_schema, target_schema,
            request.transaction_id, request.enable_progress_tracking,
            triggers_count  # ✅ Pass triggers count
        )
    if request.transaction_id and request.enable_progress_tracking and audit_service and audit_doc_id:
        async def event_generator():
            yield _sse_format({
                "event": "migration_started",
                "transaction_id": request.transaction_id,
                "migration_path": f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
                "timestamp": datetime.utcnow().isoformat()
            })
            from services.migration_services.other_object_coordinator import OtherObjectCoordinator
            coordinator = OtherObjectCoordinator(
                source_credentials=source_creds,
                target_credentials=db2_creds,
                source_type=source_type,
                target_schema=target_schema,
                max_threads=optimal_threads,
                transaction_id=request.transaction_id,
                migration_path=f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
                source_schema=request.source_schema,
                audit_service=audit_service,
                audit_doc_id=audit_doc_id
            )
            objects = [{"name": trigger, "schema": request.source_schema} for trigger in request.triggers]
            migration_task = asyncio.create_task(_run_coordinator_in_thread(coordinator, objects))
            prev_snapshot = {}
            poll_interval = 0.5
            try:
                while True:
                    doc = None
                    try:
                        doc = audit_service.get_audit_document(audit_doc_id)
                    except Exception:
                        pass
                    snapshot = {
                        "completed_objects": doc.get("progress", {}).get("completed_objects", 0) if doc else 0,
                        "successful_objects": doc.get("progress", {}).get("successful_objects", 0) if doc else 0,
                        "failed_objects": doc.get("progress", {}).get("failed_objects", 0) if doc else 0,
                        "completion_percentage": doc.get("progress", {}).get("completion_percentage", 0.0) if doc else 0.0,
                        "current_phase": doc.get("current_phase") if doc else None,
                        "current_trigger": None
                    }
                    try:
                        last_success = (doc or {}).get("results", {}).get("triggers", {}).get("success", [])
                        last_error = (doc or {}).get("results", {}).get("triggers", {}).get("error", [])
                        if last_error:
                            snapshot["current_trigger"] = last_error[-1].get("object_name")
                        elif last_success:
                            snapshot["current_trigger"] = last_success[-1].get("object_name")
                    except Exception:
                        pass
                    if snapshot != prev_snapshot:
                        yield _sse_format({"event": "progress_update", "snapshot": snapshot, "timestamp": datetime.utcnow().isoformat()})
                        prev_snapshot = snapshot
                    if migration_task.done():
                        try:
                            result = migration_task.result()
                        except Exception as e:
                            result = {"error": str(e)}
                        try:
                            audit_service.finalize_audit_document(audit_doc_id)
                        except Exception:
                            pass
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
                except Exception:
                    pass
        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Content-Type": "text/event-stream"
        }
        return StreamingResponse(event_generator(), media_type="text/event-stream", headers=headers)
    # Non-SSE fallback
    try:
        from services.migration_services.other_object_coordinator import OtherObjectCoordinator
        coordinator = OtherObjectCoordinator(
            source_credentials=source_creds,
            target_credentials=db2_creds,
            source_type=source_type,
            target_schema=target_schema,
            max_threads=optimal_threads,
            transaction_id=request.transaction_id,
            migration_path=f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
            source_schema=request.source_schema,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )
        objects = [{"name": trigger, "schema": request.source_schema} for trigger in request.triggers]
        start_time = datetime.utcnow()
        result = coordinator.migrate_objects_batch("triggers", objects)
        end_time = datetime.utcnow()
        response = {
            "status": "success",
            "source_type": source_type,
            "source_schema": request.source_schema,
            "target_schema": target_schema,
            "transaction_id": request.transaction_id,
            "performance_stats": {
                "total_triggers": result.get("total_objects", 0),
                "successful_triggers": result.get("successful_migrations", 0),
                "failed_triggers": result.get("failed_migrations", 0),
                "elapsed_time_seconds": (end_time - start_time).total_seconds(),
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat()
            },
            "ddl_storage": result.get("ddl_storage_stats", {}),
            "live_progress": result.get("live_progress", {}),
            "successful_triggers": [r["object_name"] for r in result.get("results", []) if r.get("success")],
            "failed_triggers": [r["object_name"] for r in result.get("results", []) if not r.get("success")],
            "message": f"Migration completed: {result.get('successful_migrations', 0)}/{len(request.triggers)}"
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

@router.post("/migrate-all-triggers")
async def migrate_all_triggers(request: TriggerMigrationRequest):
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
        triggers = fetch_triggers_by_source_type(source_type, source_creds, request.source_schema)
    except Exception as e:
        logger.error(f"Failed to fetch triggers from MAXTRIGGER: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch triggers from MAXTRIGGER: {e}")
    if not triggers:
        raise HTTPException(
            status_code=404,
            detail=f"No triggers found in MAXTRIGGER for {source_type.upper()} schema '{request.source_schema}'. "
                   f"Please verify MAXTRIGGER table exists and contains data."
        )
    optimal_threads = calculate_optimal_threads(request.max_threads, min_threads=5)
    request.triggers = triggers
    request.max_threads = optimal_threads
    # Delegate
    return await migrate_selected_triggers(request)

@router.get("/thread-optimization")
def get_trigger_thread_optimization_info():
    total_cores = multiprocessing.cpu_count()
    optimal_threads = calculate_optimal_threads()
    return {
        "system_info": {
            "total_cpu_cores": total_cores,
            "available_cores_60_percent": int(total_cores * 0.6),
            "optimal_threads": optimal_threads,
            "min_threads_enforced": 5,
            "thread_utilization_percent": round((optimal_threads / total_cores) * 100, 1)
        },
        "trigger_specific": {
            "threading_strategy": "Conservative (60% CPU) for trigger complexity",
            "min_threads_reason": "Triggers require careful DDL conversion and dependency validation",
            "complexity_factors": [
                "Multi-statement DDL generation",
                "Complex syntax conversion",
                "Table dependency validation",
                "Business logic preservation"
            ]
        },
        "recommendations": {
            "small_migrations": "Use auto-calculated threads (5-8)",
            "large_migrations": f"Use {optimal_threads} threads for balanced performance",
            "system_load": "Conservative threading to maintain system stability"
        },
        "ddl_storage": {
            "supported": True,
            "transaction_id_required": True,
            "expected_files_per_trigger": 2,
            "multi_statement_support": True
        },
        "live_progress": {
            "supported": True,
            "transaction_id_required": True,
            "individual_trigger_tracking": True,
            "dependency_validation_tracking": True,
            "real_time_updates": True
        }
    }

# --- END OF FILE ---
