# services/db2_services/schema_creation.py
"""
✅ ABSOLUTE ZERO: DB2 Schema Management with Centralized Connections
All functions use get_db2_connection() context manager for automatic:
- Credential retrieval from CouchDB
- Credential decryption
- SSL certificate handling
- Connection cleanup
"""

import ibm_db
import threading
import logging
from typing import Optional
from connections.db2_connection import get_db2_connection

logger = logging.getLogger(__name__)
_metadata_cache = {}
_cache_lock = threading.Lock()

def check_schema_exists(creds: dict, schema_name: str) -> bool:
    """
    ✅ ABSOLUTE ZERO: Check if a schema exists in DB2.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        schema_name: Schema name to check
        
    Returns:
        True if schema exists, False otherwise
        
    Raises:
        RuntimeError: If connection or query fails
    """
    try:
        logger.debug(f"🔍 Checking if schema '{schema_name.upper()}' exists in DB2")
        
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            # Query system catalog for schema existence
            sql = """
            SELECT COUNT(*) 
            FROM SYSCAT.SCHEMATA 
            WHERE SCHEMANAME = ?
            """
            
            stmt = ibm_db.prepare(conn, sql)
            ibm_db.bind_param(stmt, 1, schema_name.upper())
            ibm_db.execute(stmt)
            
            result = ibm_db.fetch_tuple(stmt)
            count = int(result[0]) if result and result[0] is not None else 0
            
            exists = count > 0
            logger.debug(f"✅ Schema '{schema_name.upper()}' exists: {exists}")
            return exists
            
    except Exception as e:
        error_msg = str(e)
        logger.error(f"❌ Error checking schema existence '{schema_name}': {error_msg}")
        
        # Provide helpful diagnostics for common connection errors
        if "SQL30081N" in error_msg or "communication error" in error_msg.lower():
            logger.error(f"🔌 DB2 Connection Failed - Check network connectivity")
            if "61" in error_msg:
                logger.error(f"   ⚠️  Error Code 61 = Connection Refused")
                logger.error(f"   Possible causes:")
                logger.error(f"      1. DB2 server is not running")
                logger.error(f"      2. DB2 is not listening on the configured port")
                logger.error(f"      3. Firewall blocking connection")
                logger.error(f"      4. Wrong host/port configuration")
        
        raise RuntimeError(f"Failed to check schema existence: {e}")

def create_db2_schema(creds: dict, schema_name: str) -> None:
    """
    ✅ ABSOLUTE ZERO: Create a schema in DB2.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        schema_name: Schema name to create
        
    Raises:
        RuntimeError: If schema creation fails
    """
    try:
        logger.info(f"🏗️ Creating schema '{schema_name.upper()}' in DB2")
        
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            # Create schema with proper authorization
            create_schema_sql = f"CREATE SCHEMA {schema_name.upper()}"
            
            stmt = ibm_db.exec_immediate(conn, create_schema_sql)
            if not stmt:
                error_msg = ibm_db.conn_errormsg(conn) or "Unknown error creating schema"
                raise RuntimeError(f"Schema creation failed: {error_msg}")
            
            logger.info(f"✅ Schema '{schema_name.upper()}' created successfully in DB2")
        
    except Exception as e:
        error_str = str(e).upper()
        
        # Check if schema already exists (some DB2 versions throw error instead of warning)
        if any(code in error_str for code in ['SQL0601N', 'ALREADY EXISTS', 'DUPLICATE']):
            logger.warning(f"⚠️ Schema '{schema_name.upper()}' already exists (concurrent creation)")
            return
        else:
            logger.error(f"❌ Error creating schema '{schema_name.upper()}': {e}")
            raise RuntimeError(f"Failed to create schema '{schema_name}': {e}")

def ensure_schema_exists(creds: dict, schema_name: str) -> dict:
    """
    ✅ ABSOLUTE ZERO: Ensure schema exists, create if needed, return status info.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        schema_name: Schema name to ensure exists
        
    Returns:
        Dictionary with schema status information
        
    Raises:
        RuntimeError: If schema operations fail
    """
    try:
        schema_name_upper = schema_name.upper()
        
        # Check if schema exists
        if check_schema_exists(creds, schema_name_upper):
            logger.info(f"✅ Schema '{schema_name_upper}' already exists")
            return {
                "schema_name": schema_name_upper,
                "existed": True,
                "created": False,
                "status": "exists"
            }
        else:
            # Schema doesn't exist, create it
            logger.info(f"🏗️ Schema '{schema_name_upper}' does not exist, creating...")
            create_db2_schema(creds, schema_name_upper)
            
            # Verify creation
            if check_schema_exists(creds, schema_name_upper):
                logger.info(f"✅ Schema '{schema_name_upper}' created and verified")
                return {
                    "schema_name": schema_name_upper,
                    "existed": False,
                    "created": True,
                    "status": "created"
                }
            else:
                raise RuntimeError(f"Schema creation verification failed for '{schema_name_upper}'")
                
    except Exception as e:
        logger.error(f"❌ Schema operation failed for '{schema_name}': {e}")
        raise

def get_table_column_info_cached(creds: dict, schema: str, table: str):
    """
    ✅ ABSOLUTE ZERO: Fetch table columns from DB2 with caching.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        schema: Schema name
        table: Table name
        
    Returns:
        List of column information dictionaries
        
    Raises:
        Exception: If query fails
    """
    cache_key = f"{schema.upper()}.{table.upper()}"
    with _cache_lock:
        if cache_key in _metadata_cache:
            return _metadata_cache[cache_key]

    try:
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            sql = """
            SELECT COLNAME, TYPENAME, LENGTH, SCALE, NULLS
            FROM SYSCAT.COLUMNS
            WHERE TABSCHEMA = ? AND TABNAME = ?
            ORDER BY COLNO
            """
            
            stmt = ibm_db.prepare(conn, sql)
            ibm_db.bind_param(stmt, 1, schema.upper())
            ibm_db.bind_param(stmt, 2, table.upper())
            ibm_db.execute(stmt)
            
            columns = []
            while row := ibm_db.fetch_assoc(stmt):
                columns.append({
                    'column_name': row['COLNAME'],
                    'data_type': row['TYPENAME'],
                    'length': row['LENGTH'],
                    'scale': row['SCALE'],
                    'nullable': row['NULLS']
                })

            with _cache_lock:
                _metadata_cache[cache_key] = columns
            return columns

    except Exception as e:
        logger.error(f"❌ Error fetching table columns for {schema}.{table}: {e}")
        raise

def check_sequence_exists(creds: dict, schema_name: str, sequence_name: str) -> bool:
    """
    ✅ ABSOLUTE ZERO: Check if a sequence exists in a given schema in DB2.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        schema_name: Schema name
        sequence_name: Sequence name to check
        
    Returns:
        True if sequence exists, False otherwise
        
    Raises:
        RuntimeError: If connection or query fails
    """
    try:
        seq_schema = schema_name.upper()
        seq_name = sequence_name.upper()

        logger.debug(f"🔍 Checking if sequence '{seq_schema}.{seq_name}' exists in DB2")

        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            sql = """
            SELECT COUNT(*)
              FROM SYSCAT.SEQUENCES
             WHERE SEQSCHEMA = ? AND SEQNAME = ?
            """

            stmt = ibm_db.prepare(conn, sql)
            ibm_db.bind_param(stmt, 1, seq_schema)
            ibm_db.bind_param(stmt, 2, seq_name)
            ibm_db.execute(stmt)

            result = ibm_db.fetch_tuple(stmt)
            count = int(result[0]) if result and result[0] is not None else 0
            exists = count > 0
            logger.debug(f"✅ Sequence '{seq_schema}.{seq_name}' exists: {exists}")
            return exists

    except Exception as e:
        logger.error(f"❌ Error checking sequence existence '{schema_name}.{sequence_name}': {e}")
        raise RuntimeError(f"Failed to check sequence existence: {e}")

def create_maxseq_sequence(creds: dict, schema_name: str) -> None:
    """
    ✅ ABSOLUTE ZERO: Create MAXSEQ sequence in the given schema in DB2.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        schema_name: Schema name where sequence will be created
        
    Raises:
        RuntimeError: If sequence creation fails
    """
    try:
        seq_schema = schema_name.upper()
        seq_name = "MAXSEQ"
        logger.info(f"🏗️ Creating sequence '{seq_schema}.{seq_name}' in DB2")

        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            create_seq_sql = f"CREATE SEQUENCE {seq_schema}.{seq_name} START WITH 5000000 CACHE 1000"

            stmt = ibm_db.exec_immediate(conn, create_seq_sql)
            if not stmt:
                error_msg = ibm_db.conn_errormsg(conn) or "Unknown error creating sequence"
                raise RuntimeError(f"Sequence creation failed: {error_msg}")

            logger.info(f"✅ Sequence '{seq_schema}.{seq_name}' created successfully in DB2")

    except Exception as e:
        error_str = str(e).upper()
        if any(code in error_str for code in ['SQL0601N', 'ALREADY EXISTS', 'DUPLICATE']):
            logger.warning(f"⚠️ Sequence '{schema_name.upper()}.MAXSEQ' already exists (concurrent creation)")
            return
        logger.error(f"❌ Error creating sequence '{schema_name.upper()}.MAXSEQ': {e}")
        raise RuntimeError(f"Failed to create sequence '{schema_name}.MAXSEQ': {e}")

def ensure_schema_and_maxseq(creds: dict, schema_name: str) -> dict:
    """
    ✅ ABSOLUTE ZERO: Ensure target schema exists AND has MAXSEQ sequence.
    Uses centralized connection factory for automatic credential handling.
    
    - If schema exists: ensure MAXSEQ exists (create if missing).
    - If schema does not exist: create schema and then MAXSEQ.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        schema_name: Schema name to ensure exists with MAXSEQ
        
    Returns:
        Dictionary with schema and sequence status information
        
    Raises:
        RuntimeError: If operations fail
    """
    schema_upper = schema_name.upper()

    # Ensure schema exists (reuse existing helper)
    schema_status = ensure_schema_exists(creds, schema_upper)

    # Now ensure MAXSEQ exists in this schema
    if check_sequence_exists(creds, schema_upper, "MAXSEQ"):
        logger.info(f"✅ Sequence '{schema_upper}.MAXSEQ' already exists")
        seq_status = {"existed": True, "created": False, "status": "exists"}
    else:
        logger.info(f"🏗️ Sequence '{schema_upper}.MAXSEQ' does not exist, creating...")
        create_maxseq_sequence(creds, schema_upper)
        if not check_sequence_exists(creds, schema_upper, "MAXSEQ"):
            raise RuntimeError(f"Sequence creation verification failed for '{schema_upper}.MAXSEQ'")
        seq_status = {"existed": False, "created": True, "status": "created"}

    return {
        "schema": schema_status,
        "maxseq": seq_status,
        "schema_name": schema_upper,
        "sequence_name": "MAXSEQ",
    }

# Made with Bob
