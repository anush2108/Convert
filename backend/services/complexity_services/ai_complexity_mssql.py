#services/complexity_services/ai_complexity_mssql.py

import logging
import json
import os
from typing import Dict, List, Any, Optional
from fastapi import HTTPException
from utils.helper.decryption import decrypt_aes
# ✅ CENTRALIZED: Import connection factory
from connections.sql_connection import build_mssql_connection_string, get_mssql_connection as get_mssql_connection_from_couchdb
from contextlib import contextmanager
import pyodbc

logger = logging.getLogger(__name__)
CREDENTIALS_FILE = "routes/complex_compute/complex_source_creds.json"

class MSSQLComplexityError(Exception):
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

def get_mssql_credentials() -> Dict[str, str]:
    try:
        credentials = load_stored_credentials()
        if not credentials:
            raise MSSQLComplexityError("No stored credentials found. Please test MSSQL connection first via /complexity/complexity-source-test")
        if "source_creds" not in credentials:
            raise MSSQLComplexityError("Invalid credentials format. Missing source_creds.")
        source_creds = credentials["source_creds"]
        if source_creds.get("sourceType") != "mssql":
            source_type = source_creds.get("sourceType", "unknown")
            raise MSSQLComplexityError(f"Stored credentials are for {source_type}, not MSSQL. Please test MSSQL connection first.")
        required_params = ["server", "database", "user", "password"]
        missing_params = [param for param in required_params if not source_creds.get(param)]
        if missing_params:
            raise MSSQLComplexityError(f"Missing required MSSQL parameters: {missing_params}")
        creds = decrypt_creds(source_creds)
        logger.info(f"Retrieved MSSQL credentials for user: {creds.get('user')} at {creds.get('server')}:{creds.get('port')}")
        return creds
    except MSSQLComplexityError:
        raise
    except Exception as e:
        error_msg = f"Error retrieving MSSQL credentials: {e}"
        logger.error(error_msg)
        raise MSSQLComplexityError(error_msg)
# ... rest of your code remains unchanged!



@contextmanager
def get_mssql_connection():
    """
    ✅ CENTRALIZED: Create MSSQL connection using JSON credentials with centralized factory logic.
    
    This function loads credentials from the complexity JSON file and uses the centralized
    connection string builder to inherit all SSL/TLS and Driver 18 security logic.
    
    Yields:
        pyodbc.Connection: Active MSSQL database connection
        
    Raises:
        MSSQLComplexityError: If connection fails
    """
    connection = None
    try:
        # Load credentials from JSON file (complexity-specific)
        creds = get_mssql_credentials()
        
        server = creds['server']
        database = creds['database']
        user = creds['user']  # Already decrypted by get_mssql_credentials()
        password = creds['password']  # Already decrypted by get_mssql_credentials()
        port = int(creds.get('port', 1433))
        
        # Extract security parameters
        security = creds.get('security', 'NONE')
        
        # ✅ CENTRALIZED: Use same SSL logic as migration path
        # CRITICAL: ODBC Driver 18 defaults Encrypt=yes, so we must explicitly set it
        if security == "SSL":
            # SSL mode: Enable encryption and trust self-signed certificates
            encrypt = "yes"
            trust_server_certificate = "yes"
        else:
            # NONE mode: Explicitly disable encryption to avoid certificate errors
            encrypt = "no"
            trust_server_certificate = "yes"  # Trust self-signed certs for Driver 18
        
        logger.info(f"🔍 Connecting to MSSQL: {server}:{port}")
        logger.info(f"   Security: {security}, Encrypt: {encrypt}, TrustServerCertificate: {trust_server_certificate}")
        
        # ✅ CENTRALIZED: Use centralized connection string builder (inherits Driver 18 logic)
        conn_str = build_mssql_connection_string(
            server=server,
            database=database,
            user=user,
            password=password,
            port=port,
            encrypt=encrypt,
            trust_server_certificate=trust_server_certificate,
            ssl_cert_path=creds.get('ssl_cert_path')
        )
        
        connection = pyodbc.connect(conn_str, timeout=30)
        logger.info("✅ MSSQL connection established successfully")
        
        yield connection
        
    except pyodbc.Error as e:
        error_msg = f"MSSQL connection failed: {str(e)}"
        logger.error(f"❌ {error_msg}")
        raise MSSQLComplexityError(error_msg)
    except Exception as e:
        error_msg = f"Unexpected error creating MSSQL connection: {str(e)}"
        logger.error(f"❌ {error_msg}")
        raise MSSQLComplexityError(error_msg)
    finally:
        if connection:
            try:
                connection.close()
                logger.info("🔒 MSSQL connection closed")
            except Exception as e:
                logger.warning(f"⚠️ Error closing MSSQL connection: {e}")

def validate_schema_name(schema: str) -> str:
    """Validate and sanitize schema name for MSSQL"""
    schema = schema.strip()
    if not schema:
        raise HTTPException(status_code=400, detail="Schema name is required")
    if not all(c.isalnum() or c in ['_', '$'] for c in schema):
        raise HTTPException(status_code=400, detail="Invalid schema name format")
    if len(schema) > 128:
        raise HTTPException(status_code=400, detail="Schema name too long")
    return schema

def fetch_lob_tables(schema: str) -> List[Dict[str, str]]:
    """Fetch tables & columns with MSSQL BLOB/CLOB-like types in given schema using stored credentials."""
    try:
        schema = validate_schema_name(schema)

        with get_mssql_connection() as conn:
            cursor = conn.cursor()

            query_tables = """
            SELECT DISTINCT t.name AS table_name, c.name AS column_name
            FROM sys.tables t
            INNER JOIN sys.columns c ON t.object_id = c.object_id
            INNER JOIN sys.types ty ON c.user_type_id = ty.user_type_id
            INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
            WHERE s.name = ?
              AND (
                    ty.name IN ('varbinary', 'varchar', 'nvarchar', 'text', 'ntext', 'image')
                    AND (c.max_length = -1 OR ty.name IN ('text', 'ntext', 'image'))
                  )
            ORDER BY t.name, c.name
            """

            cursor.execute(query_tables, (schema,))
            results = cursor.fetchall()

            lob_tables = [
                {"table_name": row[0], "column_name": row[1]} 
                for row in results
            ]

            logger.debug(f"Found {len(lob_tables)} LOB columns in schema '{schema}'")
            return lob_tables

    except Exception as e:
        logger.warning(f"Error fetching LOB tables for schema '{schema}': {e}")
        return []

def fetch_mssql_values(schema: str) -> Dict[str, Any]:
    """
    Fetch comprehensive MSSQL database metrics for complexity analysis using stored credentials.
    """
    try:
        schema = validate_schema_name(schema)

        # Use stored credentials for connection
        with get_mssql_connection() as conn:
            cursor = conn.cursor()

            # Query 1: Get data volume (convert MB to GB)
            try:
                cursor.execute("""
                    SELECT COALESCE(SUM(CAST(reserved_page_count AS BIGINT)) * 8.0 / 1024, 0) 
                    FROM sys.dm_db_partition_stats
                """)
                volume_result = cursor.fetchone()
                data_volume_mb = float(volume_result[0]) if volume_result and volume_result[0] is not None else 0.0
                data_volume_gb = round(data_volume_mb / 1024.0, 2)
            except Exception as e:
                logger.warning(f"Could not get data volume: {e}")
                data_volume_gb = 0.0

            # Query 2: Get table count for specific schema
            try:
                cursor.execute("""
                    SELECT COUNT(*) 
                    FROM INFORMATION_SCHEMA.TABLES 
                    WHERE TABLE_TYPE='BASE TABLE' AND TABLE_SCHEMA = ?
                """, (schema,))
                tables_result = cursor.fetchone()
                num_tables = int(tables_result[0]) if tables_result and tables_result[0] is not None else 0
            except Exception as e:
                logger.warning(f"Could not get table count for schema '{schema}': {e}")
                num_tables = 0

            # Query 3: Get WorkOrder count (multiple attempts)
            workorder_records = 0
            workorder_queries = [
                f"SELECT COUNT(*) FROM [{schema}].[WorkOrder]",
                f"SELECT COUNT(*) FROM {schema}.WorkOrder", 
                "SELECT COUNT(*) FROM WorkOrder"
            ]

            for query in workorder_queries:
                try:
                    cursor.execute(query)
                    workorder_result = cursor.fetchone()
                    workorder_records = int(workorder_result[0]) if workorder_result and workorder_result[0] is not None else 0
                    break
                except Exception as e:
                    logger.debug(f"WorkOrder query failed: {query} - {e}")
                    continue

            # Query 4: Get indexes count for specific schema
            try:
                cursor.execute("""
                    SELECT COUNT(*) 
                    FROM sys.indexes i
                    INNER JOIN sys.tables t ON i.object_id = t.object_id
                    INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
                    WHERE s.name = ?
                """, (schema,))
                indexes_result = cursor.fetchone()
                num_indexes = int(indexes_result[0]) if indexes_result and indexes_result[0] is not None else 0
            except Exception as e:
                logger.warning(f"Could not get indexes count for schema '{schema}': {e}")
                num_indexes = 0

            # Query 5: Get BLOB/CLOB count
            try:
                blobclob_count = len(fetch_lob_tables(schema))
            except Exception as e:
                logger.warning(f"Failed to get LOB count for schema '{schema}': {e}")
                blobclob_count = 0

            # Build result
            result = {
                "data_volume_gb": data_volume_gb,
                "num_tables": num_tables,
                "workorder_records": workorder_records,
                "num_indexes": num_indexes,
                "blobclob_records": blobclob_count,
                "schema": schema,
                "source_type": "mssql"
            }

            logger.info(f"MSSQL metrics extracted for schema '{schema}': {result}")
            return result

    except MSSQLComplexityError as e:
        # Re-raise MSSQLComplexityError as HTTPException for API
        logger.error(f"MSSQL credentials error: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except pyodbc.DatabaseError as e:
        error_msg = f"MSSQL database error for schema '{schema}': {str(e)}"
        logger.error(error_msg)
        raise HTTPException(status_code=500, detail=error_msg)
    except Exception as e:
        error_msg = f"Error fetching MSSQL metrics for schema '{schema}': {e}"
        logger.error(error_msg)
        raise HTTPException(status_code=500, detail=error_msg)

def call_watsonx_model(input_data: Dict[str, Any]) -> Dict[str, Any]:
    """Call WatsonX complexity prediction service with MSSQL metrics."""
    try:
        # Import WatsonX service
        from .watsonx_complexity import predict_database_complexity

        logger.debug(f"Calling WatsonX with MSSQL data: {input_data}")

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
                "type": "watsonx_llm_mssql",
                "model_id": prediction.get("model_id", "meta-llama/llama-3-3-70b-instruct"),
                "training_data_size": prediction.get("total_training_examples", 0)
            }
        }

        logger.info(f"WatsonX MSSQL prediction: {prediction['complexity_level']} (confidence: {prediction.get('confidence_score', 0.8):.2f})")
        return response

    except ImportError as e:
        error_msg = f"WatsonX service not available: {e}"
        logger.error(error_msg)
        raise HTTPException(status_code=503, detail=error_msg)
    except Exception as e:
        error_msg = f"WatsonX MSSQL prediction failed: {e}"
        logger.error(error_msg)
        raise HTTPException(status_code=500, detail=error_msg)

# Backward compatibility alias
call_ibm_model = call_watsonx_model
