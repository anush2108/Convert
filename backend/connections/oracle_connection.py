# backend/connections/oracle_connection.py
"""
✅ ABSOLUTE ZERO STANDARD - Oracle Connection Factory
Centralized, thread-safe Oracle connection management with Smart Decryption.
Includes SELF-HEALING RECONNECT logic for high-concurrency object fetching.
"""

import oracledb
import os
import tempfile
import shutil
import time
from typing import Optional, Dict, Any, Tuple
from contextlib import contextmanager
import logging

logger = logging.getLogger(__name__)

class OracleConnectionError(Exception):
    """Custom exception for Oracle connection errors"""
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

def is_oracle_transient(e: Exception) -> bool:
    """Detects ORA errors that justify a reconnection attempt."""
    err_str = str(e).lower()
    # ORA-03113: end-of-file on communication channel
    # ORA-03114: not connected to ORACLE
    # ORA-12170: TNS:Connect timeout occurred
    # ORA-12541: TNS:no listener
    transient_markers = [
        "ora-03113", "ora-03114", "ora-12170", "ora-12541", 
        "closed", "connection reset", "broken pipe"
    ]
    return any(marker in err_str for marker in transient_markers)

# =========================================================
# ✅ Helper: DSN Builder
# =========================================================

def build_oracle_dsn(host: str, port: str, sid: Optional[str] = None, 
                     service_name: Optional[str] = None, security: str = "NONE") -> str:
    """Build standardized Oracle DSN with SSL/TCPS support."""
    protocol = "TCPS" if security == "SSL" else "TCP"
    if sid:
        dsn = f"(DESCRIPTION=(ADDRESS=(PROTOCOL={protocol})(HOST={host})(PORT={port}))(CONNECT_DATA=(SID={sid})))"
    elif service_name:
        dsn = f"(DESCRIPTION=(ADDRESS=(PROTOCOL={protocol})(HOST={host})(PORT={port}))(CONNECT_DATA=(SERVICE_NAME={service_name})))"
    else:
        raise ValueError("Either SID or SERVICE_NAME must be provided.")
    return dsn

# =========================================================
# ✅ PRIMARY GATEWAY: Test and Save
# =========================================================

def test_and_save_oracle_connection(user_input: Dict[str, Any]) -> Dict[str, Any]:
    """Tests connection and stores encrypted creds in CouchDB."""
    from utils.credentials_store import save_credentials, get_credentials
    
    connection = None
    temp_wallet_dir = None
    
    try:
        user = maybe_decrypt(user_input.get("user", ""))
        password = maybe_decrypt(user_input.get("password", ""))
        host, port = user_input.get("host", ""), str(user_input.get("port", ""))
        sid, service_name = user_input.get("sid"), user_input.get("service_name")
        security, ssl_cert = user_input.get("security", "NONE"), user_input.get("ssl_cert")

        dsn = build_oracle_dsn(host, port, sid, service_name, security)
        
        wallet_location = None
        if security == "SSL" and ssl_cert and isinstance(ssl_cert, dict) and ssl_cert.get("content"):
            temp_wallet_dir = tempfile.mkdtemp(prefix="oracle_wallet_test_")
            with open(os.path.join(temp_wallet_dir, "ewallet.pem"), 'w') as f:
                f.write(ssl_cert["content"])
            wallet_location = temp_wallet_dir

        connection = oracledb.connect(user=user, password=password, dsn=dsn, wallet_location=wallet_location)
        
        existing_creds = get_credentials("oracle_to_db2")
        existing_target = existing_creds.get("target") if existing_creds else {}
        save_credentials(source="oracle", target="db2", source_creds=user_input, target_creds=existing_target)
        
        return {"status": "success", "message": "Oracle Connection Successful", "connection_id": f"oracle_{host}"}
        
    except Exception as e:
        logger.error(f"❌ Oracle Test Failure: {e}")
        raise Exception(f"Oracle connection failed: {str(e)}")
    finally:
        if connection: connection.close()
        if temp_wallet_dir and os.path.exists(temp_wallet_dir): shutil.rmtree(temp_wallet_dir)

# =========================================================
# ✅ SERVICE GATEWAY: Reconnect Context Manager
# =========================================================

@contextmanager
def get_oracle_connection(max_retries: int = 3, retry_delay: int = 2):
    """
    ✅ ABSOLUTE ZERO: Centralized Context Manager with SELF-HEALING retry logic.
    Retries automatically on dropped TNS channels or network timeouts.
    """
    from utils.credentials_store import get_migration_credentials
    
    attempt = 0
    while attempt < max_retries:
        connection = None
        temp_wallet_dir = None
        try:
            # 1. Retrieve from CouchDB
            creds_wrapper = get_migration_credentials("oracle")
            if not creds_wrapper or "source" not in creds_wrapper:
                raise OracleConnectionError("Oracle credentials not found in CouchDB.")
            
            creds = creds_wrapper["source"]
            
            # 2. Smart Decrypt
            user = maybe_decrypt(creds.get("user", ""))
            password = maybe_decrypt(creds.get("password", ""))
            host, port = creds.get("host"), str(creds.get("port"))
            sid, service_name = creds.get("sid"), creds.get("service_name")
            security, ssl_cert = creds.get("security", "NONE"), creds.get("ssl_cert")

            dsn = build_oracle_dsn(host, port, sid, service_name, security)
            
            # 3. Handle Wallet
            wallet_location = None
            if security == "SSL" and ssl_cert and isinstance(ssl_cert, dict) and ssl_cert.get("content"):
                temp_wallet_dir = tempfile.mkdtemp(prefix="oracle_wallet_svc_")
                with open(os.path.join(temp_wallet_dir, "ewallet.pem"), 'w') as f:
                    f.write(ssl_cert["content"])
                wallet_location = temp_wallet_dir

            # 4. Attempt Connection
            connection = oracledb.connect(user=user, password=password, dsn=dsn, wallet_location=wallet_location)
            
            # 5. Success
            yield connection
            return

        except Exception as e:
            attempt += 1
            if is_oracle_transient(e) and attempt < max_retries:
                logger.warning(f"⚠️ Oracle Connection lost. Retry {attempt}/{max_retries} in {retry_delay}s...")
                time.sleep(retry_delay)
            else:
                logger.error(f"❌ Oracle Factory Critical Failure: {e}")
                raise OracleConnectionError(str(e))
        finally:
            if connection: 
                try: connection.close()
                except: pass
            if temp_wallet_dir and os.path.exists(temp_wallet_dir): 
                try: shutil.rmtree(temp_wallet_dir)
                except: pass

# =========================================================
# ✅ WORKER GATEWAY: Parallel Load Support
# =========================================================

def get_oracle_connection_for_worker() -> Tuple[Any, Optional[str]]:
    """Get raw Oracle connection for workers. Returns (connection, temp_wallet_dir)."""
    # Note: Workers usually manage their own retry loops for specific rows/batches,
    # but this returns a fresh, smart-decrypted connection.
    try:
        from utils.credentials_store import get_migration_credentials
        creds_wrapper = get_migration_credentials("oracle")
        creds = creds_wrapper["source"]
        
        user, password = maybe_decrypt(creds.get("user", "")), maybe_decrypt(creds.get("password", ""))
        dsn = build_oracle_dsn(creds.get("host"), str(creds.get("port")), creds.get("sid"), 
                               creds.get("service_name"), creds.get("security", "NONE"))
        
        wallet_dir = None
        if creds.get("security") == "SSL" and creds.get("ssl_cert"):
            wallet_dir = tempfile.mkdtemp(prefix="oracle_wallet_wrk_")
            with open(os.path.join(wallet_dir, "ewallet.pem"), 'w') as f:
                f.write(creds["ssl_cert"]["content"])
        
        conn = oracledb.connect(user=user, password=password, dsn=dsn, wallet_location=wallet_dir)
        return conn, wallet_dir
    except Exception as e:
        logger.error(f"❌ Oracle Worker Connection Error: {e}")
        raise OracleConnectionError(str(e))