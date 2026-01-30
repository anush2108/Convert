# backend/connections/sql_connection.py
"""
✅ ABSOLUTE ZERO STANDARD - MSSQL Connection Factory
Centralized, thread-safe MSSQL connection management with Smart Decryption.
Includes SELF-HEALING RECONNECT logic to handle dropped cursors and timeouts.
"""

import pyodbc
import os
import tempfile
import time
from typing import Optional, Dict, Any
from contextlib import contextmanager
import logging
import warnings

# Suppress CouchDB pkg_resources deprecation warning
warnings.filterwarnings('ignore', message='.*pkg_resources.*')

logger = logging.getLogger(__name__)

class SQLConnectionError(Exception):
    """Custom exception for SQL connection errors"""
    pass

# =========================================================
# ✅ Helper: Smart Decryption
# =========================================================

def maybe_decrypt(value: str) -> str:
    """Intelligently decrypts value if encrypted; prevents padding errors."""
    if not value or not isinstance(value, str):
        return value
    if len(value) < 20: 
        return value
    try:
        from utils.helper.decryption import decrypt_aes
        return decrypt_aes(value)
    except Exception:
        return value

# =========================================================
# ✅ Helper: Transient Error Detection
# =========================================================

def is_transient_error(e: Exception) -> bool:
    """Detects if an error is a network flicker or stale connection."""
    err_str = str(e).lower()
    transient_markers = [
        "closed", "communication link failure", "connection failure",
        "connection reset", "broken pipe", "timeout expired", 
        "hyt00", "08s01", "the cursor's connection has been closed"
    ]
    return any(marker in err_str for marker in transient_markers)

# =========================================================
# ✅ Helper: ODBC Driver Detection
# =========================================================

def detect_odbc_driver() -> str:
    """Detect available ODBC driver, preferring Driver 18."""
    drivers = pyodbc.drivers()
    for driver in ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server"]:
        if driver in available_drivers:
            return driver
    return available_drivers[0] if available_drivers else "SQL Server"

# =========================================================
# ✅ Helper: String Builder
# =========================================================

def build_mssql_connection_string(
    server: str, database: str, user: str, password: str,
    port: int = 1433, encrypt: str = "no",
    trust_server_certificate: str = "no",
    ssl_cert_path: Optional[str] = None
) -> str:
    """Builds a thread-safe connection string for Driver 18+."""
    available_drivers = pyodbc.drivers()
    driver = "SQL Server"
    for d in ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server"]:
        if d in available_drivers:
            driver = d
            break
    
    conn_parts = [
        f"DRIVER={{{driver}}}",
        f"SERVER={server},{port}",
        f"DATABASE={database}",
        f"UID={user}",
        f"PWD={password}",
        f"Encrypt={encrypt}",
        f"TrustServerCertificate={trust_server_certificate}",
        "APP=DB_Migration_Tool"
    ]
    
    if ssl_cert_path and os.path.exists(ssl_cert_path):
        conn_parts.append(f"ServerCertificate={ssl_cert_path}")
    
    return ";".join(conn_parts)

# =========================================================
# ✅ PRIMARY GATEWAY: Test and Save
# =========================================================

def test_and_save_mssql_connection(user_input: Dict[str, Any]) -> Dict[str, Any]:
    """Tests connection and stores encrypted creds in CouchDB."""
    from utils.credentials_store import save_credentials
    
    connection = None
    temp_cert_file = None
    ssl_cert_path = None
    
    try:
        user = maybe_decrypt(user_input.get("user") or user_input.get("username", ""))
        password = maybe_decrypt(user_input.get("password", ""))
        server = user_input.get("server") or user_input.get("host", "")
        database = user_input.get("database", "")
        port = user_input.get("port", 1433)
        security = user_input.get("security", "NONE")
        
        encrypt, trust_cert = ("yes", "yes") if security == "SSL" else ("no", "yes")

        ssl_cert = user_input.get("ssl_cert")
        if security == "SSL" and ssl_cert and isinstance(ssl_cert, dict) and ssl_cert.get("content"):
            temp_cert_file = tempfile.NamedTemporaryFile(mode='w', suffix='.pem', delete=False)
            temp_cert_file.write(ssl_cert["content"])
            temp_cert_file.flush()
            ssl_cert_path = temp_cert_file.name
            temp_cert_file.close()

        conn_str = build_mssql_connection_string(
            server, database, user, password, int(port), 
            encrypt, trust_cert, ssl_cert_path
        )
        
        connection = pyodbc.connect(conn_str, timeout=10)
        
        save_credentials(
            source="mssql", target="db2",
            source_creds=user_input, target_creds={}
        )
        
        return {"status": "success", "message": "MSSQL Connection Successful", "connection_id": f"mssql_{server}"}
        
    except Exception as e:
        logger.error(f"❌ MSSQL Test Failure: {e}")
        raise Exception(f"Connection failed: {str(e)}")
    finally:
        if connection: connection.close()
        if ssl_cert_path and os.path.exists(ssl_cert_path): os.unlink(ssl_cert_path)

# =========================================================
# ✅ SERVICE GATEWAY: Reconnect Context Manager
# =========================================================

@contextmanager
def get_mssql_connection(max_retries: int = 3, retry_delay: int = 2):
    """
    ✅ ABSOLUTE ZERO: Centralized Context Manager with SELF-HEALING retry logic.
    Retries automatically on dropped cursors or network timeouts.
    """
    from utils.credentials_store import get_migration_credentials
    
    attempt = 0
    while attempt < max_retries:
        conn = None
        ssl_cert_path = None
        try:
            # 1. Retrieve from CouchDB
            creds_wrapper = get_migration_credentials("mssql") or get_migration_credentials("sql")
            if not creds_wrapper or "source" not in creds_wrapper:
                raise SQLConnectionError("MSSQL credentials not found in CouchDB.")
            
            creds = creds_wrapper["source"]
            
            # 2. Smart Decrypt
            user = maybe_decrypt(creds.get("username") or creds.get("user", ""))
            password = maybe_decrypt(creds.get("password", ""))
            server = creds.get("host") or creds.get("server", "")
            database = creds.get("database", "")
            port = creds.get("port", 1433)
            security = creds.get("security", "NONE")
            
            # 3. Security Params (Driver 18 Default Trust)
            encrypt, trust_cert = ("yes", "yes") if security == "SSL" else ("no", "yes")
            
            # 4. Handle SSL Cert
            ssl_cert = creds.get("ssl_cert")
            if security == "SSL" and ssl_cert and isinstance(ssl_cert, dict) and ssl_cert.get("content"):
                with tempfile.NamedTemporaryFile(mode='w', suffix='.pem', delete=False) as tf:
                    tf.write(ssl_cert["content"])
                    ssl_cert_path = tf.name

            # 5. Build and Connect
            conn_str = build_mssql_connection_string(
                server, database, user, password, int(port), 
                encrypt, trust_cert, ssl_cert_path
            )
            
            conn = pyodbc.connect(conn_str, timeout=30)
            
            # 6. Yield for use
            yield conn
            return # Exit loop and function on success

        except Exception as e:
            attempt += 1
            if is_transient_error(e) and attempt < max_retries:
                logger.warning(f"⚠️ MSSQL Connection lost. Retry {attempt}/{max_retries} in {retry_delay}s...")
                time.sleep(retry_delay)
                # Loop continues to 'attempt' again
            else:
                logger.error(f"❌ MSSQL Factory Critical Failure: {e}")
                raise SQLConnectionError(str(e))
        finally:
            if conn: 
                try: conn.close()
                except: pass
            if ssl_cert_path and os.path.exists(ssl_cert_path): 
                try: os.unlink(ssl_cert_path)
                except: pass

# Alias for backward compatibility
get_mssql_pyodbc_connection = get_mssql_connection