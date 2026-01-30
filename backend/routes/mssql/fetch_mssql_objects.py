# routes/mssql/fetch_mssql_objects.py
from fastapi import APIRouter, HTTPException, Query
from typing import List
from services.sql_services.mssql_fetch import (
    fetch_mssql_schemas_from_saved,
    fetch_mssql_tables_from_saved,      # ✅ FIXED: Added _from_saved
    fetch_mssql_sequences_from_saved,   # ✅ FIXED: Added _from_saved
    fetch_mssql_triggers_from_saved,    # ✅ FIXED: Added _from_saved
    fetch_mssql_indexes_from_saved,     # ✅ FIXED: Added _from_saved
    fetch_mssql_views_from_saved,       # ✅ FIXED: Added _from_saved
)

router = APIRouter()

@router.get("/mssql-schemas")
def get_mssql_schemas():
    try:
        schemas = fetch_mssql_schemas_from_saved()
        return {"status": "success", "schemas": schemas}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {e}")

@router.get("/mssql-tables")
def get_mssql_tables(schema: str = Query(..., description="Schema name to fetch tables for")):
    try:
        tables = fetch_mssql_tables_from_saved(schema)  # ✅ FIXED: Added _from_saved
        return {"status": "success", "schema": schema, "tables": tables}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching tables: {e}")

@router.get("/mssql-sequences")
def get_mssql_sequences(schema: str = Query(..., description="Schema name to fetch sequences for")):
    try:
        sequences = fetch_mssql_sequences_from_saved(schema)  # ✅ FIXED: Added _from_saved
        return {"status": "success", "schema": schema, "sequences": sequences}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching sequences: {e}")

@router.get("/mssql-triggers")
def get_mssql_triggers(schema: str = Query(..., description="Schema name to fetch triggers for")):
    try:
        triggers = fetch_mssql_triggers_from_saved(schema)  # ✅ FIXED: Added _from_saved
        return {"status": "success", "schema": schema, "triggers": triggers}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching triggers: {e}")

@router.get("/mssql-indexes")
def get_mssql_indexes(schema: str = Query(..., description="Schema name to fetch indexes for")):
    try:
        indexes = fetch_mssql_indexes_from_saved(schema)  # ✅ FIXED: Added _from_saved
        return {"status": "success", "schema": schema, "indexes": indexes}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching indexes: {e}")

@router.get("/mssql-views")
def get_mssql_views(schema: str = Query(..., description="Schema name to fetch views for")):
    try:
        views = fetch_mssql_views_from_saved(schema)  # ✅ FIXED: Added _from_saved
        return {"status": "success", "schema": schema, "views": views}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching views: {e}")
