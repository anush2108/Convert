# backend/connections/db2_connection.py
"""
✅ ABSOLUTE ZERO STANDARD - DB2 Connection Factory
Centralized, thread-safe DB2 connection management with SSL support.
Matches Oracle and MSSQL centralization patterns.
"""

import ibm_db
import queue
import threading
import logging
import time
import os
import tempfile
import concurrent.futures
from typing import Optional, Dict, Any, Tuple
from contextlib import contextmanager

logger = logging.getLogger(__name__)


class DB2ConnectionError(Exception):
    """Custom exception for DB2 connection errors"""
    pass


def build_db2_conn_str(
    host: str,
    port: int,
    username: str,
    password: str,
    database: str,
    security: Optional[str] = None,
    ssl_cert_path: Optional[str] = None,
    connect_timeout: int = 10,
    query_timeout: int = 600
) -> str:
    """
    ✅ THREAD-SAFE: Build DB2 connection string with SSL support.
    Uses SSLServerCertificate keyword instead of environment variables.
    
    Args:
        host: DB2 server hostname or IP
        port: DB2 port (standard: 50000, SSL: 50001)
        username: DB2 username
        password: DB2 password
        database: Database name
        security: Security mode ("SSL" for SSL connections)
        ssl_cert_path: Path to SSL certificate file (.arm format)
        connect_timeout: Connection timeout in seconds
        query_timeout: Query timeout in seconds
        
    Returns:
        Formatted DB2 connection string
        
    Raises:
        FileNotFoundError: If SSL is enabled but certificate file doesn't exist
    """
    conn_str = (
        f"DATABASE={database};HOSTNAME={host};PORT={port};PROTOCOL=TCPIP;"
        f"UID={username};PWD={password};CONNECTTIMEOUT={connect_timeout};"
        f"QUERYTIMEOUT={query_timeout};TCPKEEPALIVE=YES;"
    )
    
    # ✅ THREAD-SAFE SSL: Use SSLServerCertificate keyword (no environment variables)
    if security and security.upper() == "SSL":
        conn_str += "SECURITY=SSL;"
        
        if ssl_cert_path:
            # Validate certificate file exists
            abs_cert_path = os.path.abspath(ssl_cert_path)
            if not os.path.exists(abs_cert_path):
                error_msg = f"SSL certificate file not found: {abs_cert_path}"
                logger.error(f"❌ {error_msg}")
                raise FileNotFoundError(error_msg)
            
            # ✅ THREAD-SAFE: Use SSLServerCertificate keyword instead of environment
            conn_str += f"SSLServerCertificate={abs_cert_path};"
            logger.debug(f"✅ SSL enabled with certificate: {abs_cert_path}")
        else:
            logger.warning("⚠️ SSL enabled but no certificate path provided")
    
    return conn_str


def test_and_save_db2_connection(user_input: Dict[str, Any]) -> Dict[str, Any]:
    """
    ✅ ABSOLUTE ZERO: Test DB2 connection and save credentials to CouchDB on success.
    This is the centralized function for testing and saving DB2 connections.
    
    Args:
        user_input: Dictionary containing:
            - username: DB2 username (encrypted)
            - password: DB2 password (encrypted)
            - host: DB2 server hostname or IP
            - port: Port number as int
            - database: Database name
            - security: "NONE" or "SSL"
            - ssl_cert: Dictionary with 'filename' and 'content' (optional)
    
    Returns:
        Dictionary with status, message, and connection_id
    
    Raises:
        Exception: If connection fails or credentials cannot be saved
    """
    from utils.helper.decryption import decrypt_aes
    from utils.credentials_store import save_credentials
    
    connection = None
    temp_cert_file = None
    
    try:
        # ✅ CENTRALIZED DECRYPTION: Decrypt sensitive fields
        username = decrypt_aes(user_input.get("username", ""))
        password = decrypt_aes(user_input.get("password", ""))
        
        # Extract connection parameters
        host = user_input.get("host", "")
        port = int(user_input.get("port", 50000))
        database = user_input.get("database", "")
        security = user_input.get("security", "NONE")
        ssl_cert = user_input.get("ssl_cert")
        
        # Validate required fields
        if not username:
            raise ValueError("DB2 username is required")
        if not password:
            raise ValueError("DB2 password is required")
        if not host:
            raise ValueError("DB2 host is required")
        if not database:
            raise ValueError("DB2 database name is required")
        
        # ✅ TEMP FILE SAFETY: Handle SSL certificate with automatic cleanup
        ssl_cert_path = None
        if security == "SSL" and ssl_cert:
            if isinstance(ssl_cert, dict) and 'content' in ssl_cert:
                # Create temporary file for certificate
                temp_cert_file = tempfile.NamedTemporaryFile(
                    mode='w',
                    suffix='.arm',
                    delete=False,
                    prefix='db2_ssl_test_'
                )
                temp_cert_file.write(ssl_cert['content'])
                temp_cert_file.close()
                ssl_cert_path = temp_cert_file.name
                logger.info(f"📜 SSL certificate written to temp file: {ssl_cert_path}")
            elif isinstance(ssl_cert, str):
                ssl_cert_path = ssl_cert
        
        # Build connection string
        conn_str = build_db2_conn_str(
            host=host,
            port=port,
            username=username,
            password=password,
            database=database,
            security=security,
            ssl_cert_path=ssl_cert_path,
            connect_timeout=10
        )
        
        # Test connection
        logger.info("🔌 Testing DB2 connection...")
        connection = ibm_db.connect(conn_str, "", "")
        
        if not connection:
            raise DB2ConnectionError("Failed to establish DB2 connection")
        
        # Verify connection with simple query
        stmt = ibm_db.exec_immediate(connection, "SELECT 1 FROM SYSIBM.SYSDUMMY1")
        if not stmt:
            raise DB2ConnectionError("Connection established but query failed")
        
        logger.info("✅ DB2 connection test successful!")
        
        # ✅ SAVE TO COUCHDB: Prepare credentials for storage
        credentials_to_save = {
            "username": user_input.get("username"),  # Keep encrypted
            "password": user_input.get("password"),  # Keep encrypted
            "host": host,
            "port": port,
            "database": database,
            "security": security
        }
        
        # Save SSL certificate content if present
        if ssl_cert and isinstance(ssl_cert, dict):
            credentials_to_save["ssl_cert"] = ssl_cert
        
        # ✅ SAVE TO COUCHDB: Save credentials (source and target)
        # For DB2 target, we need to provide both source and target credentials
        # Since this is a target-only test, we'll use empty dict for source
        save_credentials(
            source="unknown",  # Source will be set when migration is configured
            target="db2",
            source_creds={},  # Empty for now, will be set during migration setup
            target_creds=credentials_to_save
        )
        
        return {
            "status": "success",
            "message": "DB2 connection successful and credentials saved",
            "connection_id": "db2_target"
        }
        
    except Exception as e:
        error_msg = str(e)
        logger.error(f"❌ DB2 connection test failed: {error_msg}")
        
        # Enhanced error messages
        if 'ssl' in error_msg.lower() or 'certificate' in error_msg.lower():
            error_msg = f"SSL/Certificate Error: {error_msg}"
        elif 'sql30081n' in error_msg.lower():
            error_msg = f"Network Error (check host/port): {error_msg}"
        elif 'timeout' in error_msg.lower():
            error_msg = f"Connection Timeout: {error_msg}"
        
        raise DB2ConnectionError(error_msg)
        
    finally:
        # ✅ CLEANUP: Close connection and remove temp certificate
        if connection:
            try:
                ibm_db.close(connection)
            except:
                pass
        
        if temp_cert_file and os.path.exists(temp_cert_file.name):
            try:
                os.unlink(temp_cert_file.name)
                logger.debug(f"🗑️ Cleaned up temp certificate: {temp_cert_file.name}")
            except Exception as e:
                logger.warning(f"⚠️ Could not delete temp certificate: {e}")


@contextmanager
def get_db2_connection():
    """
    ✅ ABSOLUTE ZERO: Standard context manager for DB2 connections.
    Reads credentials from CouchDB, handles SSL temp files, returns connection.
    
    Usage:
        with get_db2_connection() as conn:
            stmt = ibm_db.exec_immediate(conn, "SELECT * FROM table")
    
    Yields:
        DB2 connection object
    
    Raises:
        DB2ConnectionError: If connection fails
    """
    from utils.credentials_store import get_credentials
    from utils.helper.decryption import decrypt_aes
    
    connection = None
    temp_cert_file = None
    
    try:
        # ✅ READ FROM COUCHDB: Get stored credentials
        # Try multiple keys to find DB2 credentials
        creds_data = None
        for key in ["oracle_to_db2", "mssql_to_db2", "db2_target"]:
            creds_data = get_credentials(key)
            if creds_data and creds_data.get("target"):
                break
        
        if not creds_data or not creds_data.get("target"):
            raise DB2ConnectionError("No DB2 target credentials found in CouchDB")
        
        # Get target credentials (already decrypted by get_credentials)
        creds = creds_data["target"]
        
        # Extract credentials (already decrypted)
        username = creds.get("username", "")
        password = creds.get("password", "")
        
        # Extract connection parameters
        host = creds.get("host", "")
        port = int(creds.get("port", 50000))
        database = creds.get("database", "")
        security = creds.get("security", "NONE")
        ssl_cert = creds.get("ssl_cert")
        
        # ✅ TEMP FILE SAFETY: Handle SSL certificate
        ssl_cert_path = None
        if security == "SSL" and ssl_cert:
            if isinstance(ssl_cert, dict) and 'content' in ssl_cert:
                # Create temporary file for certificate
                temp_cert_file = tempfile.NamedTemporaryFile(
                    mode='w',
                    suffix='.arm',
                    delete=False,
                    prefix='db2_ssl_'
                )
                temp_cert_file.write(ssl_cert['content'])
                temp_cert_file.close()
                ssl_cert_path = temp_cert_file.name
                logger.debug(f"📜 SSL certificate written to temp file: {ssl_cert_path}")
        
        # Build connection string
        conn_str = build_db2_conn_str(
            host=host,
            port=port,
            username=username,
            password=password,
            database=database,
            security=security,
            ssl_cert_path=ssl_cert_path
        )
        
        # Create connection
        logger.debug("🔌 Connecting to DB2...")
        connection = ibm_db.connect(conn_str, "", "")
        
        if not connection:
            raise DB2ConnectionError("Failed to establish DB2 connection")
        
        logger.debug("✅ DB2 connection established")
        yield connection
        
    except Exception as e:
        logger.error(f"❌ DB2 connection failed: {e}")
        raise DB2ConnectionError(str(e))
        
    finally:
        # ✅ CLEANUP: Close connection and remove temp certificate
        if connection:
            try:
                ibm_db.close(connection)
                logger.debug("🔌 DB2 connection closed")
            except:
                pass
        
        if temp_cert_file and os.path.exists(temp_cert_file.name):
            try:
                os.unlink(temp_cert_file.name)
                logger.debug(f"🗑️ Cleaned up temp certificate: {temp_cert_file.name}")
            except Exception as e:
                logger.warning(f"⚠️ Could not delete temp certificate: {e}")


@contextmanager
def get_db2_worker_context():
    """
    ✅ SPECIALIZED: Context manager for Data Loader workers.
    Returns (conn, cert_path) so worker can manage its own performance-critical lifecycle.
    
    This is designed for high-performance data loading where the worker needs
    direct control over the certificate path for the duration of the load operation.
    
    Usage:
        with get_db2_worker_context() as (conn, cert_path):
            # Worker has full control over connection and cert lifecycle
            # cert_path will be None if no SSL, or path to temp .arm file
            perform_bulk_load(conn, cert_path)
    
    Yields:
        Tuple[connection, cert_path]: DB2 connection and SSL certificate path (or None)
    
    Raises:
        DB2ConnectionError: If connection fails
    """
    from utils.credentials_store import get_credentials
    from utils.helper.decryption import decrypt_aes
    
    connection = None
    temp_cert_file = None
    cert_path = None
    
    try:
        # ✅ READ FROM COUCHDB: Get stored credentials
        # Try multiple keys to find DB2 credentials
        creds_data = None
        for key in ["oracle_to_db2", "mssql_to_db2", "db2_target"]:
            creds_data = get_credentials(key)
            if creds_data and creds_data.get("target"):
                break
        
        if not creds_data or not creds_data.get("target"):
            raise DB2ConnectionError("No DB2 target credentials found in CouchDB")
        
        # Get target credentials (already decrypted by get_credentials)
        creds = creds_data["target"]
        
        # Extract credentials (already decrypted)
        username = creds.get("username", "")
        password = creds.get("password", "")
        
        # Extract connection parameters
        host = creds.get("host", "")
        port = int(creds.get("port", 50000))
        database = creds.get("database", "")
        security = creds.get("security", "NONE")
        ssl_cert = creds.get("ssl_cert")
        
        # ✅ TEMP FILE SAFETY: Handle SSL certificate (worker-managed)
        if security == "SSL" and ssl_cert:
            if isinstance(ssl_cert, dict) and 'content' in ssl_cert:
                # Create temporary file for certificate (worker will manage lifecycle)
                temp_cert_file = tempfile.NamedTemporaryFile(
                    mode='w',
                    suffix='.arm',
                    delete=False,
                    prefix='db2_worker_ssl_'
                )
                temp_cert_file.write(ssl_cert['content'])
                temp_cert_file.close()
                cert_path = temp_cert_file.name
                logger.debug(f"📜 Worker SSL certificate: {cert_path}")
        
        # Build connection string
        conn_str = build_db2_conn_str(
            host=host,
            port=port,
            username=username,
            password=password,
            database=database,
            security=security,
            ssl_cert_path=cert_path
        )
        
        # Create connection
        logger.debug("🔌 Worker connecting to DB2...")
        connection = ibm_db.connect(conn_str, "", "")
        
        if not connection:
            raise DB2ConnectionError("Failed to establish DB2 worker connection")
        
        logger.debug("✅ DB2 worker connection established")
        
        # ✅ RETURN BOTH: Connection and cert path for worker control
        yield (connection, cert_path)
        
    except Exception as e:
        logger.error(f"❌ DB2 worker connection failed: {e}")
        raise DB2ConnectionError(str(e))
        
    finally:
        # ✅ CLEANUP: Close connection and remove temp certificate
        if connection:
            try:
                ibm_db.close(connection)
                logger.debug("🔌 DB2 worker connection closed")
            except:
                pass
        
        if cert_path and os.path.exists(cert_path):
            try:
                os.unlink(cert_path)
                logger.debug(f"🗑️ Cleaned up worker certificate: {cert_path}")
            except Exception as e:
                logger.warning(f"⚠️ Could not delete worker certificate: {e}")


# ============================================================================
# HIGH-PERFORMANCE CONNECTION POOL
# ============================================================================

class DB2ConnectionPool:
    """
    ✅ OPTIMIZED: High-performance, thread-safe DB2 connection pool.
    Uses thread-safe SSL connection string building (no environment variables).
    """

    def __init__(self, connection_config: Dict[str, Any], pool_size: int = 32,
                 max_retries: int = 5, lazy_init: bool = False):
        self.connection_config = connection_config
        self.pool_size = pool_size
        self.max_retries = max_retries
        self.lazy_init = lazy_init
        
        # Thread-safe queue for connections
        self.pool = queue.Queue(maxsize=pool_size)
        self.lock = threading.Lock()
        
        self.created_connections = 0
        self.active_connections = 0
        
        # ✅ THREAD-SAFE: Build connection string once (no environment variables)
        self.connection_string = self._build_connection_string()
        self.temp_cert_path = None  # Store temp cert path for pool lifecycle

        # Statistics
        self.total_requests = 0
        self.total_timeouts = 0
        self.total_errors = 0

        if not lazy_init:
            self._initialize_pool()
        else:
            logger.info(f"📦 Lazy pool created (Size: {pool_size}) - will initialize on first use")

    def _build_connection_string(self) -> str:
        """
        ✅ THREAD-SAFE: Build connection string for pool with SSL support.
        Uses SSLServerCertificate keyword instead of environment variables.
        """
        # Extract credentials (may already be decrypted)
        username = self.connection_config.get('username', '')
        password = self.connection_config.get('password', '')
        
        # Decrypt if they appear to be encrypted (base64-like strings)
        if username and len(username) > 20 and '=' in username:
            from utils.helper.decryption import decrypt_aes
            try:
                username = decrypt_aes(username)
            except:
                pass  # Already decrypted
        
        if password and len(password) > 20 and '=' in password:
            from utils.helper.decryption import decrypt_aes
            try:
                password = decrypt_aes(password)
            except:
                pass  # Already decrypted
        
        # Handle SSL certificate content if present
        ssl_cert_path = None
        if self.connection_config.get('ssl_cert'):
            ssl_cert = self.connection_config['ssl_cert']
            if isinstance(ssl_cert, dict) and 'content' in ssl_cert:
                # ✅ TEMP FILE SAFETY: Create temp file for pool lifecycle
                temp_cert_file = tempfile.NamedTemporaryFile(
                    mode='w',
                    suffix='.arm',
                    delete=False,
                    prefix='db2_pool_ssl_'
                )
                temp_cert_file.write(ssl_cert['content'])
                temp_cert_file.close()
                ssl_cert_path = temp_cert_file.name
                self.temp_cert_path = ssl_cert_path  # Store for cleanup
                logger.debug(f"📜 Pool SSL certificate: {ssl_cert_path}")
            else:
                ssl_cert_path = self.connection_config.get('ssl_cert_path')
        else:
            ssl_cert_path = self.connection_config.get('ssl_cert_path')
        
        return build_db2_conn_str(
            host=self.connection_config['host'],
            port=self.connection_config['port'],
            username=username,
            password=password,
            database=self.connection_config['database'],
            security=self.connection_config.get('security'),
            ssl_cert_path=ssl_cert_path,
            connect_timeout=5,
            query_timeout=300
        )

    def _create_connection(self) -> Optional[Any]:
        """Create a new DB2 connection with optimizations."""
        try:
            conn = ibm_db.connect(self.connection_string, "", "")
            if conn:
                try:
                    # Optimize for speed - set autocommit
                    ibm_db.autocommit(conn, ibm_db.SQL_AUTOCOMMIT_ON)
                except Exception as e:
                    logger.debug(f"Could not set autocommit: {e}")
                return conn
            return None
        except Exception as e:
            logger.error(f"Failed to create DB2 connection: {e}")
            return None

    def _initialize_pool(self):
        """Initialize connection pool in parallel."""
        logger.info(f"🔄 Initializing DB2 connection pool (Target Size: {self.pool_size})")

        successful_connections = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, self.pool_size)) as executor:
            futures = [executor.submit(self._create_connection) for _ in range(self.pool_size)]
            for i, future in enumerate(futures, 1):
                try:
                    conn = future.result()
                    if conn:
                        self.pool.put(conn)
                        self.created_connections += 1
                        successful_connections += 1
                        if i % 5 == 0:
                            logger.debug(f"✅ Created connection {i}/{self.pool_size}")
                    else:
                        logger.error(f"❌ Failed to create connection {i}/{self.pool_size}")
                except Exception as e:
                    logger.error(f"❌ Connection creation exception: {e}")

        if successful_connections == 0:
            raise Exception("❌ Failed to create ANY connections in pool")

        self.active_connections = successful_connections
        logger.info(f"✅ DB2 pool initialized: {successful_connections}/{self.pool_size} active")

    def get_connection(self, timeout: int = 30) -> Any:
        """Get connection from pool with smart retry logic."""
        if self.lazy_init and self.created_connections == 0:
            with self.lock:
                if self.created_connections == 0:
                    logger.info("🔄 Lazy initializing pool on first request...")
                    self._initialize_pool()
                    self.lazy_init = False

        with self.lock:
            self.total_requests += 1

        for attempt in range(self.max_retries):
            try:
                wait_time = timeout if attempt == 0 else 2.0
                conn = self.pool.get(timeout=wait_time)
                
                if self._test_connection(conn):
                    return conn
                else:
                    logger.warning(f"⚠️ Dead connection detected, replacing (attempt {attempt + 1})")
                    try:
                        ibm_db.close(conn)
                    except:
                        pass
                    
                    new_conn = self._create_connection()
                    if new_conn:
                        return new_conn
                        
            except queue.Empty:
                with self.lock:
                    self.total_timeouts += 1
                
                if attempt > 0:
                    logger.warning(f"⚠️ Pool timeout, attempt {attempt + 1}/{self.max_retries}")
                
                if attempt < self.max_retries - 1:
                    time.sleep(0.5)

        # Emergency connection
        logger.warning("⚠️ Pool exhausted, creating EMERGENCY connection")
        emergency_conn = self._create_connection()
        if emergency_conn:
            return emergency_conn

        with self.lock:
            self.total_errors += 1
        raise Exception("❌ Unable to get DB2 connection from pool")

    def _test_connection(self, conn: Any) -> bool:
        """Check if connection is alive."""
        try:
            stmt = ibm_db.exec_immediate(conn, "SELECT 1 FROM SYSIBM.SYSDUMMY1")
            return stmt is not False
        except:
            return False

    def return_connection(self, conn: Any):
        """Return connection to pool."""
        if not conn:
            return

        try:
            if self._test_connection(conn):
                try:
                    self.pool.put_nowait(conn)
                except queue.Full:
                    logger.debug("🗑️ Pool full, closing excess connection")
                    try:
                        ibm_db.close(conn)
                    except:
                        pass
            else:
                logger.debug("🔄 Returned connection was dead, replacing...")
                try:
                    ibm_db.close(conn)
                except:
                    pass
                
                replacement = self._create_connection()
                if replacement:
                    try:
                        self.pool.put_nowait(replacement)
                    except queue.Full:
                        try:
                            ibm_db.close(replacement)
                        except:
                            pass
                        
        except Exception as e:
            logger.error(f"❌ Error returning connection: {e}")
            try:
                ibm_db.close(conn)
            except:
                pass

    @contextmanager
    def get_connection_context(self, timeout: int = 30):
        """Context manager for automatic connection handling."""
        conn = None
        try:
            conn = self.get_connection(timeout)
            yield conn
        finally:
            if conn:
                self.return_connection(conn)

    def get_stats(self) -> Dict[str, Any]:
        """Return pool usage statistics."""
        with self.lock:
            return {
                "pool_size": self.pool_size,
                "active_connections": self.active_connections,
                "available_connections": self.pool.qsize(),
                "total_requests": self.total_requests,
                "total_timeouts": self.total_timeouts,
                "total_errors": self.total_errors,
                "success_rate": ((self.total_requests - self.total_errors) / self.total_requests * 100)
                if self.total_requests > 0 else 100.0,
                "lazy_init": self.lazy_init
            }

    def close_all(self):
        """Close all pool connections gracefully."""
        logger.info("🔄 Closing all connections in pool")
        closed_count = 0
        
        while not self.pool.empty():
            try:
                conn = self.pool.get_nowait()
                try:
                    ibm_db.close(conn)
                    closed_count += 1
                except:
                    pass
            except queue.Empty:
                break
        
        # ✅ CLEANUP: Remove temp certificate if exists
        if self.temp_cert_path and os.path.exists(self.temp_cert_path):
            try:
                os.unlink(self.temp_cert_path)
                logger.debug(f"🗑️ Cleaned up pool certificate: {self.temp_cert_path}")
            except Exception as e:
                logger.warning(f"⚠️ Could not delete pool certificate: {e}")
                
        with self.lock:
            self.active_connections = 0
        logger.info(f"✅ Closed {closed_count} connections")


# ============================================================================
# GLOBAL SINGLETON POOL
# ============================================================================

_global_pool = None
_pool_lock = threading.Lock()


def get_global_pool(connection_config: Dict[str, Any], pool_size: int = 32) -> DB2ConnectionPool:
    """Get or create global lazy pool."""
    global _global_pool
    with _pool_lock:
        if _global_pool is None:
            target_size = max(pool_size, 32)
            logger.info(f"🔄 Creating global DB2 connection pool (Size: {target_size})")
            _global_pool = DB2ConnectionPool(connection_config, target_size, lazy_init=True)
        return _global_pool


def close_global_pool():
    """Close global pool."""
    global _global_pool
    with _pool_lock:
        if _global_pool:
            _global_pool.close_all()
            _global_pool = None


def get_pooled_connection(creds: Dict[str, Any], timeout: int = 30) -> Any:
    """Shortcut to get connection from global pool."""
    pool = get_global_pool(creds, pool_size=32)
    return pool.get_connection(timeout)


def return_pooled_connection(conn: Any, creds: Dict[str, Any]):
    """Shortcut to return connection to global pool."""
    global _global_pool
    if _global_pool:
        _global_pool.return_connection(conn)
    else:
        try:
            ibm_db.close(conn)
        except:
            pass

# Made with Bob
