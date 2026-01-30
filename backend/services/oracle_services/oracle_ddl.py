# services/oracle_services/oracle_ddl.py

import oracledb
import logging
import time
import re
from typing import Optional, Dict, List
from functools import wraps
from connections.oracle_connection import get_oracle_connection

logger = logging.getLogger(__name__)

def retry_on_connection_error(max_retries: int = 3, base_delay: float = 1.0):
    """✅ ENHANCED: Comprehensive retry decorator for Oracle connections"""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                    
                except Exception as e:
                    last_exception = e
                    error_str = str(e).upper()
                    
                    # ✅ COMPREHENSIVE: All possible retryable Oracle errors
                    retryable_errors = [
                        'DPY-6005', 'DPY-6001', 'DPY-6003',  # Connection errors
                        'ERRNO 60', 'ERRNO 110', 'ERRNO 111', # Network timeouts
                        'CONNECTION REFUSED', 'CONNECTION RESET', 'CONNECTION LOST',
                        'NETWORK ERROR', 'NETWORK TIMEOUT',
                        'TNS-', 'ORA-00020', 'ORA-00018',  # TNS and session errors
                        'ORA-12170', 'ORA-12537', 'ORA-12541', 'ORA-12543', # TNS connection errors
                        'ORA-12545', 'ORA-12560', 'ORA-12571', 'ORA-12574', # More TNS errors
                        'ORA-03114', 'ORA-01012', 'ORA-01033', 'ORA-01034', # Instance errors
                        'ORA-28547', 'ORA-28000',  # Authentication timeout/account locked
                        'DPI-1080', 'DPI-1047',  # Oracle client errors
                    ]
                    
                    is_retryable = any(error in error_str for error in retryable_errors)
                    
                    if is_retryable and attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt) + (attempt * 0.5)
                        logger.warning(
                            f"🔄 Oracle connection attempt {attempt + 1}/{max_retries} failed: {e}. "
                            f"Retrying in {delay:.1f}s..."
                        )
                        time.sleep(delay)
                        continue
                    else:
                        if attempt == max_retries - 1:
                            logger.error(f"❌ Oracle connection failed after {max_retries} attempts: {e}")
                        else:
                            logger.error(f"❌ Non-retryable Oracle error: {e}")
                        raise
                        
            raise last_exception
            
        return wrapper
    return decorator

@retry_on_connection_error(max_retries=3, base_delay=1.5)
def fetch_ddl_with_metadata(schema: str, object_type: str, object_name: str) -> Optional[Dict[str, str]]:
    """✅ ENHANCED: Fetch DDL with comprehensive metadata extraction"""
    try:
        logger.debug(f"🔍 Fetching Oracle {object_type} {schema}.{object_name} with metadata")
        estimated_rows = 0  # Initialize for later use
        
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
            
            # ✅ VALIDATE: Object existence with detailed info
            if object_type.upper() == 'TABLE':
                cursor.execute("""
                    SELECT COUNT(*),
                           MAX(NUM_ROWS) as estimated_rows,
                           MAX(BLOCKS) as estimated_blocks,
                           MAX(LAST_ANALYZED) as last_analyzed
                    FROM ALL_TABLES
                    WHERE OWNER = :schema AND TABLE_NAME = :obj_name
                """, {"schema": schema.upper(), "obj_name": object_name.upper()})
                
                result = cursor.fetchone()
                if not result or result[0] == 0:
                    logger.warning(f"⚠️ Table {schema}.{object_name} does not exist")
                    return None
                    
                estimated_rows = result[1] or 0
                logger.debug(f"📊 Table stats: ~{estimated_rows:,} rows")
            else:
                cursor.execute("""
                    SELECT COUNT(*), MAX(STATUS), MAX(OBJECT_TYPE)
                    FROM ALL_OBJECTS
                    WHERE OWNER = :schema AND OBJECT_NAME = :obj_name AND OBJECT_TYPE = :obj_type
                """, {
                    "schema": schema.upper(),
                    "obj_name": object_name.upper(),
                    "obj_type": object_type.upper()
                })
                
                result = cursor.fetchone()
                if not result or result[0] == 0:
                    logger.warning(f"⚠️ {object_type} {schema}.{object_name} does not exist")
                    return None
                    
                status = result[1]
                logger.debug(f"📋 Object status: {status}")
            
            # ✅ EXTRACT: DDL using DBMS_METADATA with optimal settings
            cursor.execute("BEGIN DBMS_METADATA.SET_TRANSFORM_PARAM(DBMS_METADATA.SESSION_TRANSFORM, 'STORAGE', FALSE); END;")
            cursor.execute("BEGIN DBMS_METADATA.SET_TRANSFORM_PARAM(DBMS_METADATA.SESSION_TRANSFORM, 'TABLESPACE', FALSE); END;")
            cursor.execute("BEGIN DBMS_METADATA.SET_TRANSFORM_PARAM(DBMS_METADATA.SESSION_TRANSFORM, 'SEGMENT_ATTRIBUTES', FALSE); END;")
            cursor.execute("BEGIN DBMS_METADATA.SET_TRANSFORM_PARAM(DBMS_METADATA.SESSION_TRANSFORM, 'SQLTERMINATOR', TRUE); END;")
            
            cursor.execute("""
                SELECT DBMS_METADATA.GET_DDL(:obj_type, :obj_name, :schema) FROM DUAL
            """, {
                "obj_type": object_type.upper(),
                "obj_name": object_name.upper(),
                "schema": schema.upper()
            })
            
            row = cursor.fetchone()
            if not row or not row[0]:
                logger.warning(f"⚠️ No DDL found for {object_type} {schema}.{object_name}")
                return None
                
            # ✅ PROCESS: DDL content
            ddl_obj = row[0]
            if hasattr(ddl_obj, "read"):
                ddl_content = ddl_obj.read()
            else:
                ddl_content = str(ddl_obj)
            
            # ✅ CLEAN: DDL formatting
            ddl_content = ddl_content.strip()
            if ddl_content and not ddl_content.endswith(';'):
                ddl_content += ';'
        
            # ✅ METADATA: Extract additional information for tables
            metadata = {
                "ddl": ddl_content,
                "object_type": object_type.upper(),
                "schema": schema.upper(),
                "object_name": object_name.upper(),
                "ddl_length": len(ddl_content)
            }
            
            if object_type.upper() == 'TABLE':
                # Get column information
                cursor.execute("""
                SELECT COUNT(*) as column_count,
                       SUM(CASE WHEN DATA_TYPE IN ('DATE', 'TIMESTAMP', 'TIMESTAMP(6)', 
                                                   'TIMESTAMP WITH TIME ZONE', 
                                                   'TIMESTAMP WITH LOCAL TIME ZONE') THEN 1 ELSE 0 END) as date_columns,
                       SUM(CASE WHEN DATA_TYPE IN ('CLOB', 'NCLOB', 'BLOB', 'LONG', 'LONG RAW') THEN 1 ELSE 0 END) as lob_columns
                FROM ALL_TAB_COLUMNS 
                WHERE OWNER = :schema AND TABLE_NAME = :table_name
                """, {"schema": schema.upper(), "table_name": object_name.upper()})
                
                col_info = cursor.fetchone()
                if col_info:
                    metadata.update({
                        "column_count": col_info[0] or 0,
                        "date_columns": col_info[1] or 0,
                        "lob_columns": col_info[2] or 0,
                        "estimated_rows": estimated_rows
                    })
            
            logger.debug(f"✅ Oracle DDL extracted: {len(ddl_content)} chars, metadata: {len(metadata)} fields")
            return metadata
        
    except Exception as e:
        logger.error(f"❌ Oracle DDL extraction failed for {object_type} {schema}.{object_name}: {e}")
        raise

def extract_view_column_list_from_oracle_ddl(oracle_ddl: str) -> List[str]:
    """
    🎯 CRITICAL: Extract column list from Oracle view DDL for DB2 compatibility
    """
    try:
        if not oracle_ddl:
            return []
        
        ddl = oracle_ddl.strip()
        logger.debug(f"🔍 Extracting column list from Oracle DDL: {ddl[:200]}...")
        
        # Pattern 1: Standard Oracle view with quoted column names
        # "VIEWNAME" ("COL1", "COL2", "COL3") AS
        pattern1 = r'\"\w+\"\.\"\w+\"\s*\(([^)]+)\)\s+AS'
        match1 = re.search(pattern1, ddl, re.IGNORECASE)
        
        if match1:
            columns_section = match1.group(1)
            # Extract quoted column names
            columns = re.findall(r'\"([^\"]+)\"', columns_section)
            if columns:
                logger.debug(f"✅ Extracted column list (pattern1): {columns}")
                return columns
        
        # Pattern 2: Unquoted column names
        # VIEWNAME (COL1, COL2, COL3) AS  
        pattern2 = r'\b\w+\.\w+\s*\(([^)]+)\)\s+AS'
        match2 = re.search(pattern2, ddl, re.IGNORECASE)
        
        if match2:
            columns_section = match2.group(1)
            # Extract unquoted column names
            columns = [col.strip().strip('"') for col in columns_section.split(',')]
            columns = [col for col in columns if col]
            if columns:
                logger.debug(f"✅ Extracted column list (pattern2): {columns}")
                return columns
        
        # Pattern 3: Simple CREATE VIEW without schema
        pattern3 = r'CREATE\s+(?:OR\s+REPLACE\s+)?(?:FORCE\s+)?(?:EDITIONABLE\s+)?VIEW\s+\"?\w+\"?\s*\(([^)]+)\)\s+AS'
        match3 = re.search(pattern3, ddl, re.IGNORECASE | re.DOTALL)
        
        if match3:
            columns_section = match3.group(1)
            # Extract column names (quoted or unquoted)
            columns = []
            for col in re.split(r',\s*', columns_section):
                col_clean = col.strip().strip('"')
                if col_clean:
                    columns.append(col_clean)
            if columns:
                logger.debug(f"✅ Extracted column list (pattern3): {columns}")
                return columns
        
        logger.warning("⚠️ No column list found in Oracle view DDL")
        return []
        
    except Exception as e:
        logger.error(f"❌ Failed to extract column list from Oracle DDL: {e}")
        return []

def fetch_oracle_view_ddl_with_columns(creds: dict, schema: str, view: str) -> Optional[Dict]:
    """
    ✅ ENHANCED: Fetch view DDL with separated column list for DB2 compatibility
    """
    try:
        result = fetch_ddl_with_metadata(schema, 'VIEW', view)
        if not result:
            return None
        
        # 🎯 CRITICAL: Extract column list from Oracle DDL
        column_list = extract_view_column_list_from_oracle_ddl(result['ddl'])
        
        # Add column list to metadata
        result['column_list'] = column_list
        result['has_explicit_columns'] = bool(column_list)
        
        logger.info(f"✅ Oracle view DDL with columns: {view} ({len(column_list)} columns)")
        return result
        
    except Exception as e:
        logger.error(f"❌ Failed to fetch Oracle view DDL with columns for {schema}.{view}: {e}")
        raise

def fetch_oracle_table_ddl(creds: dict, schema: str, table: str) -> Optional[str]:
    """✅ ENHANCED: Fetch table DDL with validation"""
    try:
        result = fetch_ddl_with_metadata(schema, 'TABLE', table)
        if result:
            logger.info(f"✅ Oracle table DDL: {table} ({result['column_count']} columns, {result['lob_columns']} LOBs)")
            return result['ddl']
        return None
    except Exception as e:
        logger.error(f"❌ Failed to fetch Oracle table DDL for {schema}.{table}: {e}")
        raise

def fetch_oracle_sequence_ddl(creds: dict, schema: str, sequence: str) -> Optional[str]:
    """✅ ENHANCED: Fetch sequence DDL"""
    try:
        result = fetch_ddl_with_metadata(schema, 'SEQUENCE', sequence)
        return result['ddl'] if result else None
    except Exception as e:
        logger.error(f"❌ Failed to fetch Oracle sequence DDL for {schema}.{sequence}: {e}")
        raise

def fetch_oracle_view_ddl(creds: dict, schema: str, view: str) -> Optional[str]:
    """✅ ENHANCED: Fetch view DDL"""
    try:
        result = fetch_ddl_with_metadata(schema, 'VIEW', view)
        return result['ddl'] if result else None
    except Exception as e:
        logger.error(f"❌ Failed to fetch Oracle view DDL for {schema}.{view}: {e}")
        raise

def fetch_oracle_trigger_ddl(creds: dict, schema: str, trigger: str) -> Optional[str]:
    """✅ ENHANCED: Fetch trigger DDL"""
    try:
        result = fetch_ddl_with_metadata(schema, 'TRIGGER', trigger)
        return result['ddl'] if result else None
    except Exception as e:
        logger.error(f"❌ Failed to fetch Oracle trigger DDL for {schema}.{trigger}: {e}")
        raise

def fetch_oracle_index_ddl(creds: dict, schema: str, index: str) -> Optional[str]:
    """✅ ENHANCED: Fetch index DDL"""
    try:
        result = fetch_ddl_with_metadata(schema, 'INDEX', index)
        return result['ddl'] if result else None
    except Exception as e:
        logger.error(f"❌ Failed to fetch Oracle index DDL for {schema}.{index}: {e}")
        raise

def get_oracle_table_metadata(creds: dict, schema: str, table: str) -> Optional[Dict]:
    """✅ NEW: Get comprehensive table metadata"""
    try:
        result = fetch_ddl_with_metadata(schema, 'TABLE', table)
        return result
    except Exception as e:
        logger.error(f"❌ Failed to get Oracle table metadata for {schema}.{table}: {e}")
        return None

# ✅ BATCH: Batch DDL extraction for multiple tables
def fetch_multiple_oracle_ddls(creds: dict, schema: str, tables: List[str]) -> Dict[str, Optional[str]]:
    """✅ NEW: Efficient batch DDL extraction"""
    results = {}
    
    logger.info(f"🚀 Batch DDL extraction: {len(tables)} Oracle tables from {schema}")
    
    for i, table in enumerate(tables, 1):
        try:
            ddl = fetch_oracle_table_ddl(creds, schema, table)
            results[table] = ddl
            
            if i % 10 == 0:
                logger.info(f"📋 Progress: {i}/{len(tables)} tables processed")
                
        except Exception as e:
            logger.error(f"❌ Failed to extract DDL for {table}: {e}")
            results[table] = None
    
    successful = len([r for r in results.values() if r])
    logger.info(f"✅ Batch DDL extraction completed: {successful}/{len(tables)} successful")
    
    return results