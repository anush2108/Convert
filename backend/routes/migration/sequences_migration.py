# routes/migration/sequences_migration.py 
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
import logging
from datetime import datetime
from fastapi.responses import StreamingResponse
import asyncio
import json

from utils.credentials_store import get_credentials

router = APIRouter()
logger = logging.getLogger(__name__)

class SequenceMigrationRequest(BaseModel):
    source_type: str
    source_schema: str
    sequences: Optional[List[str]] = None
    sequences_count: Optional[int] = None
    target_schema: Optional[str] = None
    max_threads: Optional[int] = 24
    force_mode: Optional[str] = "standard"
    skip_failed_sequences: Optional[bool] = True
    transaction_id: Optional[str] = None
    enable_progress_tracking: Optional[bool] = True

class SequenceInfoRequest(BaseModel):
    source_type: str
    source_schema: str
    sequences: Optional[List[str]] = None
    transaction_id: Optional[str] = None

def get_supported_source_types() -> List[str]:
    return ['oracle', 'mssql']

def validate_source_type(source_type: str) -> str:
    source_type_lower = source_type.lower()
    supported = get_supported_source_types()
    if source_type_lower not in supported:
        raise ValueError(f"Unsupported source type '{source_type}'. Supported: {supported}")
    return source_type_lower

def fetch_sequences_by_source_type(source_type: str, source_creds: dict, source_schema: str) -> List[str]:
    source_type = validate_source_type(source_type)
    if source_type == "oracle":
        from services.oracle_services.oracle_fetch import fetch_oracle_sequences
        return fetch_oracle_sequences(source_creds, source_schema)
    elif source_type == "mssql":
        from services.sql_services.mssql_fetch import fetch_mssql_sequences
        return fetch_mssql_sequences(source_schema)
    else:
        raise ValueError(f"Sequence fetching not implemented for {source_type}")

def _sse_format(obj: dict) -> str:
    return f"data: {json.dumps(obj, default=str)}\n\n"

@router.get("/health", operation_id="sequences_health_check")
def sequences_health_check():
    return {
        "status": "healthy",
        "service": "sequences_migration",
        "supported_sources": get_supported_source_types(),
        "timestamp": datetime.utcnow().isoformat(),
        "features": {
            "transaction_id_support": True,
            "ddl_storage": True,
            "live_progress_tracking": True,
            "concurrent_migration": True,
            "maxsequence_integration": True,
            "dependency_validation": False,
            "real_time_updates": True
        }
    }

@router.get("/sequences/{source_type}/{source_schema}")
def list_available_sequences(source_type: str, source_schema: str):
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
        sequences = fetch_sequences_by_source_type(source_type, source_creds, source_schema)
        return {
            "source_type": source_type,
            "source_schema": source_schema,
            "total_sequences": len(sequences),
            "sequences": sequences,
            "data_source": "MAXSEQUENCE",
            "live_progress_support": True,
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        logger.error(f"❌ Failed to list sequences: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list sequences: {e}")

@router.post("/analyze-sequences")
def analyze_sequences(request: SequenceInfoRequest):
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if request.transaction_id:
        logger.info(f"🎯 Sequence analysis with transaction ID: {request.transaction_id}")
    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")
    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")
    try:
        if request.sequences:
            sequences = request.sequences
            logger.info(f"📋 Using provided sequence list: {len(sequences)} sequences")
        else:
            sequences = fetch_sequences_by_source_type(source_type, source_creds, request.source_schema)
            logger.info(f"📋 Fetched from MAXSEQUENCE: {len(sequences)} sequences")
        if not sequences:
            raise HTTPException(status_code=404, detail=f"No sequences found for {source_type}.{request.source_schema}")
        return {
            "source_type": source_type,
            "source_schema": request.source_schema,
            "transaction_id": request.transaction_id,
            "analysis": {
                "total_sequences": len(sequences),
                "estimated_migration_time_minutes": max(1, len(sequences) * 0.1),
                "complexity_score": min(10, len(sequences) // 5),
                "data_source": "MAXSEQUENCE" if not request.sequences else "PROVIDED_LIST",
                "ddl_storage_expected_files": len(sequences) * 2 if request.transaction_id else 0
            },
            "sequences": sequences[:100],
            "sample_size": min(len(sequences), 100),
            "truncated": len(sequences) > 100,
            "live_progress_tracking": {
                "supported": True,
                "enabled_when_transaction_id_provided": bool(request.transaction_id),
                "will_track_individual_sequences": bool(request.transaction_id)
            }
        }
    except Exception as e:
        logger.error(f"❌ Sequence analysis failed: {e}")
        raise HTTPException(status_code=500, detail=f"Sequence analysis failed: {e}")

@router.post("/migrate-sequences")
def migrate_selected_sequences(request: SequenceMigrationRequest):
    if not request.sequences:
        raise HTTPException(
            status_code=400,
            detail="No sequences provided. Use /migrate-all-sequences to migrate all sequences from MAXSEQUENCE."
        )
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
    sequences_count = request.sequences_count or len(request.sequences or [])
    audit_service, audit_doc_id = None, None
    if request.transaction_id and request.enable_progress_tracking:
        from services.audit_services.migration_audit_service import get_audit_service
        audit_service = get_audit_service()
        migration_path = f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}"
        audit_init = audit_service.initialize_audit_document_with_totals(
            source_type=source_type,
            source_schema=request.source_schema,
            target_schema=target_schema,
            transaction_id=request.transaction_id,
            migration_path=migration_path,
            tables_count=0,
            sequences_count=sequences_count,
            triggers_count=0,
            indexes_count=0,
            views_count=0,
        )
        if audit_init['success']:
            audit_doc_id = audit_init['document_id']
    # SSE streaming branch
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
                max_threads=request.max_threads,
                transaction_id=request.transaction_id,
                migration_path=f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
                source_schema=request.source_schema,
                audit_service=audit_service,
                audit_doc_id=audit_doc_id
            )
            objects = [{"name": seq, "schema": request.source_schema} for seq in request.sequences]
            migration_task = asyncio.create_task(asyncio.to_thread(coordinator.migrate_objects_batch, "sequences", objects))
            prev_snapshot = {}
            poll_interval = 0.5
            try:
                while True:
                    try:
                        doc = audit_service.get_audit_document(audit_doc_id)
                    except Exception:
                        doc = None
                    snapshot = {
                        "completed_objects": doc.get("progress", {}).get("completed_objects", 0) if doc else 0,
                        "successful_objects": doc.get("progress", {}).get("successful_objects", 0) if doc else 0,
                        "failed_objects": doc.get("progress", {}).get("failed_objects", 0) if doc else 0,
                        "completion_percentage": doc.get("progress", {}).get("completion_percentage", 0.0) if doc else 0.0,
                        "current_phase": doc.get("current_phase") if doc else None,
                        "current_sequence": None
                    }
                    try:
                        last_success = (doc or {}).get("results", {}).get("sequences", {}).get("success", [])
                        last_error = (doc or {}).get("results", {}).get("sequences", {}).get("error", [])
                        if last_error:
                            snapshot["current_sequence"] = last_error[-1].get("object_name")
                        elif last_success:
                            snapshot["current_sequence"] = last_success[-1].get("object_name")
                    except Exception:
                        pass
                    if snapshot != prev_snapshot:
                        yield _sse_format({
                            "event": "progress_update",
                            "snapshot": snapshot,
                            "timestamp": datetime.utcnow().isoformat()
                        })
                        prev_snapshot = snapshot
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
                    logger.warning(f"⚠️ Coordinator cleanup warning: {cleanup_error}")
        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Content-Type": "text/event-stream"
        }
        return StreamingResponse(event_generator(), media_type="text/event-stream", headers=headers)
    # Else, non-streaming legacy response
    try:
        from services.migration_services.other_object_coordinator import OtherObjectCoordinator
        coordinator = OtherObjectCoordinator(
            source_credentials=source_creds,
            target_credentials=db2_creds,
            source_type=source_type,
            target_schema=target_schema,
            max_threads=request.max_threads,
            transaction_id=request.transaction_id,
            migration_path=f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
            source_schema=request.source_schema,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )
        objects = [{"name": seq, "schema": request.source_schema} for seq in request.sequences]
        start_time = datetime.utcnow()
        result = coordinator.migrate_objects_batch("sequences", objects)
        end_time = datetime.utcnow()
        response = {
            "status": "success",
            "source_type": source_type,
            "source_schema": request.source_schema,
            "target_schema": target_schema,
            "transaction_id": request.transaction_id,
            "performance_stats": {
                "total_sequences": result.get("total_objects", 0),
                "successful_sequences": result.get("successful_migrations", 0),
                "failed_sequences": result.get("failed_migrations", 0),
                "elapsed_time_seconds": (end_time - start_time).total_seconds(),
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat()
            },
            "successful_sequences": [r["object_name"] for r in result.get("results", []) if r.get("success")],
            "failed_sequences": [r["object_name"] for r in result.get("results", []) if not r.get("success")],
            "message": f"✅ Sequence migration completed: {result.get('successful_migrations', 0)}/{sequences_count} sequences",
            "data_source": "MAXSEQUENCE_FILTERED"
        }
        try:
            coordinator.cleanup()
        except Exception:
            pass
        return response
    except Exception as e:
        logger.error(f"❌ Sequence migration failed: {e}")
        raise HTTPException(status_code=500, detail=f"Migration failed: {e}")

@router.post("/migrate-all-sequences")
def migrate_all_sequences(request: SequenceMigrationRequest):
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
        sequences = fetch_sequences_by_source_type(source_type, source_creds, request.source_schema)
    except Exception as e:
        logger.error(f"❌ Failed to fetch sequences from MAXSEQUENCE: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch sequences from MAXSEQUENCE: {e}")
    if not sequences:
        raise HTTPException(
            status_code=404,
            detail=f"No sequences found in MAXSEQUENCE for {source_type.upper()} schema '{request.source_schema}'."
        )
    request.sequences = sequences
    request.sequences_count = len(sequences)
    return migrate_selected_sequences(request)
