# routes/stored_procedures/stored_procedures.py
from fastapi import APIRouter, HTTPException, Depends
from services.stored_procedures_services.oracle_stored_procedures import (
    fetch_maximo_oracle_procedures,
    convert_procedure_to_db2,
)
from services.stored_procedures_services.sql_stored_procedures import (
    fetch_maximo_mssql_procedures,
    convert_mssql_procedure_to_db2,
)
from services.stored_procedures_services.oracle_automation_stored_procedures import (
    fetch_maximo_procedures_automation,
    convert_procedure_to_db2_script,
)
from services.stored_procedures_services.sql_automation_stored_procedures import (
    fetch_maximo_procedures_automation_mssql,
    convert_procedure_to_db2_script_mssql,  # Fixed import for MSSQL automation conversion
)
from utils.credentials_store import load_credentials

router = APIRouter(prefix="/stored-procedures", tags=["Stored Procedures"])



def validate_schema_name(schema: str) -> str:
    schema = schema.strip().upper()
    if not schema:
        raise HTTPException(status_code=400, detail="Schema name is required")
    if not schema.replace("_", "").replace("$", "").isalnum():
        raise HTTPException(status_code=400, detail="Invalid schema name format")
    if len(schema) > 128:
        raise HTTPException(status_code=400, detail="Schema name too long")
    return schema

# Oracle Procedures
@router.get("/oracle/{schema}")
def get_all_oracle_procedures(schema: str = Depends(validate_schema_name)):
    try:
        procedures = fetch_maximo_oracle_procedures(schema)
        if not procedures:
            raise HTTPException(status_code=404, detail="No procedures found in the schema")
        return procedures
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/oracle/{schema}/convert")
def convert_oracle_procedures(schema: str = Depends(validate_schema_name)):
    try:
        procedures = fetch_maximo_oracle_procedures(schema)
        converted_list = [convert_procedure_to_db2(proc["name"], proc["code"]) for proc in procedures]
        return {"converted_procedures": converted_list}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# MSSQL Procedures
from fastapi import HTTPException

@router.get("/mssql/{schema}")
def get_all_mssql_procedures(schema: str = Depends(validate_schema_name)):
    try:
        procedures = fetch_maximo_mssql_procedures(schema)
        print(procedures)
        if not procedures:
            raise HTTPException(status_code=404, detail="No procedures found in the schema")
        return procedures
    except HTTPException:
        raise  # Let FastAPI handle HTTPExceptions directly
    except Exception as e:
        import traceback
        error_message = str(e) or "Unknown error"
        traceback_str = traceback.format_exc()
        print(f"Exception in get_all_mssql_procedures: {error_message}\n{traceback_str}")
        raise HTTPException(status_code=500, detail=error_message)


@router.get("/mssql/{schema}/convert")
def convert_mssql_procedures(schema: str = Depends(validate_schema_name)):
    try:
        procedures = fetch_maximo_mssql_procedures(schema)
        converted_list = [convert_mssql_procedure_to_db2(proc["name"], proc["code"]) for proc in procedures]
        return {"converted_procedures": converted_list}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Oracle Automation Script Conversion
@router.get("/oracle/{schema}/to-scripts")
def convert_oracle_procedures_to_scripts(schema: str = Depends(validate_schema_name)):
    try:
        procedures = fetch_maximo_procedures_automation(schema)
        converted_list = [convert_procedure_to_db2_script(proc["name"], proc["code"]) for proc in procedures]
        return {"converted_procedures": converted_list}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# MSSQL Automation Script Conversion
@router.get("/mssql/{schema}/to-scripts")
def convert_mssql_procedures_to_scripts(schema: str = Depends(validate_schema_name)):
    try:
        procedures = fetch_maximo_procedures_automation_mssql(schema)
        # Use corrected function name for MSSQL automation script conversion
        converted_list = [convert_procedure_to_db2_script_mssql(proc["name"], proc["code"]) for proc in procedures]
        return {"converted_procedures": converted_list}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
