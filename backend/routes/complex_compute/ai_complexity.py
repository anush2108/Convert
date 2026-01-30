#  routes/complex_compute/ai_complexity.py

from fastapi import APIRouter, HTTPException, Depends
from typing import Dict, Any, Optional
import logging
import os
import json

# Import services with error handling
try:
    from services.complexity_services.ai_complexity_oracle import (
        fetch_oracle_values, 
        call_watsonx_model as call_oracle_model,
        OracleComplexityError
    )
    ORACLE_AVAILABLE = True
except ImportError as e:
    ORACLE_AVAILABLE = False
    print(f"⚠️ Oracle complexity service not available: {e}")

try:
    from services.complexity_services.ai_complexity_mssql import (
        fetch_mssql_values, 
        call_watsonx_model as call_mssql_model
    )
    MSSQL_AVAILABLE = True
except ImportError as e:
    MSSQL_AVAILABLE = False
    print(f"⚠️ MSSQL complexity service not available: {e}")

try:
    from services.complexity_services.watsonx_complexity import (
        initialize_predictor, 
        get_predictor_status, 
        retrain_predictor
    )
    WATSONX_AVAILABLE = True
except ImportError as e:
    WATSONX_AVAILABLE = False
    print(f"⚠️ WatsonX complexity service not available: {e}")

from utils.helper.decryption import decrypt_aes

def decrypt_creds(creds_dict):
    out = {}
    for k, v in creds_dict.items():
        if k in ("user", "username", "password") and isinstance(v, str):
            try: out[k] = decrypt_aes(v)
            except Exception: out[k] = v
        else:
            out[k] = v
    return out

def load_decrypted_stored_credentials(credentials_file) -> Optional[dict]:
    if not os.path.exists(credentials_file): return None
    with open(credentials_file, 'r') as f:
        data = json.load(f)
    source_creds = data.get("source_creds")
    if not source_creds: return None
    return decrypt_creds(source_creds)

router = APIRouter(
    prefix="/migration_complexity", 
    tags=["WatsonX AI Migration Complexity Analysis"]
)

logger = logging.getLogger(__name__)
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent
CREDENTIALS_FILE = str(BASE_DIR / "complex_source_creds.json")


def validate_schema_name(schema: str) -> str:
    """Validate and sanitize schema name"""
    schema = schema.strip().upper()
    if not schema:
        raise HTTPException(status_code=400, detail="Schema name is required")
    if not schema.replace("_", "").replace("$", "").isalnum():
        raise HTTPException(status_code=400, detail="Invalid schema name format")
    if len(schema) > 128:
        raise HTTPException(status_code=400, detail="Schema name too long")
    return schema

def get_stored_credentials_status() -> Dict[str, Any]:
    """Get status of stored database credentials"""
    try:
        if not os.path.exists(CREDENTIALS_FILE):
            return {
                "file_exists": False,
                "active_connection": None,
                "source_type": None,
                "connection_tested": False,
                "message": "No stored credentials found. Test connection first via /complexity/complexity-source-test"
            }
        
        import json
        with open(CREDENTIALS_FILE, 'r') as f:
            data = json.load(f)
        
        if "source_creds" not in data:
            return {
                "file_exists": True,
                "active_connection": None,
                "source_type": None,
                "connection_tested": False,
                "message": "Invalid credentials format"
            }
        
        source_creds = data["source_creds"]
        source_type = source_creds.get("sourceType", "unknown")
        
        return {
            "file_exists": True,
            "active_connection": data.get("connection_id"),
            "source_type": source_type,
            "connection_tested": data.get("status") == "active",
            "tested_at": data.get("tested_at"),
            "host": source_creds.get("host", source_creds.get("server", "unknown")),
            "user": source_creds.get("user", "unknown"),
            "message": f"Active {source_type.upper()} connection available"
        }
        
    except Exception as e:
        return {
            "file_exists": os.path.exists(CREDENTIALS_FILE),
            "active_connection": None,
            "source_type": None,
            "connection_tested": False,
            "error": str(e),
            "message": "Error reading stored credentials"
        }

def list_oracle_schemas_internal():
    """Internal function to list Oracle schemas using stored credentials"""
    if not ORACLE_AVAILABLE:
        raise HTTPException(
            status_code=503,
            detail="Oracle complexity service unavailable. Check Oracle connection and dependencies."
        )
    
    try:
        # Import Oracle connection function from the service
        from services.complexity_services.ai_complexity_oracle import get_oracle_connection
        
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
            
            # Query to get list of schemas/users
            # Using ALL_USERS to get accessible schemas
            schema_query = """
            SELECT username 
            FROM ALL_USERS 
            WHERE username NOT IN (
                'SYS', 'SYSTEM', 'DBSNMP', 'SYSMAN', 'OUTLN', 'MGMT_VIEW',
                'FLOWS_FILES', 'MDSYS', 'ORDSYS', 'EXFSYS', 'WMSYS',
                'APPQOSSYS', 'APEX_030200', 'OWBSYS_AUDIT', 'ORDDATA',
                'CTXSYS', 'ANONYMOUS', 'XDB', 'ORDPLUGINS', 'OWBSYS',
                'SI_INFORMTN_SCHEMA', 'OLAPSYS', 'MDDATA', 'SPATIAL_CSW_ADMIN_USR',
                'FLOWS_30000', 'APEX_PUBLIC_USER', 'DIP', 'SPATIAL_WFS_ADMIN_USR'
            )
            ORDER BY username
            """
            
            cursor.execute(schema_query)
            results = cursor.fetchall()
            
            schemas = [row[0] for row in results if row[0]]
            
            logger.info(f"Found {len(schemas)} Oracle schemas")
            
            return {
                "status": "success",
                "source_type": "oracle",
                "schemas": schemas,
                "total_count": len(schemas),
                "connection_info": {
                    "host": get_stored_credentials_status().get("host"),
                    "user": get_stored_credentials_status().get("user")
                }
            }
            
    except Exception as e:
        logger.error(f"Error fetching Oracle schemas: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch Oracle schemas: {str(e)}"
        )

def list_mssql_schemas_internal():
    """Internal function to list MSSQL schemas using stored credentials"""
    if not MSSQL_AVAILABLE:
        raise HTTPException(
            status_code=503,
            detail="MSSQL complexity service unavailable. Check MSSQL connection and dependencies."
        )
    
    try:
        # Import MSSQL connection function from the service
        from services.complexity_services.ai_complexity_mssql import get_mssql_connection
        
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            
            # Query to get list of schemas
            # Exclude system schemas
            schema_query = """
            SELECT name 
            FROM sys.schemas 
            WHERE name NOT IN (
                'sys', 'INFORMATION_SCHEMA', 'db_owner', 'db_accessadmin',
                'db_securityadmin', 'db_ddladmin', 'db_backupoperator',
                'db_datareader', 'db_datawriter', 'db_denydatareader',
                'db_denydatawriter', 'guest'
            )
            AND principal_id IS NOT NULL
            ORDER BY name
            """
            
            cursor.execute(schema_query)
            results = cursor.fetchall()
            
            schemas = [row[0] for row in results if row[0]]
            
            # Add common schemas that might not appear in sys.schemas
            common_schemas = ['master', 'MAXIMO', 'dbo']
            for schema in common_schemas:
                if schema not in schemas:
                    schemas.append(schema)
            
            # Sort the final list
            schemas = sorted(list(set(schemas)))
            
            logger.info(f"Found {len(schemas)} MSSQL schemas")
            
            return {
                "status": "success",
                "source_type": "mssql",
                "schemas": schemas,
                "total_count": len(schemas),
                "connection_info": {
                    "host": get_stored_credentials_status().get("host"),
                    "user": get_stored_credentials_status().get("user")
                }
            }
            
    except Exception as e:
        logger.error(f"Error fetching MSSQL schemas: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch MSSQL schemas: {str(e)}"
        )

@router.get("/health")
def get_complexity_service_health():
    """Check health of WatsonX AI complexity analysis services"""
    watsonx_status = {"available": False, "trained": False, "training_examples": 0}

    if WATSONX_AVAILABLE:
        try:
            status = get_predictor_status()
            watsonx_status = {
                "available": True,
                "trained": status.get("is_trained", False),
                "training_examples": status.get("training_examples_count", 0),
                "model_configured": status.get("watsonx_configured", False),
                "csv_file": status.get("csv_file_path", "complexity_labeled_data_no_commlog.csv"),
                "cache_exists": status.get("cache_file_exists", False)
            }
        except Exception as e:
            watsonx_status["error"] = str(e)

    # Get stored credentials status
    credentials_status = get_stored_credentials_status()

    return {
        "status": "operational",
        "service": "WatsonX AI Migration Complexity Analysis",
        "version": "2.2.0",  
        "model": "meta-llama/llama-3-3-70b-instruct",
        "services": {
            "oracle_complexity": "available" if ORACLE_AVAILABLE else "unavailable",
            "mssql_complexity": "available" if MSSQL_AVAILABLE else "unavailable",
            "watsonx_predictor": watsonx_status
        },
        "stored_credentials": credentials_status,
        "endpoints": [
            "/migration_complexity/health",
            "/migration_complexity/credentials-status",
            "/migration_complexity/watsonx-status",
            "/migration_complexity/train-watsonx",
            "/migration_complexity/list-schemas",  # NEW: Added schema list endpoint
            "/migration_complexity/fetch-oracle-metrics/{schema}",
            "/migration_complexity/fetch-mssql-metrics/{schema}",
            "/migration_complexity/predict-oracle-complexity/{schema}",
            "/migration_complexity/predict-mssql-complexity/{schema}"
        ]
    }

@router.get("/credentials-status")
def get_credentials_status():
    """Get detailed status of stored database credentials"""
    credentials_status = get_stored_credentials_status()
    
    return {
        "status": "success",
        "credentials": credentials_status,
        "recommendations": {
            "oracle_available": credentials_status.get("source_type") == "oracle",
            "mssql_available": credentials_status.get("source_type") == "mssql",
            "action_needed": "Test database connection via /complexity/complexity-source-test" if not credentials_status.get("connection_tested") else None
        }
    }

@router.get("/watsonx-status")
def get_watsonx_status():
    """Get detailed WatsonX predictor status"""
    if not WATSONX_AVAILABLE:
        raise HTTPException(
            status_code=503,
            detail="WatsonX service not available"
        )

    try:
        status = get_predictor_status()
        return {
            "status": "success",
            "predictor": status,
            "csv_training_file": "complexity_labeled_data_no_commlog.csv",
            "ready_for_predictions": status.get("is_trained", False)
        }
    except Exception as e:
        logger.error(f"Error getting WatsonX status: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to get WatsonX status: {e}"
        )

@router.post("/train-watsonx")
def train_watsonx_predictor():
    """Initialize/retrain WatsonX complexity predictor with CSV data"""
    if not WATSONX_AVAILABLE:
        raise HTTPException(
            status_code=503,
            detail="WatsonX service not available"
        )

    try:
        logger.info("Starting WatsonX predictor training...")

        # Initialize or retrain predictor
        success = initialize_predictor()

        if success:
            status = get_predictor_status()
            return {
                "status": "success",
                "message": "WatsonX predictor trained successfully",
                "training_examples": status.get("training_examples_count", 0),
                "csv_file": "complexity_labeled_data_no_commlog.csv",
                "model_id": status.get("watsonx_model_id", "meta-llama/llama-3-3-70b-instruct")
            }
        else:
            raise HTTPException(
                status_code=500,
                detail="Training failed. Check if CSV file exists in services/complexity_services/ and is properly formatted."
            )

    except Exception as e:
        logger.error(f"WatsonX training error: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"WatsonX training failed: {e}"
        )

@router.get("/list-schemas")
def list_schemas():
    """
    List available schemas from the database using stored credentials.
    Automatically detects database type (Oracle or MSSQL) from stored credentials.
    """
    # Check stored credentials status
    credentials_status = get_stored_credentials_status()
    
    if not credentials_status.get("connection_tested"):
        raise HTTPException(
            status_code=400,
            detail="No active database connection found. Please test connection first via /complexity/complexity-source-test"
        )
    
    source_type = credentials_status.get("source_type")
    if not source_type:
        raise HTTPException(
            status_code=400,
            detail="Database type not found in stored credentials. Please test connection again."
        )
    
    try:
        if source_type == "oracle":
            return list_oracle_schemas_internal()
        elif source_type == "mssql":
            return list_mssql_schemas_internal()
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported database type: {source_type}"
            )
    except Exception as e:
        logger.error(f"Error listing schemas for {source_type}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to list schemas: {str(e)}"
        )

@router.get("/fetch-oracle-metrics/{schema}")
def fetch_oracle_metrics(schema: str = Depends(validate_schema_name)):
    """Fetch Oracle database metrics for complexity analysis using stored credentials."""
    if not ORACLE_AVAILABLE:
        raise HTTPException(
            status_code=503, 
            detail="Oracle complexity service unavailable. Check Oracle connection and dependencies."
        )

    # Check if Oracle credentials are available
    credentials_status = get_stored_credentials_status()
    if not credentials_status.get("connection_tested") or credentials_status.get("source_type") != "oracle":
        raise HTTPException(
            status_code=400,
            detail="Oracle connection not available. Please test Oracle connection first via /complexity/complexity-source-test"
        )

    try:
        result = fetch_oracle_values(schema)
        logger.info(f"Oracle metrics retrieved for schema {schema}")
        return {
            "status": "success",
            "schema": schema,
            "source_type": "oracle",
            "metrics": result,
            "ready_for_prediction": True,
            "connection_info": {
                "host": credentials_status.get("host"),
                "user": credentials_status.get("user"),
                "tested_at": credentials_status.get("tested_at")
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Oracle metrics error for schema {schema}: {str(e)}")
        raise HTTPException(
            status_code=500, 
            detail=f"Failed to fetch Oracle metrics: {str(e)}"
        )

@router.get("/fetch-mssql-metrics/{schema}")
def fetch_mssql_metrics(schema: str = Depends(validate_schema_name)):
    """Fetch MSSQL database metrics for complexity analysis using stored credentials."""
    if not MSSQL_AVAILABLE:
        raise HTTPException(
            status_code=503, 
            detail="MSSQL complexity service unavailable. Check MSSQL connection and dependencies."
        )

    # Check if MSSQL credentials are available
    credentials_status = get_stored_credentials_status()
    if not credentials_status.get("connection_tested") or credentials_status.get("source_type") != "mssql":
        raise HTTPException(
            status_code=400,
            detail="MSSQL connection not available. Please test MSSQL connection first via /complexity/complexity-source-test"
        )

    try:
        result = fetch_mssql_values(schema)
        logger.info(f"MSSQL metrics retrieved for schema {schema}")
        return {
            "status": "success",
            "schema": schema,
            "source_type": "mssql",
            "metrics": result,
            "ready_for_prediction": True,
            "connection_info": {
                "host": credentials_status.get("host"),
                "user": credentials_status.get("user"),
                "tested_at": credentials_status.get("tested_at")
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"MSSQL metrics error for schema {schema}: {str(e)}")
        raise HTTPException(
            status_code=500, 
            detail=f"Failed to fetch MSSQL metrics: {str(e)}"
        )

@router.get("/predict-oracle-complexity/{schema}")
def predict_oracle_complexity(schema: str = Depends(validate_schema_name)):
    """Predict Oracle migration complexity using WatsonX LLM with stored credentials."""
    if not ORACLE_AVAILABLE:
        raise HTTPException(
            status_code=503, 
            detail="Oracle complexity prediction unavailable"
        )

    # Check credentials before proceeding
    credentials_status = get_stored_credentials_status()
    if not credentials_status.get("connection_tested") or credentials_status.get("source_type") != "oracle":
        raise HTTPException(
            status_code=400,
            detail="Oracle connection required. Please test Oracle connection first via /complexity/complexity-source-test"
        )

    try:
        logger.info(f"Starting WatsonX Oracle complexity prediction for schema: {schema}")

        # Fetch database metrics using stored credentials
        input_data = fetch_oracle_values(schema)
        logger.debug(f"Oracle input metrics: {input_data}")

        # Get WatsonX prediction
        prediction_response = call_oracle_model(input_data)
        logger.debug(f"Oracle WatsonX response: {prediction_response}")

        # Extract prediction details
        label = ""
        probability = None
        confidence = None

        # Handle WatsonX response formats
        predictions = prediction_response.get("predictions", [])
        if predictions and isinstance(predictions, list) and predictions:
            pred_data = predictions[0]
            if "values" in pred_data and pred_data["values"]:
                values = pred_data["values"][0]
                if values:
                    label = str(values[0]).strip() if len(values) > 0 else ""
                    probability = values[1] if len(values) > 1 else None
                    confidence = values[2] if len(values) > 2 else None
        elif "prediction" in prediction_response:
            label = str(prediction_response["prediction"]).strip()
            probability = prediction_response.get("probability")
            confidence = prediction_response.get("confidence")

        # Validate prediction
        if not label:
            logger.error(f"Empty prediction from WatsonX model for Oracle schema {schema}")
            raise HTTPException(
                status_code=500,
                detail="WatsonX model returned empty prediction. Check model configuration and training data."
            )

        # Build response
        result = {
            "status": "success",
            "schema": schema,
            "source_type": "oracle",
            "prediction": {
                "complexity_level": label,
                "probability": probability,
                "confidence_score": confidence
            },
            "input_metrics": input_data,
            "connection_info": {
                "host": credentials_status.get("host"),
                "user": credentials_status.get("user"),
                "connection_id": credentials_status.get("active_connection"),
                "tested_at": credentials_status.get("tested_at")
            },
            "model_info": {
                "service": "WatsonX LLM",
                "model_id": "meta-llama/llama-3-3-70b-instruct",
                "training_examples_used": prediction_response.get("model_info", {}).get("training_data_size", 0),
                "prediction_method": "few_shot_learning",
                "timestamp": "2025-10-07T14:58:00Z"  # Updated timestamp
            }
        }

        logger.info(f"Oracle complexity prediction completed: {label} for schema {schema}")
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Oracle prediction error for schema {schema}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Oracle complexity prediction failed: {str(e)}"
        )

@router.get("/predict-mssql-complexity/{schema}")
def predict_mssql_complexity(schema: str = Depends(validate_schema_name)):
    """Predict MSSQL migration complexity using WatsonX LLM with stored credentials."""
    if not MSSQL_AVAILABLE:
        raise HTTPException(
            status_code=503, 
            detail="MSSQL complexity prediction unavailable"
        )

    # Check credentials before proceeding
    credentials_status = get_stored_credentials_status()
    if not credentials_status.get("connection_tested") or credentials_status.get("source_type") != "mssql":
        raise HTTPException(
            status_code=400,
            detail="MSSQL connection required. Please test MSSQL connection first via /complexity/complexity-source-test"
        )

    try:
        logger.info(f"Starting WatsonX MSSQL complexity prediction for schema: {schema}")

        # Fetch database metrics using stored credentials
        input_data = fetch_mssql_values(schema)
        logger.debug(f"MSSQL input metrics: {input_data}")

        # Get WatsonX prediction
        prediction_response = call_mssql_model(input_data)
        logger.debug(f"MSSQL WatsonX response: {prediction_response}")

        # Extract prediction details
        label = ""
        probability = None
        confidence = None

        # Handle WatsonX response formats
        predictions = prediction_response.get("predictions", [])
        if predictions and isinstance(predictions, list) and predictions:
            pred_data = predictions[0]
            if "values" in pred_data and pred_data["values"]:
                values = pred_data["values"][0]
                if values:
                    label = str(values[0]).strip() if len(values) > 0 else ""
                    probability = values[1] if len(values) > 1 else None
                    confidence = values[2] if len(values) > 2 else None
        elif "prediction" in prediction_response:
            label = str(prediction_response["prediction"]).strip()
            probability = prediction_response.get("probability")
            confidence = prediction_response.get("confidence")

        # Validate prediction
        if not label:
            logger.error(f"Empty prediction from WatsonX model for MSSQL schema {schema}")
            raise HTTPException(
                status_code=500,
                detail="WatsonX model returned empty prediction. Check model configuration and training data."
            )

        # Build response
        result = {
            "status": "success",
            "schema": schema,
            "source_type": "mssql",
            "prediction": {
                "complexity_level": label,
                "probability": probability,
                "confidence_score": confidence
            },
            "input_metrics": input_data,
            "connection_info": {
                "host": credentials_status.get("host"),
                "user": credentials_status.get("user"),
                "connection_id": credentials_status.get("active_connection"),
                "tested_at": credentials_status.get("tested_at")
            },
            "model_info": {
                "service": "WatsonX LLM",
                "model_id": "meta-llama/llama-3-3-70b-instruct",
                "training_examples_used": prediction_response.get("model_info", {}).get("training_data_size", 0),
                "prediction_method": "few_shot_learning",
                "timestamp": "2025-10-07T14:58:00Z"  # Updated timestamp
            }
        }

        logger.info(f"MSSQL complexity prediction completed: {label} for schema {schema}")
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"MSSQL prediction error for schema {schema}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"MSSQL complexity prediction failed: {str(e)}"
        )

# Legacy endpoints for backward compatibility (marked as deprecated)
@router.get("/fetch-oracle-db-values/{schema}", deprecated=True)
def fetch_oracle_db_values_legacy(schema: str = Depends(validate_schema_name)):
    """[DEPRECATED] Use /fetch-oracle-metrics/{schema} instead."""
    logger.warning(f"Deprecated endpoint called: fetch-oracle-db-values for schema {schema}")
    return fetch_oracle_metrics(schema)

@router.get("/fetch-mssql-db-values/{schema}", deprecated=True)
def fetch_mssql_db_values_legacy(schema: str = Depends(validate_schema_name)):
    """[DEPRECATED] Use /fetch-mssql-metrics/{schema} instead."""
    logger.warning(f"Deprecated endpoint called: fetch-mssql-db-values for schema {schema}")
    return fetch_mssql_metrics(schema)

@router.get("/predict-oracle-from-db", deprecated=True)
def predict_oracle_from_db_legacy(schema: str):
    """[DEPRECATED] Use /predict-oracle-complexity/{schema} instead."""
    logger.warning(f"Deprecated endpoint called: predict-oracle-from-db for schema {schema}")
    schema = validate_schema_name(schema)
    return predict_oracle_complexity(schema)

@router.get("/predict-mssql-from-db", deprecated=True)
def predict_mssql_from_db_legacy(schema: str):
    """[DEPRECATED] Use /predict-mssql-complexity/{schema} instead."""
    logger.warning(f"Deprecated endpoint called: predict-mssql-from-db for schema {schema}")
    schema = validate_schema_name(schema)
    return predict_mssql_complexity(schema)
