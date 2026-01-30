# routes/embedded_sql_conversion/embedded_sql.py
from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel

# --------------------------
# ORACLE SERVICES
# --------------------------
from services.embedded_sql_services.embedded_services import (
    fetch_all_schemas as fetch_all_schemas_oracle,
    fetch_existing_table_columns as fetch_existing_table_columns_oracle,
    fetch_matching_rows as fetch_matching_rows_oracle,
    fetch_all_functions_for_table_oracle,     # <---- NEW
)
from services.embedded_sql_services.watsonx_emb_sql import call_model as call_oracle_model

# --------------------------
# MSSQL SERVICES
# --------------------------
from services.embedded_sql_services.embedded_mssql_services import (
    fetch_all_mssql_schemas,
    fetch_existing_table_columns_mssql,
    fetch_matching_rows_mssql,
    fetch_all_functions_for_table_mssql,
)
from services.embedded_sql_services.watsonx_emb_sql_mssql import call_mssql_model

router = APIRouter(prefix="/embedded_sql_conversion")


class ConvertRequest(BaseModel):
    table: str
    column: str
    value: str
    db_type: str = "oracle"


def _normalize_db_type(db_type: str) -> str:
    db = (db_type or "").strip().lower()
    if db not in {"oracle", "mssql"}:
        raise HTTPException(400, f"Unsupported db_type '{db_type}'. Use 'oracle' or 'mssql'.")
    return db


# -------------------------------------------------------------
# SCHEMAS
# -------------------------------------------------------------
@router.get("/schema")
def get_schemas(db_type: str = Query("oracle")):
    db = _normalize_db_type(db_type)
    return fetch_all_schemas_oracle() if db == "oracle" else fetch_all_mssql_schemas()


# -------------------------------------------------------------
# TABLES
# -------------------------------------------------------------
@router.get("/embedded_sqltable")
def get_allowed_table_columns(db_type: str = Query("oracle")):
    db = _normalize_db_type(db_type)
    return (
        fetch_existing_table_columns_oracle()
        if db == "oracle"
        else fetch_existing_table_columns_mssql()
    )


# -------------------------------------------------------------
# OLD ROUTE — search one function
# -------------------------------------------------------------
@router.get("/embedded_sqltable/rows")
def get_rows(table: str, function_name: str, db_type: str = Query("oracle")):
    db = _normalize_db_type(db_type)
    return (
        fetch_matching_rows_oracle(table, function_name)
        if db == "oracle"
        else fetch_matching_rows_mssql(table, function_name)
    )


# -------------------------------------------------------------
# NEW ROUTE — SEARCH ALL FUNCTIONS AT ONCE (MSSQL)
# -------------------------------------------------------------
@router.get("/embedded_sqltable/rows/all")
def get_rows_all_functions_mssql(
    table: str,
    db_type: str = Query("mssql", description="Database type"),
):
    """
    Fetch all rows for MSSQL where ANY function is matched.
    """
    db = _normalize_db_type(db_type)
    if db != "mssql":
        raise HTTPException(400, "This endpoint only supports db_type=mssql")
    return fetch_all_functions_for_table_mssql(table)


# -------------------------------------------------------------
# NEW ROUTE — SEARCH ALL FUNCTIONS AT ONCE (ORACLE)
# -------------------------------------------------------------
@router.get("/embedded_sqltable/rows/all_oracle")
def get_rows_all_functions_oracle(
    table: str,
    db_type: str = Query("oracle", description="Database type"),
):
    """
    Fetch all rows for Oracle where ANY Oracle function (from ORACLE_FUNCTIONS)
    appears in allowed YAML columns.
    """
    db = _normalize_db_type(db_type)
    if db != "oracle":
        raise HTTPException(400, "This endpoint only supports db_type=oracle")
    return fetch_all_functions_for_table_oracle(table)


# -------------------------------------------------------------
# CONVERT SQL TO DB2
# -------------------------------------------------------------
@router.post("/embedded_sqltable/convert")
def convert_to_db2(req: ConvertRequest):
    try:
        db = _normalize_db_type(req.db_type)
        converted_sql = (
            call_oracle_model(req.value)
            if db == "oracle"
            else call_mssql_model(req.value)
        )

        return {
            "db_type": db,
            "table": req.table,
            "column": req.column,
            "original": req.value,
            "converted": converted_sql,
        }

    except Exception as e:
        return {
            "db_type": req.db_type,
            "table": req.table,
            "column": req.column,
            "original": req.value,
            "converted": "",
            "error": str(e),
        }

#(ORACLE) converting all rows which containing function

#@router.get("/embedded_sqltable/convert_all_oracle")
@router.post("/embedded_sqltable/convert_all_oracle_functions_in_a_table")

def convert_all_oracle(
    table: str = Query(..., description="Oracle table name"),
    db_type: str = Query("oracle")
):
    db = _normalize_db_type(db_type)

    if db != "oracle":
        raise HTTPException(status_code=400, detail="This route is only for Oracle.")

    from services.embedded_sql_services.embedded_services import (
        convert_all_functions_for_table_oracle
    )

    return convert_all_functions_for_table_oracle(table)

#(MSSQL) converting all rows which containing function
@router.post("/embedded_sqltable/convert_all_mssql_functions_in_a_table")
def convert_all_mssql(
    table: str = Query(..., description="MSSQL table name"),
    db_type: str = Query("mssql")
):
    db = _normalize_db_type(db_type)

    if db != "mssql":
        raise HTTPException(status_code=400, detail="This route is only for MSSQL.")

    from services.embedded_sql_services.embedded_mssql_services  import (
        convert_all_functions_for_table_mssql
    )

    return convert_all_functions_for_table_mssql(table)