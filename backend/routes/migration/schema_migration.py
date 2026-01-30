# routes/migration/schema_migration.py

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
import logging

from utils.credentials_store import get_credentials
from services.db2_services.schema_creation import check_schema_exists, create_db2_schema

router = APIRouter()
logger = logging.getLogger(__name__)


class SchemaMigrationRequest(BaseModel):
    source_type: str
    source_schema: str
    target_schema: Optional[str] = None  # Optional, can customize target schema


@router.post("/migrate-schema")
def migrate_schema(request: SchemaMigrationRequest):
    """
    Check if target schema exists. If not, ask user to create it or customize.
    """
    source_to_target_key = f"{request.source_type}_to_db2"
    creds_entry = get_credentials(source_to_target_key)
    if not creds_entry or not creds_entry.get("target"):
        raise HTTPException(status_code=400, detail="DB2 target credentials not found.")
    
    db2_creds = creds_entry["target"]

    target_schema = request.target_schema or request.source_schema

    # Check if target schema exists
    if not check_schema_exists(db2_creds, target_schema):
        # Here you could implement a user prompt or flag via API parameter
        # For FastAPI, you ask the user to set target_schema in request payload
        raise HTTPException(
            status_code=400,
            detail=f"Target schema '{target_schema}' does not exist in DB2. "
                   "Please provide a schema name to create or match source schema."
        )
    
    try:
        # If schema does not exist and user provided it in request
        if not check_schema_exists(db2_creds, target_schema):
            create_db2_schema(db2_creds, target_schema)
        return {
            "status": "success",
            "message": f"Schema '{target_schema}' is ready for migration in DB2."
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error creating schema in DB2: {e}")
