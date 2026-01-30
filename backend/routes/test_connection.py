# backend/routes/test_connection.py
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal, Optional, Dict, Any
import logging
import os
import ibm_db

from connections.oracle_connection import test_and_save_oracle_connection
from connections.db2_connection import test_and_save_db2_connection, DB2ConnectionError
from connections.sql_connection import test_and_save_mssql_connection
from utils.credentials_store import save_credentials, get_credentials, clear_credentials
from utils.helper.decryption import decrypt_aes

router = APIRouter()
logger = logging.getLogger(__name__)

# =========================================================
# Helpers
# =========================================================

def maybe_decrypt(value: str) -> str:
    """Decrypt value only if it looks encrypted."""
    if not value:
        return value
    if len(value) > 32:
        try:
            return decrypt_aes(value)
        except Exception:
            pass
    return value

# =========================================================
# Request Models (ORDERED TO PREVENT NAMEERROR)
# =========================================================

class SSLCert(BaseModel):
    """
    Unified certificate model. 
    Defined first so other models can reference it.
    """
    filename: str
    content: str

class SSLCertificate(BaseModel):
    """Kept for backward compatibility with DB2 model if needed"""
    filename: str
    content: str

class OracleTestRequest(BaseModel):
    """
    Pydantic model for Oracle connection test requests.
    Matches the exact structure sent by React components:
    - SourceConnection.jsx
    - ComplexitySourceTest.jsx
    - TargetConnection.jsx (for potential Oracle targets)
    """
    user: str = Field(..., min_length=1, description="Oracle username (encrypted)")
    password: str = Field(..., min_length=1, description="Oracle password (encrypted)")
    host: str = Field(..., min_length=1, description="Oracle server hostname or IP")
    port: str = Field(..., min_length=1, description="Port number (1521 for TCP, 2484 for TCPS)")
    sid: Optional[str] = Field(None, description="Oracle SID (optional)")
    service_name: Optional[str] = Field(None, description="Oracle Service Name (optional)")
    security: Optional[Literal["NONE", "SSL"]] = Field("NONE", description="Security mode: NONE or SSL")
    ssl_cert: Optional[SSLCert] = Field(None, description="SSL certificate with filename and content")

# Keep backward compatibility alias
class OracleConnectionParams(BaseModel):
    """Backward compatibility alias for OracleTestRequest"""
    user: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)
    host: str = Field(..., min_length=1)
    port: str = Field(..., min_length=1)
    sid: Optional[str] = None
    service_name: Optional[str] = None
    security: Optional[Literal["NONE", "SSL"]] = "NONE"
    ssl_cert: Optional[SSLCert] = None

class DB2ConnectionParams(BaseModel):
    host: str = Field(..., min_length=1)
    port: int = Field(..., ge=1, le=65535)
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)
    database: str = Field(..., min_length=1)
    security: Optional[str] = None
    ssl_cert: Optional[SSLCertificate] = None

class MSSQLConnectionParams(BaseModel):
    """
    Pydantic model for MSSQL connection test requests.
    Matches the exact structure sent by React components:
    - SourceConnection.jsx
    - ComplexitySourceTest.jsx
    """
    server: str = Field(..., min_length=1, description="MSSQL server hostname or IP")
    database: str = Field(..., min_length=1, description="Database name")
    user: str = Field(..., min_length=1, description="MSSQL username (encrypted)")
    password: str = Field(..., min_length=1, description="MSSQL password (encrypted)")
    port: int = Field(1433, ge=1, le=65535, description="Port number (default: 1433)")
    security: Optional[Literal["NONE", "SSL"]] = Field("NONE", description="Security mode: NONE or SSL")
    encrypt: Optional[Literal["yes", "no"]] = Field(None, description="Encryption setting (optional, auto-set based on security)")
    trust_server_certificate: Optional[Literal["yes", "no"]] = Field("no", description="Trust server certificate (optional)")
    ssl_cert: Optional[SSLCert] = Field(None, description="SSL certificate with filename and content")

class MigrationConnectionParams(BaseModel):
    source_type: Literal["oracle", "mssql"]
    source_creds: Dict[str, Any]
    target_creds: Dict[str, Any]

class ConnectionTestResponse(BaseModel):
    status: Literal["success", "failure"]
    message: str
    connection_id: Optional[str] = None

class CredentialsResponse(BaseModel):
    source_type: str
    target_type: str
    source_creds: Dict[str, Any]
    target_creds: Dict[str, Any]

# =========================================================
# Routes
# =========================================================

@router.post("/test-db2", response_model=ConnectionTestResponse)
def test_db2(params: DB2ConnectionParams):
    """
    ✅ ABSOLUTE ZERO: Test DB2 connection with centralized factory.
    Supports both SSL and non-SSL connections with 100% accuracy.
    Automatically decrypts credentials and saves to CouchDB on success.
    """
    try:
        # Validate security parameter
        if params.security:
            security_upper = params.security.upper()
            if security_upper not in ["SSL", "NONE"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid security value: '{params.security}'. Must be 'SSL', 'NONE', or null"
                )
        
        # Validate SSL certificate if SSL is enabled
        if params.security and params.security.upper() == "SSL":
            if not params.ssl_cert or not params.ssl_cert.content:
                raise HTTPException(
                    status_code=400,
                    detail="SSL enabled but no certificate content provided"
                )
            
            # Validate certificate content
            cert_content = params.ssl_cert.content.strip()
            if cert_content.lower() in ["string", "test", "placeholder", "example"]:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid certificate content - appears to be a placeholder"
                )
            
            # Validate certificate format
            if not ("BEGIN CERTIFICATE" in cert_content or "BEGIN RSA" in cert_content):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid certificate format - does not appear to be valid PEM"
                )
        
        # Prepare user input for centralized function
        user_input = {
            "username": params.username,  # Encrypted from frontend
            "password": params.password,  # Encrypted from frontend
            "host": params.host,
            "port": params.port,
            "database": params.database,
            "security": params.security if params.security else "NONE"
        }
        
        # Add SSL certificate if present
        if params.ssl_cert:
            user_input["ssl_cert"] = {
                "filename": params.ssl_cert.filename,
                "content": params.ssl_cert.content
            }
        
        # ✅ CENTRALIZED: Use centralized test function
        # This automatically decrypts credentials, handles SSL, and saves to CouchDB
        result = test_and_save_db2_connection(user_input)
        
        return {
            "status": "success",
            "message": result["message"],
            "connection_id": result["connection_id"]
        }
        
    except DB2ConnectionError as e:
        # Handle DB2-specific connection errors
        error_msg = str(e)
        logger.error(f"❌ DB2 connection test failed: {error_msg}")
        raise HTTPException(status_code=400, detail=error_msg)
        
    except HTTPException:
        # Re-raise HTTP exceptions as-is
        raise
        
    except Exception as e:
        # Handle unexpected errors
        error_msg = str(e)
        logger.error(f"❌ Unexpected error during DB2 connection test: {error_msg}")
        raise HTTPException(status_code=500, detail=f"Unexpected error: {error_msg}")

@router.post("/test-oracle", response_model=ConnectionTestResponse)
def test_oracle(params: OracleTestRequest):
    """
    Test Oracle connection with SSL/TCPS support and auto-save on success.
    
    This endpoint:
    1. Validates the request parameters
    2. Tests the Oracle connection using test_and_save_oracle_connection()
    3. Automatically saves credentials to CouchDB on success
    4. Returns a standardized response
    
    Frontend Components:
    - SourceConnection.jsx (Initial setup)
    - ComplexitySourceTest.jsx (Validation testing)
    - TargetConnection.jsx (For potential target-side Oracle setups)
    """
    # Validate that either SID or SERVICE_NAME is provided
    if not (params.sid or params.service_name):
        raise HTTPException(
            status_code=400,
            detail="Either 'sid' or 'service_name' must be provided"
        )
    
    # Validate SSL certificate ONLY if SSL is enabled
    if params.security and params.security.upper() == "SSL":
        if not params.ssl_cert:
            raise HTTPException(
                status_code=400,
                detail="SSL certificate is required when security is set to 'SSL'"
            )
        
        if not params.ssl_cert.content or not params.ssl_cert.filename:
            raise HTTPException(
                status_code=400,
                detail="SSL certificate must include both filename and content"
            )
        
        # Validate certificate format
        cert_content = params.ssl_cert.content.strip()
        if not ("BEGIN CERTIFICATE" in cert_content or "BEGIN RSA" in cert_content):
            raise HTTPException(
                status_code=400,
                detail="Invalid certificate format - does not appear to be a valid PEM certificate"
            )
    elif params.ssl_cert:
        # If security is not SSL but ssl_cert is provided, ignore it
        logger.warning("SSL certificate provided but security is not 'SSL' - ignoring certificate")
        params.ssl_cert = None
    
    try:
        # Call centralized test and save function
        result = test_and_save_oracle_connection(params.dict())
        
        return ConnectionTestResponse(
            status=result["status"],
            message=result["message"],
            connection_id=result.get("connection_id")
        )
        
    except Exception as e:
        logger.error(f"❌ Oracle connection test failed: {e}")
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

@router.post("/test-mssql", response_model=ConnectionTestResponse)
def test_mssql(params: MSSQLConnectionParams):
    """
    Test MSSQL connection with SSL support and auto-save on success.
    
    This endpoint:
    1. Validates the request parameters
    2. Tests the MSSQL connection using test_and_save_mssql_connection()
    3. Automatically saves credentials to CouchDB on success
    4. Returns a standardized response
    
    Frontend Components:
    - SourceConnection.jsx (Initial setup)
    - ComplexitySourceTest.jsx (Validation testing)
    """
    # Validate SSL certificate ONLY if SSL is enabled
    if params.security and params.security.upper() == "SSL":
        if not params.ssl_cert:
            raise HTTPException(
                status_code=400,
                detail="SSL certificate is required when security is set to 'SSL'"
            )
        
        if not params.ssl_cert.content or not params.ssl_cert.filename:
            raise HTTPException(
                status_code=400,
                detail="SSL certificate must include both filename and content"
            )
        
        # Validate certificate format
        cert_content = params.ssl_cert.content.strip()
        if not ("BEGIN CERTIFICATE" in cert_content or "BEGIN RSA" in cert_content):
            raise HTTPException(
                status_code=400,
                detail="Invalid certificate format - does not appear to be a valid PEM certificate"
            )
    elif params.ssl_cert:
        # If security is not SSL but ssl_cert is provided, ignore it
        logger.warning("SSL certificate provided but security is not 'SSL' - ignoring certificate")
        params.ssl_cert = None
    
    try:
        # Call centralized test and save function
        result = test_and_save_mssql_connection(params.dict())
        
        return ConnectionTestResponse(
            status=result["status"],
            message=result["message"],
            connection_id=result.get("connection_id")
        )
        
    except Exception as e:
        logger.error(f"❌ MSSQL connection test failed: {e}")
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

@router.post("/save-connections", response_model=ConnectionTestResponse)
def save_migration_connections(params: MigrationConnectionParams):
    try:
        save_credentials(params.source_type, "db2", params.source_creds, params.target_creds)
        target_host = params.target_creds.get("host", "unknown")
        return {"status": "success", "message": "Credentials saved successfully",
                "connection_id": f"{params.source_type}_to_db2_{target_host}"}
    except Exception as e:
        logger.error("Failed to save credentials", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/get-credentials/{source_type}", response_model=CredentialsResponse)
def get_saved_credentials(source_type: Literal["oracle", "mssql"]):
    credentials = get_credentials(f"{source_type}_to_db2")
    if not credentials:
        raise HTTPException(status_code=404, detail="No credentials found")
    return {"source_type": source_type, "target_type": "db2",
            "source_creds": credentials.get("source", {}), "target_creds": credentials.get("target", {})}

@router.get("/has-credentials/{source_type}")
def has_credentials(source_type: Literal["oracle", "mssql"]):
    return {"has_credentials": get_credentials(f"{source_type}_to_db2") is not None}

@router.delete("/clear-credentials")
def clear_all_saved_credentials():
    clear_credentials()
    return {"status": "success", "message": "Cleared all saved migration credentials"}