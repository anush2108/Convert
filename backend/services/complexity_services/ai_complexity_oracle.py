# services/complexity_services/ai_complexity_oracle.py

import logging
import oracledb
import json
import os
from typing import Dict, Any, Optional
from contextlib import contextmanager
from fastapi import HTTPException
from utils.helper.decryption import decrypt_aes
from connections.oracle_connection import get_oracle_connection as get_centralized_oracle_connection

logger = logging.getLogger(__name__)
CREDENTIALS_FILE = "routes/complex_compute/complex_source_creds.json"

class OracleComplexityError(Exception):
    pass

def decrypt_creds(creds_dict):
    out = {}
    for k, v in creds_dict.items():
        if k in ("user", "username", "password") and isinstance(v, str):
            try: out[k] = decrypt_aes(v)
            except Exception: out[k] = v
        else:
            out[k] = v
    return out

def load_stored_credentials() -> Dict[str, Any]:
    try:
        if os.path.exists(CREDENTIALS_FILE):
            with open(CREDENTIALS_FILE, 'r') as f:
                data = json.load(f)
                logger.info(f"Loaded credentials from {CREDENTIALS_FILE}")
                return data
        else:
            logger.warning(f"Credentials file not found at {CREDENTIALS_FILE}")
            return {}
    except Exception as e:
        logger.error(f"Error loading credentials from {CREDENTIALS_FILE}: {e}")
        return {}

def get_oracle_credentials() -> Dict[str, str]:
    try:
        credentials = load_stored_credentials()
        if not credentials:
            raise OracleComplexityError("No stored credentials found. Please test Oracle connection first via /complexity/complexity-source-test")
        if "source_creds" not in credentials:
            raise OracleComplexityError("Invalid credentials format. Missing source_creds.")
        source_creds = credentials["source_creds"]
        if source_creds.get("sourceType") != "oracle":
            source_type = source_creds.get("sourceType", "unknown")
            raise OracleComplexityError(f"Stored credentials are for {source_type}, not Oracle. Please test Oracle connection first.")
        required_params = ["user", "password", "host", "port"]
        missing_params = [param for param in required_params if not source_creds.get(param)]
        if missing_params:
            raise OracleComplexityError(f"Missing required Oracle parameters: {missing_params}")
        creds = decrypt_creds(source_creds)
        logger.info(f"Retrieved Oracle credentials for user: {creds.get('user')} at {creds.get('host')}:{creds.get('port')}")
        return creds
    except OracleComplexityError:
        raise
    except Exception as e:
        error_msg = f"Error retrieving Oracle credentials: {e}"
        logger.error(error_msg)
        raise OracleComplexityError(error_msg)
# ... rest of your code remains unchanged!

def validate_schema_name(schema: str) -> str:
    """Validate and sanitize schema name for Oracle"""
    schema = schema.strip().upper()
    if not schema:
        raise HTTPException(status_code=400, detail="Schema name is required")
    if not all(c.isalnum() or c in ['_', '$'] for c in schema):
        raise HTTPException(status_code=400, detail="Invalid schema name format")
    if len(schema) > 128:
        raise HTTPException(status_code=400, detail="Schema name too long")
    return schema

def fetch_blobclob_count_from_oracle(conn: oracledb.Connection, schema: str) -> int:
    """
    Fetch total count of tables containing BLOB/CLOB in a schema.

    Args:
        conn: Oracle database connection
        schema: Schema name to analyze

    Returns:
        int: Count of tables with BLOB/CLOB columns
    """
    cursor = None
    try:
        safe_schema = validate_schema_name(schema)
        cursor = conn.cursor()

        # Count tables with LOB columns
        count_query = """
        SELECT COUNT(DISTINCT table_name) as lob_count
        FROM all_tab_columns
        WHERE owner = :schema
        AND data_type IN ('BLOB', 'CLOB', 'NCLOB', 'LONG', 'LONG RAW')
        """

        cursor.execute(count_query, {"schema": safe_schema})
        result = cursor.fetchone()

        if result and result[0] is not None:
            count = int(result[0])
            logger.debug(f"Found {count} LOB tables in schema '{safe_schema}'")
            return count

        return 0

    except oracledb.DatabaseError as e:
        error_obj, = e.args
        error_msg = f"Oracle error getting BLOB/CLOB count for schema '{schema}': {error_obj.message}"
        logger.error(error_msg)
        raise OracleComplexityError(error_msg)
    except Exception as e:
        error_msg = f"Unexpected error getting BLOB/CLOB count for schema '{schema}': {e}"
        logger.error(error_msg)
        raise OracleComplexityError(error_msg)

def fetch_oracle_values(schema: str) -> Dict[str, Any]:
    """
    Fetch comprehensive Oracle database metrics for complexity analysis using stored credentials.

    This function extracts key metrics that determine migration complexity:
    - Data volume in GB
    - Number of tables  
    - WorkOrder record count
    - Index count
    - BLOB/CLOB record count

    Args:
        schema: Oracle schema name to analyze

    Returns:
        Dictionary containing database metrics matching CSV format:
        {
            "data_volume_gb": float,
            "num_tables": int,
            "workorder_records": int,
            "num_indexes": int,
            "blobclob_records": int,
            "schema": str,
            "source_type": "oracle"
        }

    Raises:
        HTTPException: If database query fails or connection issues
        OracleComplexityError: If stored credentials are not available
    """
    schema = validate_schema_name(schema)

    try:
        # Use stored credentials for connection
        with get_centralized_oracle_connection() as conn:
            cursor = conn.cursor()

            # Query 1: Get data volume from user_segments (in GB)
            try:
                cursor.execute("SELECT NVL(ROUND(SUM(bytes) / 1024 / 1024 / 1024, 2), 0) FROM user_segments")
                data_volume_result = cursor.fetchone()
                data_volume_gb = float(data_volume_result[0]) if data_volume_result and data_volume_result[0] is not None else 0.0
                logger.debug(f"Data volume: {data_volume_gb} GB")
            except Exception as e:
                logger.warning(f"Could not get data volume from user_segments: {e}")
                data_volume_gb = 0.0

            # Query 2: Get table count from MAXOBJECT or fallback to all_tables
            try:
                cursor.execute(f"SELECT COUNT(*) FROM {schema}.MAXOBJECT")
                num_tables_result = cursor.fetchone()
                num_tables = int(num_tables_result[0]) if num_tables_result and num_tables_result[0] is not None else 0
                logger.debug(f"Tables from MAXOBJECT: {num_tables}")
            except Exception as e:
                logger.warning(f"Could not get table count from {schema}.MAXOBJECT: {e}")
                # Fallback: try all_tables
                try:
                    cursor.execute("SELECT COUNT(*) FROM all_tables WHERE owner = :schema", {"schema": schema})
                    num_tables_result = cursor.fetchone()
                    num_tables = int(num_tables_result[0]) if num_tables_result and num_tables_result[0] is not None else 0
                    logger.debug(f"Tables from all_tables: {num_tables}")
                except Exception as e2:
                    logger.warning(f"Fallback table count also failed: {e2}")
                    num_tables = 0

            # Query 3: Get WorkOrder record count
            try:
                cursor.execute(f"SELECT COUNT(*) FROM {schema}.WORKORDER")
                workorder_result = cursor.fetchone()
                workorder_records = int(workorder_result[0]) if workorder_result and workorder_result[0] is not None else 0
                logger.debug(f"WorkOrder records: {workorder_records:,}")
            except Exception as e:
                logger.warning(f"Could not get workorder count from {schema}.WORKORDER: {e}")
                workorder_records = 0

            # Query 4: Get indexes count from MAXSYSINDEXES or fallback to all_indexes
            try:
                cursor.execute(f"SELECT COUNT(*) FROM {schema}.MAXSYSINDEXES")
                indexes_result = cursor.fetchone()
                num_indexes = int(indexes_result[0]) if indexes_result and indexes_result[0] is not None else 0
                logger.debug(f"Indexes from MAXSYSINDEXES: {num_indexes}")
            except Exception as e:
                logger.warning(f"Could not get indexes count from {schema}.MAXSYSINDEXES: {e}")
                # Fallback: try all_indexes
                try:
                    cursor.execute("SELECT COUNT(*) FROM all_indexes WHERE owner = :schema", {"schema": schema})
                    indexes_result = cursor.fetchone()
                    num_indexes = int(indexes_result[0]) if indexes_result and indexes_result[0] is not None else 0
                    logger.debug(f"Indexes from all_indexes: {num_indexes}")
                except Exception as e2:
                    logger.warning(f"Fallback index count also failed: {e2}")
                    num_indexes = 0

            # Query 5: Get BLOB/CLOB count
            try:
                blobclob_records = fetch_blobclob_count_from_oracle(conn, schema)
                logger.debug(f"BLOB/CLOB records: {blobclob_records}")
            except Exception as e:
                logger.warning(f"Failed to get LOB count for schema '{schema}': {e}")
                blobclob_records = 0

            # Build comprehensive result matching CSV format
            result = {
                "data_volume_gb": data_volume_gb,
                "num_tables": num_tables,
                "workorder_records": workorder_records,
                "num_indexes": num_indexes,
                "blobclob_records": blobclob_records,
                "schema": schema,
                "source_type": "oracle"
            }

            logger.info(f"Oracle metrics extracted for schema '{schema}': {result}")
            return result

    except OracleComplexityError as e:
        # Re-raise OracleComplexityError as HTTPException for API
        logger.error(f"Oracle credentials error: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except oracledb.DatabaseError as e:
        error_obj, = e.args
        error_msg = f"Oracle database error for schema '{schema}': {error_obj.message}"
        logger.error(error_msg)
        raise HTTPException(status_code=500, detail=error_msg)
    except Exception as e:
        error_msg = f"Unexpected error fetching Oracle metrics for schema '{schema}': {e}"
        logger.error(error_msg)
        raise HTTPException(status_code=500, detail=error_msg)

def call_watsonx_model(input_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Call WatsonX complexity prediction service with Oracle metrics.

    This function integrates with the WatsonX service to get complexity predictions
    based on the database metrics extracted by fetch_oracle_values.

    Args:
        input_data: Dictionary containing Oracle database metrics

    Returns:
        Dictionary containing prediction results in expected format:
        {
            "predictions": [{"values": [[complexity_level, confidence, examples_count]]}],
            "model_info": {...}
        }

    Raises:
        HTTPException: If WatsonX prediction fails
    """
    try:
        # Import WatsonX service
        from .watsonx_complexity import predict_database_complexity

        logger.debug(f"Calling WatsonX with Oracle data: {input_data}")

        # Get prediction from WatsonX service
        prediction = predict_database_complexity(input_data)

        # Format response to match existing API structure
        response = {
            "predictions": [{
                "values": [[
                    prediction["complexity_level"],
                    prediction.get("confidence_score", 0.8),
                    prediction.get("similar_examples_count", 0)
                ]]
            }],
            "model_info": {
                "service": "WatsonX LLM",
                "type": "watsonx_llm_oracle",
                "model_id": prediction.get("model_id", "meta-llama/llama-3-3-70b-instruct"),
                "training_data_size": prediction.get("total_training_examples", 0),
                "prediction_method": "few_shot_learning"
            },
            "raw_prediction": prediction
        }

        logger.info(f"WatsonX Oracle prediction: {prediction['complexity_level']} (confidence: {prediction.get('confidence_score', 0.8):.2f})")
        return response

    except ImportError as e:
        error_msg = f"WatsonX service not available: {e}"
        logger.error(error_msg)
        raise HTTPException(status_code=503, detail=error_msg)
    except Exception as e:
        error_msg = f"WatsonX Oracle prediction failed: {e}"
        logger.error(error_msg)
        raise HTTPException(status_code=500, detail=error_msg)

# Backward compatibility alias
call_ibm_model = call_watsonx_model
