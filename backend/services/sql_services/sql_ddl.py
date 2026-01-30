# services/sql_services/sql_ddl.py

import logging
import time
import re
from typing import Optional, Dict, List
from functools import wraps

logger = logging.getLogger(__name__)

# Import centralized connection utilities
from connections.sql_connection import get_mssql_connection

def retry_on_mssql_connection_error(max_retries: int = 3, base_delay: float = 1.0):
    """✅ ENHANCED: Comprehensive MSSQL retry decorator"""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exception: Exception = Exception("No attempts made")
            
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                    
                except Exception as e:
                    last_exception = e
                    error_str = str(e).upper()
                    
                    # ✅ COMPREHENSIVE: All MSSQL retryable errors
                    retryable_errors = [
                        'TIMEOUT', 'CONNECTION TIMEOUT', 'LOGIN TIMEOUT',
                        'CONNECTION REFUSED', 'CONNECTION RESET', 'CONNECTION LOST',
                        'NETWORK ERROR', 'NETWORK TIMEOUT', 'NETWORK UNREACHABLE',
                        'ERRNO 60', 'ERRNO 110', 'ERRNO 61', 'ERRNO 104',
                        'OPERATIONAL ERROR', 'DATABASE ERROR', 'INTERFACE ERROR',
                        '20009', '20017', '20047',  # Adaptive Server errors
                        '10054', '10060', '10061', '10065',  # Winsock errors
                        '2', '53', '121', '232',  # SQL Server error numbers
                        'DEADLOCK', 'LOCK TIMEOUT', 'TRANSACTION TIMEOUT',
                    ]
                    
                    is_retryable = any(error in error_str for error in retryable_errors)
                    
                    if is_retryable and attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt) + (attempt * 0.3)
                        logger.warning(
                            f"🔄 MSSQL connection attempt {attempt + 1}/{max_retries} failed: {e}. "
                            f"Retrying in {delay:.1f}s..."
                        )
                        time.sleep(delay)
                        continue
                    else:
                        if attempt == max_retries - 1:
                            logger.error(f"❌ MSSQL connection failed after {max_retries} attempts: {e}")
                        else:
                            logger.error(f"❌ Non-retryable MSSQL error: {e}")
                        raise
                        
            raise last_exception
            
        return wrapper
    return decorator

# Note: get_mssql_connection() is now imported from connections.sql_connection
# It's a context manager, so use: with get_mssql_connection() as conn:

def detect_sql_server_version(conn) -> str:
    """✅ Detect SQL Server version for compatibility"""
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT @@VERSION")
        version_string = cursor.fetchone()[0]
        cursor.close()
        
        if 'SQL Server 2005' in version_string:
            return '2005'
        elif 'SQL Server 2008' in version_string:
            return '2008'
        elif any(year in version_string for year in ['2012', '2014', '2016', '2017', '2019', '2022']):
            for year in ['2022', '2019', '2017', '2016', '2014', '2012']:
                if year in version_string:
                    return year
        return 'modern'
    except:
        return 'unknown'

def is_mssql_lob_column_enhanced(data_type: str, max_length) -> bool:
    """✅ ENHANCED: Perfect LOB detection matching size estimation logic"""
    data_type_upper = data_type.upper()
    
    # Direct LOB types
    if data_type_upper in ('TEXT', 'NTEXT', 'IMAGE'):
        return True
    
    # MAX types - multiple detection methods
    if data_type_upper in ('VARCHAR', 'NVARCHAR', 'VARBINARY'):
        # Method 1: Standard -1 (MAX indicator)
        if max_length == -1:
            return True
        # Method 2: Large values > 8000 (same as size estimation)
        if isinstance(max_length, int) and max_length > 8000:
            return True
        # Method 3: Very large values indicating MAX  
        if isinstance(max_length, int) and max_length >= 2147483647:
            return True
    
    return False

def get_table_columns_compatible(conn, schema: str, table: str) -> List[Dict]:
    """✅ BULLETPROOF: Get columns without ORDINAL_POSITION issues"""
    cursor = conn.cursor()
    
    try:
        # ✅ METHOD 1: Try with sys.columns (most reliable)
        cursor.execute(f"""
            SELECT 
                c.name as COLUMN_NAME,
                t.name as DATA_TYPE,
                c.max_length as CHARACTER_MAXIMUM_LENGTH,
                c.precision as NUMERIC_PRECISION,
                c.scale as NUMERIC_SCALE,
                CASE WHEN c.is_nullable = 1 THEN 'YES' ELSE 'NO' END as IS_NULLABLE,
                dc.definition as COLUMN_DEFAULT,
                c.column_id as COLUMN_ORDER,
                c.is_identity,
                c.is_computed
            FROM sys.columns c
            INNER JOIN sys.types t ON c.user_type_id = t.user_type_id
            INNER JOIN sys.tables tb ON c.object_id = tb.object_id
            INNER JOIN sys.schemas s ON tb.schema_id = s.schema_id
            LEFT JOIN sys.default_constraints dc ON c.default_object_id = dc.object_id
            WHERE s.name = '{schema}' AND tb.name = '{table}'
            ORDER BY c.column_id
        """)
        
        columns = cursor.fetchall()
        if columns:
            logger.debug(f"✅ Got {len(columns)} columns using sys.columns method")
            return [
                {
                    'COLUMN_NAME': row[0],
                    'DATA_TYPE': row[1],
                    'CHARACTER_MAXIMUM_LENGTH': row[2],  # ✅ FIXED: Preserve -1 for MAX detection
                    'NUMERIC_PRECISION': row[3],
                    'NUMERIC_SCALE': row[4], 
                    'IS_NULLABLE': row[5],
                    'COLUMN_DEFAULT': row[6],
                    'COLUMN_ORDER': row[7],
                    'IS_IDENTITY': row[8],
                    'IS_COMPUTED': row[9]
                }
                for row in columns
            ]
            
    except Exception as e:
        logger.debug(f"sys.columns method failed: {e}")
    
    try:
        # ✅ METHOD 2: Fallback to INFORMATION_SCHEMA (without ORDINAL_POSITION)
        cursor.execute(f"""
            SELECT 
                c.COLUMN_NAME,
                c.DATA_TYPE,
                c.CHARACTER_MAXIMUM_LENGTH,
                c.NUMERIC_PRECISION,
                c.NUMERIC_SCALE,
                c.IS_NULLABLE,
                c.COLUMN_DEFAULT
            FROM INFORMATION_SCHEMA.COLUMNS c
            WHERE c.TABLE_SCHEMA = '{schema}' AND c.TABLE_NAME = '{table}'
            ORDER BY c.COLUMN_NAME
        """)
        
        columns = cursor.fetchall()
        if columns:
            logger.debug(f"✅ Got {len(columns)} columns using INFORMATION_SCHEMA method")
            
            # Get additional info separately
            identity_columns = []
            computed_columns = []
            
            try:
                cursor.execute(f"""
                    SELECT c.name
                    FROM sys.columns c
                    INNER JOIN sys.tables t ON c.object_id = t.object_id
                    INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
                    WHERE s.name = '{schema}' AND t.name = '{table}' AND c.is_identity = 1
                """)
                identity_columns = [row[0] for row in cursor.fetchall()]
                
                cursor.execute(f"""
                    SELECT c.name
                    FROM sys.columns c
                    INNER JOIN sys.tables t ON c.object_id = t.object_id
                    INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
                    WHERE s.name = '{schema}' AND t.name = '{table}' AND c.is_computed = 1
                """)
                computed_columns = [row[0] for row in cursor.fetchall()]
            except:
                pass
            
            return [
                {
                    'COLUMN_NAME': row[0],
                    'DATA_TYPE': row[1],
                    'CHARACTER_MAXIMUM_LENGTH': row[2],  # ✅ FIXED: Preserve -1 for MAX detection
                    'NUMERIC_PRECISION': row[3],
                    'NUMERIC_SCALE': row[4],
                    'IS_NULLABLE': row[5],
                    'COLUMN_DEFAULT': row[6],
                    'COLUMN_ORDER': idx + 1,
                    'IS_IDENTITY': row[0] in identity_columns,
                    'IS_COMPUTED': row[0] in computed_columns
                }
                for idx, row in enumerate(columns)
            ]
            
    except Exception as e:
        logger.debug(f"INFORMATION_SCHEMA method failed: {e}")
    
    try:
        # ✅ METHOD 3: Basic fallback using sp_help
        cursor.execute(f"EXEC sp_help '{schema}.{table}'")
        
        # Skip to column information (usually the second result set)
        cursor.nextset()  # Skip table info
        columns_data = cursor.fetchall()
        
        if columns_data:
            logger.debug(f"✅ Got {len(columns_data)} columns using sp_help method")
            return [
                {
                    'COLUMN_NAME': row[0],
                    'DATA_TYPE': row[1],
                    'CHARACTER_MAXIMUM_LENGTH': None,
                    'NUMERIC_PRECISION': None,
                    'NUMERIC_SCALE': None,
                    'IS_NULLABLE': 'YES',
                    'COLUMN_DEFAULT': None,
                    'COLUMN_ORDER': idx + 1,
                    'IS_IDENTITY': False,
                    'IS_COMPUTED': False
                }
                for idx, row in enumerate(columns_data)
            ]
    except Exception as e:
        logger.debug(f"sp_help method failed: {e}")
    
    raise Exception(f"All methods failed to get columns for {schema}.{table}")

@retry_on_mssql_connection_error(max_retries=3, base_delay=1.0)
def fetch_mssql_table_ddl_with_metadata(schema: str, table: str) -> Optional[Dict]:
    """✅ BULLETPROOF: MSSQL table DDL extraction with FIXED LOB detection"""
    try:
        logger.debug(f"🔍 Fetching MSSQL table {schema}.{table}")
        
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            
            sql_version = detect_sql_server_version(conn)
            logger.debug(f"📋 SQL Server version: {sql_version}")

            # ✅ VALIDATE: Table existence
            cursor.execute(f"""
                SELECT COUNT(*)
                FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_SCHEMA = '{schema}' AND TABLE_NAME = '{table}'
            """)
            
            table_exists = cursor.fetchone()[0]
            if not table_exists:
                logger.warning(f"⚠️ MSSQL table {schema}.{table} does not exist")
                return None

            # ✅ GET: Column information using compatible method
            try:
                columns_info = get_table_columns_compatible(conn, schema, table)
            except Exception as e:
                logger.error(f"❌ Failed to get column information: {e}")
                raise

            if not columns_info:
                logger.warning(f"⚠️ No columns found for MSSQL table {schema}.{table}")
                return None

            # ✅ DEBUG: Log all column information
            logger.info(f"🔍 COLUMN DEBUG for {schema}.{table}:")
            for col_info in columns_info:
                col_name = col_info['COLUMN_NAME']
                data_type = col_info['DATA_TYPE'].upper()
                max_length = col_info.get('CHARACTER_MAXIMUM_LENGTH')
                
                logger.info(f"   • {col_name}: {data_type}, max_length={max_length} (type: {type(max_length)})")
                
                if data_type.upper() == 'VARBINARY':
                    logger.info(f"   🔍 VARBINARY column found: max_length={max_length}")

            # ✅ BUILD: DDL with FIXED LOB detection
            column_definitions = []
            date_columns = 0
            lob_columns = 0
            identity_columns = 0
            
            for col_info in columns_info:
                col_name = col_info['COLUMN_NAME']
                data_type = col_info['DATA_TYPE'].upper()
                max_length = col_info.get('CHARACTER_MAXIMUM_LENGTH')
                precision = col_info.get('NUMERIC_PRECISION')
                scale = col_info.get('NUMERIC_SCALE')
                is_nullable = col_info['IS_NULLABLE']
                default = col_info.get('COLUMN_DEFAULT')
                is_identity = col_info.get('IS_IDENTITY', False)
                is_computed = col_info.get('IS_COMPUTED', False)
                
                # ✅ FIXED: Enhanced LOB detection
                is_lob = is_mssql_lob_column_enhanced(data_type, max_length)
                if is_lob:
                    lob_columns += 1
                    logger.info(f"🔍 LOB DETECTED: {col_name} ({data_type}, max_length={max_length})")
                
                # Count date columns
                if data_type in ('DATE', 'DATETIME', 'DATETIME2', 'TIME', 'DATETIMEOFFSET', 'SMALLDATETIME', 'TIMESTAMP'):
                    date_columns += 1
                    
                if is_identity:
                    identity_columns += 1
                
                # Skip computed columns
                if is_computed:
                    continue
                
                # ✅ BUILD: Column definition with PROPER CASE HANDLING
                col_def = f"[{col_name}] {data_type}"  # Use original case from database
                
                # Add length/precision specifications
                if data_type in ("VARCHAR", "NVARCHAR", "CHAR", "NCHAR", "BINARY", "VARBINARY"):
                    if max_length == -1:
                        col_def += "(MAX)"
                    elif max_length and max_length > 0:
                        col_def += f"({max_length})"
                elif data_type in ("DECIMAL", "NUMERIC"):
                    if precision and scale is not None and scale >= 0:
                        col_def += f"({precision},{scale})"
                    elif precision and precision > 0:
                        col_def += f"({precision})"
                elif data_type in ("DATETIME2", "TIME", "DATETIMEOFFSET"):
                    if scale is not None and scale >= 0:
                        col_def += f"({scale})"
                elif data_type == "FLOAT":
                    if precision and precision != 53:  # 53 is default for FLOAT
                        col_def += f"({precision})"
                
                # Add IDENTITY
                if is_identity:
                    col_def += " IDENTITY(1,1)"
                
                # Add NULL/NOT NULL
                if is_nullable == "NO":
                    col_def += " NOT NULL"
                
                # Add DEFAULT
                if default and not is_identity:
                    clean_default = str(default).strip()
                    if clean_default.startswith('((') and clean_default.endswith('))'):
                        clean_default = clean_default[2:-2]
                    elif clean_default.startswith('(') and clean_default.endswith(')'):
                        clean_default = clean_default[1:-1]
                    
                    col_def += f" DEFAULT {clean_default}"
                
                column_definitions.append(col_def)

            # ✅ BUILD: CREATE TABLE statement (NO CONSTRAINTS per your requirement)
            ddl_lines = [f"CREATE TABLE [{schema}].[{table}] ("]
            
            # Add column definitions
            for i, col_def in enumerate(column_definitions):
                if i < len(column_definitions) - 1:
                    ddl_lines.append(f"    {col_def},")
                else:
                    ddl_lines.append(f"    {col_def}")
            
            ddl_lines.append(")")
            ddl_content = "\n".join(ddl_lines)

            # ✅ METADATA: Comprehensive information
            metadata = {
                "ddl": ddl_content,
                "schema": schema,
                "table_name": table,
                "table_type": "BASE TABLE",
                "ddl_length": len(ddl_content),
                "column_count": len(column_definitions),
                "date_columns": date_columns,
                "lob_columns": lob_columns,
                "identity_columns": identity_columns,
                "primary_key_columns": [],  # Per your no constraints requirement
                "estimated_rows": 0,
                "sql_server_version": sql_version,
                "extraction_method": "enhanced_compatible_multi_fallback"
            }

            logger.info(f"✅ MSSQL DDL extracted: {len(ddl_content)} chars, {len(column_definitions)} columns ({lob_columns} LOBs)")
            return metadata

    except Exception as e:
        logger.error(f"❌ MSSQL DDL extraction failed for {schema}.{table}: {e}")
        raise

def fetch_mssql_table_ddl(schema: str, table: str) -> Optional[str]:
    """✅ MAIN: Fetch MSSQL table DDL"""
    try:
        result = fetch_mssql_table_ddl_with_metadata(schema, table)
        if result:
            logger.info(f"✅ MSSQL table DDL: {table} ({result['column_count']} columns, {result['lob_columns']} LOBs)")
            return result['ddl']
        return None
    except Exception as e:
        logger.error(f"❌ Failed to fetch MSSQL table DDL for {schema}.{table}: {e}")
        raise

@retry_on_mssql_connection_error(max_retries=3, base_delay=1.0)
def fetch_mssql_view_ddl(schema: str, view: str) -> Optional[str]:
    """✅ BULLETPROOF: Enhanced view DDL extraction"""
    try:
        logger.debug(f"🔍 Fetching MSSQL view {schema}.{view}")
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute(f"""
                SELECT m.definition
                FROM sys.sql_modules m
                INNER JOIN sys.views v ON m.object_id = v.object_id
                INNER JOIN sys.schemas s ON v.schema_id = s.schema_id
                WHERE v.name = '{view}' AND s.name = '{schema}'
            """)
            
            row = cursor.fetchone()
            if not row or not row[0]:
                logger.warning(f"⚠️ No DDL found for MSSQL view {schema}.{view}")
                return None
            
            raw_definition = row[0].strip()
            
            # ✅ CLEAN: Ensure proper schema reference
            if raw_definition.upper().startswith('CREATE VIEW'):
                ddl = raw_definition
                ddl = re.sub(
                    r'CREATE\s+VIEW\s+(?:\[?[^\].\s]+\]?\.)?(\[?[^\].\s]+\]?)',
                    f'CREATE VIEW [{schema}].[{view}]',
                    ddl,
                    flags=re.IGNORECASE
                )
            else:
                ddl = f"CREATE VIEW [{schema}].[{view}] AS\n{raw_definition}"
            
            logger.debug(f"✅ MSSQL view DDL extracted: {len(ddl)} characters")
            return ddl
        
    except Exception as e:
        logger.error(f"❌ MSSQL view DDL extraction failed for {schema}.{view}: {e}")
        raise


import struct

def get_mssql_sequence_metadata(schema: str, sequence: str):
    """
    Lightweight helper to check existence in sys.sequences and return core metadata.

    Returns:
      None if sequence does not exist in sys.sequences,
      or dict with keys:
        start_value, increment, min_value, max_value, is_cycling, cache_size, data_type
    """
    def decode_sequence_value(value):
        if isinstance(value, bytes):
            try:
                return struct.unpack('<Q', value)[0]
            except Exception as decode_error:
                logger.warning(f"Failed to decode sequence value bytes: {decode_error}")
                return value
        return value

    try:
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"""
            SELECT 
                s.start_value, s.increment, s.minimum_value, s.maximum_value,
                s.is_cycling, s.cache_size, t.name as data_type
            FROM sys.sequences s
            INNER JOIN sys.schemas sc ON s.schema_id = sc.schema_id
            INNER JOIN sys.types t ON s.user_type_id = t.user_type_id
            WHERE s.name = '{sequence}' AND sc.name = '{schema}'
        """)
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "start_value": decode_sequence_value(row[0]),
                "increment": decode_sequence_value(row[1]),
                "min_value": decode_sequence_value(row[2]),
                "max_value": decode_sequence_value(row[3]),
                "is_cycling": bool(row[4]),
                "cache_size": int(row[5]) if row[5] is not None else None,
                "data_type": row[6],
            }
    except Exception as e:
        logger.error(f"Failed to get MSSQL sequence metadata for {schema}.{sequence}: {e}")
        return None



@retry_on_mssql_connection_error(max_retries=3, base_delay=1.0)
def fetch_mssql_sequence_ddl(schema: str, sequence: str) -> Optional[str]:
    def decode_sequence_value(value):
        if isinstance(value, bytes):
            try:
                return struct.unpack('<Q', value)[0]
            except Exception as decode_error:
                logger.warning(f"Failed to decode sequence value bytes: {decode_error}")
                return value
        return value

    try:
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"""
            SELECT 
                s.start_value, s.increment, s.minimum_value, s.maximum_value,
                s.is_cycling, s.cache_size, t.name as data_type
            FROM sys.sequences s
            INNER JOIN sys.schemas sc ON s.schema_id = sc.schema_id
            INNER JOIN sys.types t ON s.user_type_id = t.user_type_id
            WHERE s.name = '{sequence}' AND sc.name = '{schema}'
        """)
            row = cursor.fetchone()
            if not row:
                # IMPORTANT: signal "no system sequence" without raising
                logger.warning(f"MSSQL sequence {schema}.{sequence} does not exist in sys.sequences")
                return ""

            start_value = decode_sequence_value(row[0])
            increment = decode_sequence_value(row[1])
            min_value = decode_sequence_value(row[2])
            max_value = decode_sequence_value(row[3])
            is_cycling = row[4]
            cache_size = row[5]
            data_type = row[6]

            ddl_parts = [f"CREATE SEQUENCE [{schema}].[{sequence}]"]
            if data_type and data_type.upper() != 'BIGINT':
                ddl_parts.append(f"AS {data_type.upper()}")
            ddl_parts += [
                f"START WITH {start_value}",
                f"INCREMENT BY {increment}",
                f"MINVALUE {min_value}",
                f"MAXVALUE {max_value}",
                "CYCLE" if is_cycling else "NO CYCLE",
                f"CACHE {cache_size}" if cache_size and cache_size > 1 else "NO CACHE"
            ]
            ddl = "\n    ".join(ddl_parts) + ";"
            return ddl
    except Exception as e:
        logger.error(f"❌ Failed to fetch MSSQL sequence DDL for {schema}.{sequence}: {e}")
        raise


@retry_on_mssql_connection_error(max_retries=3, base_delay=1.0)
def fetch_mssql_index_ddl(schema: str, index: str) -> Optional[str]:
    """✅ BULLETPROOF: Enhanced MSSQL index DDL extraction"""
    try:
        logger.debug(f"🔍 Fetching MSSQL index {schema}.{index}")
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute(f"""
                SELECT
                    i.name as index_name,
                    i.is_unique,
                    i.type_desc,
                    t.name AS table_name,
                    c.name AS column_name,
                    ic.is_included_column,
                    ic.key_ordinal,
                    ic.is_descending_key,
                    i.is_primary_key,
                    i.is_unique_constraint
                FROM sys.indexes i
                INNER JOIN sys.index_columns ic ON i.object_id = ic.object_id AND i.index_id = ic.index_id
                INNER JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
                INNER JOIN sys.tables t ON i.object_id = t.object_id
                INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
                WHERE i.name = '{index}' AND s.name = '{schema}'
                ORDER BY ic.key_ordinal, ic.column_id
            """)
            
            rows = cursor.fetchall()
            if not rows:
                logger.warning(f"⚠️ MSSQL index {schema}.{index} does not exist")
                return None

            # ✅ PARSE: Index properties
            first_row = rows[0]
            index_name = first_row[0]
            is_unique = first_row[1]
            type_desc = first_row[2]
            table_name = first_row[3]
            is_primary_key = first_row[8]
            is_unique_constraint = first_row[9]
            
            # Skip constraint indexes (per your no constraints requirement)
            if is_primary_key or is_unique_constraint:
                logger.debug(f"⚠️ Skipping constraint index {index_name}")
                return None
            
            # ✅ PARSE: Key and included columns
            key_columns = []
            included_columns = []
            
            for row in rows:
                col_name = row[4]
                is_included = row[5]
                is_descending = row[7]
                
                if is_included:
                    included_columns.append(col_name)
                else:
                    if is_descending:
                        key_columns.append(f"[{col_name}] DESC")
                    else:
                        key_columns.append(f"[{col_name}] ASC")
            
            # ✅ BUILD: CREATE INDEX statement
            create_part = "CREATE"
            if is_unique:
                create_part += " UNIQUE"
            
            if type_desc == "NONCLUSTERED":
                create_part += " NONCLUSTERED INDEX"
            elif type_desc == "CLUSTERED":
                create_part += " CLUSTERED INDEX"
            else:
                create_part += " INDEX"
            
            ddl_parts = [
                f"{create_part} [{index_name}]",
                f"ON [{schema}].[{table_name}]",
                f"({', '.join(key_columns)})"
            ]
            
            if included_columns:
                ddl_parts.append(f"INCLUDE ({', '.join([f'[{col}]' for col in included_columns])})")
            
            ddl = "\n    ".join(ddl_parts) + ";"
            
            logger.debug(f"✅ MSSQL index DDL extracted: {index_name}")
            return ddl
        
    except Exception as e:
        logger.error(f"❌ MSSQL index DDL extraction failed for {schema}.{index}: {e}")
        raise

@retry_on_mssql_connection_error(max_retries=3, base_delay=1.0)
def fetch_mssql_trigger_ddl(schema: str, trigger: str, table_name: Optional[str] = None) -> Optional[str]:
    """✅ BULLETPROOF: Enhanced MSSQL trigger DDL extraction"""
    try:
        logger.debug(f"🔍 Fetching MSSQL trigger {schema}.{trigger}")
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            
            if table_name:
                cursor.execute(f"""
                    SELECT
                        t.name as trigger_name,
                        m.definition,
                        tb.name as table_name,
                        s.name as schema_name
                    FROM sys.triggers t
                    INNER JOIN sys.sql_modules m ON t.object_id = m.object_id
                    INNER JOIN sys.tables tb ON t.parent_id = tb.object_id
                    INNER JOIN sys.schemas s ON tb.schema_id = s.schema_id
                    WHERE t.name = '{trigger}' AND s.name = '{schema}' AND tb.name = '{table_name}'
                """)
            else:
                cursor.execute(f"""
                    SELECT
                        t.name as trigger_name,
                        m.definition,
                        tb.name as table_name,
                        s.name as schema_name
                    FROM sys.triggers t
                    INNER JOIN sys.sql_modules m ON t.object_id = m.object_id
                    INNER JOIN sys.tables tb ON t.parent_id = tb.object_id
                    INNER JOIN sys.schemas s ON tb.schema_id = s.schema_id
                    WHERE t.name = '{trigger}' AND s.name = '{schema}'
                """)
            
            row = cursor.fetchone()
            if not row or not row[1]:
                logger.warning(f"⚠️ MSSQL trigger {schema}.{trigger} does not exist")
                return None
            
            (trigger_name, definition, parent_table, trigger_schema) = row
            raw_definition = definition.strip()
            
            # ✅ PROCESS: Complete trigger definition
            if raw_definition.upper().startswith('CREATE TRIGGER'):
                ddl = raw_definition
            else:
                ddl = f"-- Trigger definition for [{trigger_schema}].[{trigger_name}]\n{raw_definition}"
            
            logger.debug(f"✅ MSSQL trigger DDL extracted: {trigger_name}")
            return ddl
        
    except Exception as e:
        logger.error(f"❌ MSSQL trigger DDL extraction failed for {schema}.{trigger}: {e}")
        raise

@retry_on_mssql_connection_error(max_retries=3, base_delay=1.0)
def fetch_mssql_procedure_ddl(schema: str, procedure: str) -> Optional[str]:
    """✅ ENHANCED: MSSQL stored procedure DDL extraction"""
    try:
        logger.debug(f"🔍 Fetching MSSQL procedure {schema}.{procedure}")
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute(f"""
                SELECT
                    p.name as procedure_name,
                    m.definition,
                    s.name as schema_name
                FROM sys.procedures p
                INNER JOIN sys.sql_modules m ON p.object_id = m.object_id
                INNER JOIN sys.schemas s ON p.schema_id = s.schema_id
                WHERE p.name = '{procedure}' AND s.name = '{schema}'
            """)
            
            row = cursor.fetchone()
            if not row or not row[1]:
                logger.warning(f"⚠️ MSSQL procedure {schema}.{procedure} does not exist")
                return None
            
            (proc_name, definition, proc_schema) = row
            raw_definition = definition.strip()
            
            if raw_definition.upper().startswith('CREATE PROCEDURE'):
                ddl = raw_definition
            else:
                ddl = f"CREATE PROCEDURE [{proc_schema}].[{proc_name}] AS\n{raw_definition}"
            
            logger.debug(f"✅ MSSQL procedure DDL extracted: {proc_name}")
            return ddl
        
    except Exception as e:
        logger.error(f"❌ MSSQL procedure DDL extraction failed for {schema}.{procedure}: {e}")
        raise

def fetch_multiple_mssql_ddls(schema: str, tables: List[str]) -> Dict[str, Optional[str]]:
    """✅ ENHANCED: Efficient batch DDL extraction"""
    results = {}
    
    logger.info(f"🚀 Batch DDL extraction: {len(tables)} MSSQL tables from {schema}")
    
    for i, table in enumerate(tables, 1):
        try:
            ddl = fetch_mssql_table_ddl(schema, table)
            results[table] = ddl
            
            if i % 5 == 0:
                logger.info(f"📋 Progress: {i}/{len(tables)} tables processed")
                
        except Exception as e:
            logger.error(f"❌ Failed to extract DDL for {table}: {e}")
            results[table] = None
    
    successful = len([r for r in results.values() if r])
    logger.info(f"✅ Batch DDL extraction completed: {successful}/{len(tables)} successful")
    
    return results

def get_mssql_database_objects(schema: str) -> Dict[str, List[str]]:
    """✅ Get all database objects in schema"""
    try:
        logger.debug(f"🔍 Getting all MSSQL objects in schema {schema}")
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute(f"""
                SELECT
                    o.type_desc,
                    o.name,
                    CASE
                        WHEN o.type IN ('U') THEN 'TABLE'
                        WHEN o.type IN ('V') THEN 'VIEW'
                        WHEN o.type IN ('P') THEN 'PROCEDURE'
                        WHEN o.type IN ('FN', 'IF', 'TF', 'FS', 'FT') THEN 'FUNCTION'
                        WHEN o.type IN ('TR') THEN 'TRIGGER'
                        WHEN o.type IN ('SQ') THEN 'SEQUENCE'
                        ELSE 'OTHER'
                    END as object_category
                FROM sys.objects o
                INNER JOIN sys.schemas s ON o.schema_id = s.schema_id
                WHERE s.name = '{schema}'
                  AND o.type NOT IN ('IT', 'S', 'PK', 'F', 'C', 'D', 'UQ')
                ORDER BY object_category, o.name
            """)
            
            rows = cursor.fetchall()
            
            objects = {
                'TABLES': [],
                'VIEWS': [],
                'PROCEDURES': [],
                'FUNCTIONS': [],
                'TRIGGERS': [],
                'SEQUENCES': [],
                'OTHER': []
            }
            
            for row in rows:
                type_desc, name, category = row
                objects[category + 'S'].append(name)
            
            total_objects = sum(len(obj_list) for obj_list in objects.values())
            logger.info(f"✅ Found {total_objects} objects in {schema}")
            
            return objects
        
    except Exception as e:
        logger.error(f"❌ Failed to get MSSQL database objects: {e}")
        return {}
