# routes/migration_progress.py

from fastapi import APIRouter, HTTPException, Query
from typing import Optional
from services.audit_services.migration_audit_service import get_audit_service

router = APIRouter()

@router.get("/migration/audit-status")
def get_migration_audit_status(
    source_type: str = Query(...),
    source_schema: str = Query(...),
    target_schema: str = Query(...)
):
    """
    Returns the latest status/progress details for the current/last migration audit document.
    Reads up-to-date audit info directly from CouchDB for 'live' polling.
    """
    audit_service = get_audit_service()
    doc_id = audit_service.generate_audit_document_id(source_type, source_schema, target_schema)
    doc = audit_service.get_audit_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="No migration status found for specified context.")
    return doc


@router.get("/migration/in-progress")
def migration_in_progress(
    source_type: str = Query(...),
    source_schema: str = Query(...),
    target_schema: str = Query(...)
):
    """
    API: Returns {"in_progress": true/false, "status": ...}
    with "status" normalized to 'in_progress' or 'completed' or 'failed'
    """
    audit_service = get_audit_service()
    doc_id = audit_service.generate_audit_document_id(source_type, source_schema, target_schema)
    doc = audit_service.get_audit_document(doc_id)
    if not doc:
        return {"in_progress": False, "status": "not_started"}
    status = doc.get("status", "unknown")
    in_progress_statuses = {"in_progress", "initializing", "running"}
    completed_statuses = {"completed", "completed_with_errors"}
    failed_statuses = {"failed", "error", "incomplete"}

    if status in in_progress_statuses:
        return {"in_progress": True, "status": "in_progress"}
    elif status in completed_statuses:
        return {"in_progress": False, "status": "completed"}
    elif status in failed_statuses:
        return {"in_progress": False, "status": "failed"}
    else:
        return {"in_progress": False, "status": status}


# @router.get("/migration/in-progress")
# def migration_in_progress(
#     source_type: str = Query(...),
#     source_schema: str = Query(...),
#     target_schema: str = Query(...)
# ):
#     """
#     Simple API: Returns {"in_progress": true/false, "status": ...}
#     """
#     audit_service = get_audit_service()
#     doc_id = audit_service.generate_audit_document_id(source_type, source_schema, target_schema)
#     doc = audit_service.get_audit_document(doc_id)
#     if not doc:
#         return {"in_progress": False, "status": "not_started"}
#     # Use the audit doc's status field to detect states — you may adjust logic as needed!
#     status = doc.get("status", "unknown")
#     in_progress_statuses = {"in_progress", "initializing", "running"}
#     in_progress = status in in_progress_statuses
#     return {"in_progress": in_progress, "status": status}
