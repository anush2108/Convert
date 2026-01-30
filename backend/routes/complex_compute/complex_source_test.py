#routes/complex_compute/complex_source_test.py
import os
import json
import uuid
import logging
from datetime import datetime
from typing import Optional, Dict, Any, Union, Literal
from pathlib import Path
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, validator

from utils.helper.decryption import encrypt_aes, decrypt_aes
# ✅ CENTRALIZED: Import connection test functions
from connections.oracle_connection import test_and_save_oracle_connection
from connections.sql_connection import test_and_save_mssql_connection

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = APIRouter(prefix="/complexity", tags=["complexity-connection-test"])

BASE_DIR = Path(__file__).resolve().parent
CREDENTIALS_FILE = str(BASE_DIR / "complex_source_creds.json")

# --- Models ---
class SSLCert(BaseModel):
    """SSL Certificate model with filename and content"""
    filename: str
    content: str

class OracleConnectionParams(BaseModel):
    db_type: Literal["oracle"] = Field("oracle", description="Database type")
    user: str = Field(..., min_length=1, description="Oracle username")
    password: str = Field(..., min_length=1, description="Oracle password")
    host: str = Field(..., min_length=1, description="Oracle host address")
    port: str = Field(..., min_length=1, description="Oracle port")
    sid: Optional[str] = Field(None, description="Oracle SID")
    service_name: Optional[str] = Field(None, description="Oracle service name")
    security: Optional[Literal["NONE", "SSL"]] = Field("NONE", description="Security mode")
    ssl_cert: Optional[SSLCert] = Field(None, description="SSL certificate")

class MSSQLConnectionParams(BaseModel):
    db_type: Literal["mssql"] = Field("mssql", description="Database type")
    server: str = Field(..., min_length=1, description="SQL Server host")
    database: str = Field(..., min_length=1, description="Database name")
    user: str = Field(..., min_length=1, description="SQL Server username")
    password: str = Field(..., min_length=1, description="SQL Server password")
    port: int = Field(1433, ge=1, le=65535, description="SQL Server port")

ConnectionParams = Union[OracleConnectionParams, MSSQLConnectionParams]

class ConnectionTestRequest(BaseModel):
    db_type: Literal["oracle", "mssql"] = Field(..., description="Database type to test")
    user: Optional[str] = Field(None, description="Database username")
    password: Optional[str] = Field(None, description="Database password")
    host: Optional[str] = Field(None, description="Oracle host address")
    port: Optional[Union[str, int]] = Field(None, description="Database port")
    sid: Optional[str] = Field(None, description="Oracle SID")
    service_name: Optional[str] = Field(None, description="Oracle service name")
    security: Optional[Literal["NONE", "SSL"]] = Field("NONE", description="Security mode")
    ssl_cert: Optional[SSLCert] = Field(None, description="SSL certificate")
    server: Optional[str] = Field(None, description="SQL Server host")
    database: Optional[str] = Field(None, description="Database name")

    @validator('*', pre=True, always=True)
    def validate_params_by_db_type(cls, v, values, field):
        db_type = values.get('db_type')
        if db_type == 'oracle':
            required_oracle_fields = ['user', 'password', 'host', 'port']
            if field.name in required_oracle_fields and (v is None or str(v).strip() == ''):
                raise ValueError(f'{field.name} is required for Oracle connections')
        elif db_type == 'mssql':
            required_mssql_fields = ['server', 'database', 'user', 'password']
            if field.name in required_mssql_fields and (v is None or str(v).strip() == ''):
                raise ValueError(f'{field.name} is required for MSSQL connections')
        return v

class ConnectionResponse(BaseModel):
    success: bool
    message: str
    connection_id: str
    db_type: str
    timestamp: str
    host: str

# --- Encryption helpers ---
def encrypt_creds(creds_dict: Dict) -> Dict:
    """Encrypt sensitive fields ('user', 'username', 'password') in a credentials dictionary."""
    encrypted = {}
    for k, v in creds_dict.items():
        if k in ("user", "username", "password") and isinstance(v, str):
            try:
                encrypted[k] = encrypt_aes(v)
            except Exception:
                encrypted[k] = v
        else:
            encrypted[k] = v
    return encrypted

def decrypt_creds(creds_dict: Dict) -> Dict:
    """Decrypt sensitive fields ('user', 'username', 'password') in a credentials dictionary."""
    decrypted = {}
    for k, v in creds_dict.items():
        if k in ("user", "username", "password") and isinstance(v, str):
            try:
                decrypted[k] = decrypt_aes(v)
            except Exception:
                decrypted[k] = v
        else:
            decrypted[k] = v
    return decrypted

# --- File operations ---
def load_credentials() -> Dict[str, Any]:
    try:
        if os.path.exists(CREDENTIALS_FILE):
            with open(CREDENTIALS_FILE, 'r') as f:
                data = json.load(f)
                logger.info(f"Loaded credentials from {CREDENTIALS_FILE}")
                return data
        logger.info(f"No existing credentials file found at {CREDENTIALS_FILE}")
        return {}
    except Exception as e:
        logger.warning(f"Error loading credentials file: {e}")
        return {}

def save_credentials(credentials: Dict[str, Any]) -> None:
    try:
        Path(CREDENTIALS_FILE).parent.mkdir(parents=True, exist_ok=True)
        with open(CREDENTIALS_FILE, 'w') as f:
            json.dump(credentials, f, indent=2, default=str)
        logger.info(f"Credentials saved to {CREDENTIALS_FILE}")
    except Exception as e:
        logger.error(f"Error saving credentials file: {e}")
        raise

def load_decrypted_source_creds() -> Optional[Dict]:
    credentials = load_credentials()
    source = credentials.get("source_creds")
    return decrypt_creds(source) if source else None

# --- Store encrypted at-rest after successful test ---
def clear_and_store_connection(db_type: str, connection_params: Dict[str, Any], connection_id: str) -> None:
    try:
        if db_type == "oracle":
            source_creds = encrypt_creds({
                "sourceType": "oracle",
                "user": connection_params.get('user', ''),
                "password": connection_params.get('password', ''),
                "host": connection_params.get('host', ''),
                "port": str(connection_params.get('port', '')),
                "sid": connection_params.get('sid', ''),
                "service_name": connection_params.get('service_name', ''),
                "security": connection_params.get('security', 'NONE'),
                "ssl_cert": connection_params.get('ssl_cert')  # Store as-is (not encrypted)
            })
        elif db_type == "mssql":
            source_creds = encrypt_creds({
                "sourceType": "mssql",
                "server": connection_params.get('server', ''),
                "database": connection_params.get('database', ''),
                "user": connection_params.get('user', ''),
                "password": connection_params.get('password', ''),
                "port": str(connection_params.get('port', '1433'))
            })
        else:
            raise ValueError(f"Unsupported database type: {db_type}")
        credentials = {
            "source_creds": source_creds,
            "connection_id": connection_id,
            "tested_at": datetime.now().isoformat(),
            "status": "active"
        }
        save_credentials(credentials)
        logger.info(f"Stored new {db_type} connection credentials with ID: {connection_id}")
    except Exception as e:
        logger.error(f"Error storing connection credentials: {e}")
        raise

# ✅ CENTRALIZED: Connection testing now uses centralized factories
# Removed 155 lines of duplicate connection code (test_oracle_connection and test_mssql_connection)
# These functions are replaced by calls to centralized test_and_save_oracle_connection()
# and test_and_save_mssql_connection() which inherit all SSL/TLS and Driver 18 logic

# --- API endpoints ---
@router.post("/complexity-source-test", response_model=ConnectionResponse)
async def complexity_source_test(params: ConnectionTestRequest):
    """
    ✅ CENTRALIZED: Test database connection using centralized factories.
    Uses test_and_save_oracle_connection() and test_and_save_mssql_connection()
    which inherit all SSL/TLS and Driver 18 security logic.
    
    Note: We intercept the CouchDB save and use JSON file storage instead.
    """
    try:
        db_type = params.db_type
        logger.info(f"Received {db_type.upper()} connection test request")
        
        # Prepare encrypted credentials for centralized test functions
        # The centralized functions expect encrypted credentials and will decrypt internally
        user_input = params.dict()
        connection_id = str(uuid.uuid4())
        
        # ✅ CENTRALIZED: Use centralized test functions (inherit SSL/TLS logic)
        if db_type == "oracle":
            try:
                # Call centralized Oracle test function
                result = test_and_save_oracle_connection(user_input)
                success = result.get("status") == "success"
                message = result.get("message", "Oracle connection successful")
                host = params.host
            except Exception as e:
                success = False
                message = str(e)
                host = params.host
                
        elif db_type == "mssql":
            try:
                # Call centralized MSSQL test function
                result = test_and_save_mssql_connection(user_input)
                success = result.get("status") == "success"
                message = result.get("message", "MSSQL connection successful")
                host = params.server
            except Exception as e:
                success = False
                message = str(e)
                host = params.server
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported database type: {db_type}"
            )
        
        if success:
            # ✅ COMPLEXITY-SPECIFIC: Save to JSON file (not CouchDB)
            # Decrypt credentials for JSON storage
            params_dict = params.dict()
            params_dict["user"] = decrypt_aes(params_dict["user"])
            params_dict["password"] = decrypt_aes(params_dict["password"])
            clear_and_store_connection(db_type, params_dict, connection_id)
            
            response = ConnectionResponse(
                success=True,
                message=message,
                connection_id=connection_id,
                db_type=db_type,
                timestamp=datetime.now().isoformat(),
                host=host
            )
            logger.info(f"✅ {db_type.upper()} connection test successful - ID: {connection_id}")
            return response
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=message
            )
    except HTTPException:
        raise
    except Exception as e:
        error_msg = f"Connection test endpoint error: {str(e)}"
        logger.error(error_msg)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_msg
        )

@router.get("/stored-credentials")
async def get_stored_credentials():
    try:
        credentials = load_credentials()
        decrypted_source_creds = decrypt_creds(credentials.get("source_creds", {})) if "source_creds" in credentials else None
        return {
            'source_creds': decrypted_source_creds,
            'connection_id': credentials.get('connection_id'),
            'tested_at': credentials.get('tested_at'),
            'status': credentials.get('status'),
            'file_location': CREDENTIALS_FILE,
            'file_exists': os.path.exists(CREDENTIALS_FILE)
        }
    except Exception as e:
        error_msg = f"Error retrieving stored credentials: {str(e)}"
        logger.error(error_msg)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_msg
        )

@router.delete("/clear-all-credentials")
async def clear_all_credentials():
    try:
        if os.path.exists(CREDENTIALS_FILE):
            os.remove(CREDENTIALS_FILE)
            logger.info(f"Cleared all stored credentials from {CREDENTIALS_FILE}")
            return {
                "message": "All stored credentials cleared successfully",
                "file_location": CREDENTIALS_FILE
            }
        else:
            return {
                "message": "No credentials file found",
                "file_location": CREDENTIALS_FILE
            }
    except Exception as e:
        error_msg = f"Error clearing credentials: {str(e)}"
        logger.error(error_msg)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_msg
        )

@router.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "complexity-connection-test",
        "timestamp": datetime.now().isoformat(),
        "credentials_file_location": CREDENTIALS_FILE,
        "credentials_file_exists": os.path.exists(CREDENTIALS_FILE)
    }
