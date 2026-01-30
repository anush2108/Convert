# routes/oracle/fetch_oracle_objects.py

from fastapi import APIRouter, HTTPException, Query
from typing import List
from services.oracle_services.oracle_fetch import (
    fetch_oracle_schemas_from_saved,
    load_oracle_source_creds,
    fetch_oracle_tables,
    fetch_oracle_sequences,
    fetch_oracle_triggers,
    fetch_oracle_indexes,
    fetch_oracle_views,
)

router = APIRouter()

@router.get("/oracle-schemas")
def get_oracle_schemas():
    try:
        schemas = fetch_oracle_schemas_from_saved()
        return {"status": "success", "schemas": schemas}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/oracle-tables")
def get_oracle_tables(schema: str = Query(..., description="Schema name to fetch tables for")):
    try:
        creds = load_oracle_source_creds()
        tables = fetch_oracle_tables(creds, schema)
        return {"status": "success", "schema": schema.upper(), "tables": tables}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching tables: {e}")

@router.get("/oracle-sequences")
def get_oracle_sequences(schema: str = Query(..., description="Schema name to fetch sequences for")):
    try:
        creds = load_oracle_source_creds()
        sequences = fetch_oracle_sequences(creds, schema)
        return {"status": "success", "schema": schema.upper(), "sequences": sequences}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching sequences: {e}")

@router.get("/oracle-triggers")
def get_oracle_triggers(schema: str = Query(..., description="Schema name to fetch triggers for")):
    try:
        creds = load_oracle_source_creds()
        triggers = fetch_oracle_triggers(creds, schema)
        return {"status": "success", "schema": schema.upper(), "triggers": triggers}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching triggers: {e}")

@router.get("/oracle-indexes")
def get_oracle_indexes(schema: str = Query(..., description="Schema name to fetch indexes for")):
    try:
        creds = load_oracle_source_creds()
        indexes = fetch_oracle_indexes(creds, schema)
        return {"status": "success", "schema": schema.upper(), "indexes": indexes}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching indexes: {e}")

@router.get("/oracle-views")
def get_oracle_views(schema: str = Query(..., description="Schema name to fetch views for")):
    try:
        creds = load_oracle_source_creds()
        views = fetch_oracle_views(creds, schema)
        return {"status": "success", "schema": schema.upper(), "views": views}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching views: {e}")
