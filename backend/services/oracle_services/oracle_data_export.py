# services/oracle_services/oracle_data_export.py

import logging
import io
from typing import Iterator, Dict, Any, Optional
from connections.oracle_connection import get_oracle_connection, OracleConnectionError

logger = logging.getLogger(__name__)

# ✅ NEW: Function for True Success Verification
def fetch_oracle_row_count(schema: str, table_name: str) -> int:
    """Fetch exact row count from Oracle table using centralized connection"""
    try:
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
            
            # Use quoted identifiers for Oracle safety
            query = f'SELECT COUNT(*) FROM "{schema.upper()}"."{table_name.upper()}"'
            
            cursor.execute(query)
            count = cursor.fetchone()[0]
            
            return int(count)
            
    except OracleConnectionError as e:
        logger.error(f"❌ Failed to fetch row count for {schema}.{table_name}: {e}")
        raise
    except Exception as e:
        logger.error(f"❌ Failed to fetch row count for {schema}.{table_name}: {e}")
        raise

class OracleDataWithMetadata:
    """
    ✅ ENHANCED: Data container with LOB streaming support
    """
    def __init__(self, data: list, columns: list, date_columns: set, lob_columns: dict = None, table_info: dict = None):
        self.data = data
        self.columns = columns
        self.date_columns = date_columns
        self.lob_columns = lob_columns or {}  # {column_name: 'CLOB'|'BLOB'|'NCLOB'}
        self.table_info = table_info or {}
    
    def __iter__(self):
        return iter(self.data)
    
    def __len__(self):
        return len(self.data)


def detect_lob_columns_sql_based(schema: str, table: str) -> dict:
    """
    ✅ REFACTORED: Detect LOB columns using SQL metadata query with centralized connection
    """
    lob_columns = {}
    
    try:
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
            
            # ✅ DIRECT SQL: Query Oracle system tables
            cursor.execute("""
                SELECT COLUMN_NAME, DATA_TYPE
                FROM ALL_TAB_COLUMNS
                WHERE OWNER = UPPER(:1) 
                AND TABLE_NAME = UPPER(:2)
                AND DATA_TYPE IN ('CLOB', 'NCLOB', 'BLOB', 'LONG', 'LONG RAW', 'BFILE')
                ORDER BY COLUMN_ID
            """, (schema, table))
            
            for row in cursor.fetchall():
                col_name = row[0]
                data_type = row[1]
                lob_columns[col_name] = data_type
                logger.info(f"✅ [SQL LOB DETECT] Found: {col_name} ({data_type})")
            
            logger.info(f"✅ [SQL LOB DETECT] Found {len(lob_columns)} LOB columns via SQL")
            
    except OracleConnectionError as e:
        logger.error(f"❌ [SQL LOB DETECT] Connection failed: {e}")
    except Exception as e:
        logger.error(f"❌ [SQL LOB DETECT] Failed: {e}")
    
    return lob_columns


def detect_lob_columns(cursor, schema: str = None, table: str = None) -> dict:
    """
    ✅ FIXED: Properly detect LOB columns from Oracle cursor description with multiple methods
    """
    import oracledb
    
    lob_columns = {}
    
    # ✅ ENHANCED: Oracle type mapping with proper detection
    oracle_lob_type_mapping = {
        'CLOB': 'CLOB',
        'NCLOB': 'NCLOB', 
        'BLOB': 'BLOB',
        'LONG': 'LONG',
        'LONG RAW': 'LONG RAW',
        'BFILE': 'BFILE'
    }
    
    logger.info(f"🔍 [LOB DETECT] Analyzing {len(cursor.description)} columns for LOB types...")
    
    for i, desc in enumerate(cursor.description):
        col_name = desc[0]
        type_code = desc[1]
        
        # ✅ CRITICAL FIX: Multiple detection methods
        type_name = None
        
        # Method 1: Check if type has name attribute
        if hasattr(type_code, 'name'):
            type_name = type_code.name.upper()
            logger.debug(f"🔍 [LOB DETECT] Column {col_name}: type.name = {type_name}")
            
        # Method 2: Check type code directly (Oracle type constants)
        elif hasattr(type_code, '__name__'):
            type_name = type_code.__name__.upper()
            logger.debug(f"🔍 [LOB DETECT] Column {col_name}: type.__name__ = {type_name}")
            
        # Method 3: Check against oracledb constants
        try:
            if type_code == oracledb.DB_TYPE_CLOB:
                type_name = 'CLOB'
            elif type_code == oracledb.DB_TYPE_NCLOB:
                type_name = 'NCLOB'
            elif type_code == oracledb.DB_TYPE_BLOB:
                type_name = 'BLOB'
            elif type_code == oracledb.DB_TYPE_LONG:
                type_name = 'LONG'
            elif type_code == oracledb.DB_TYPE_LONG_RAW:
                type_name = 'LONG RAW'
            elif type_code == oracledb.DB_TYPE_BFILE:
                type_name = 'BFILE'
            
            if type_name:
                logger.debug(f"🔍 [LOB DETECT] Column {col_name}: Oracle constant = {type_name}")
                
        except (AttributeError, NameError) as e:
            logger.debug(f"⚠️ [LOB DETECT] Oracle constants not available: {e}")
        
        # Method 4: String representation check (fallback)
        if not type_name:
            type_str = str(type_code).upper()
            for lob_keyword in ['CLOB', 'NCLOB', 'BLOB', 'LONG']:
                if lob_keyword in type_str:
                    type_name = lob_keyword
                    logger.debug(f"🔍 [LOB DETECT] Column {col_name}: string match = {type_name}")
                    break
        
        # ✅ REGISTER LOB COLUMN
        if type_name and type_name in oracle_lob_type_mapping:
            lob_columns[col_name] = oracle_lob_type_mapping[type_name]
            logger.info(f"✅ [LOB DETECT] Found LOB column: {col_name} ({type_name})")
        else:
            logger.debug(f"🔍 [LOB DETECT] Column {col_name}: not a LOB (type: {type_code})")
    
    logger.info(f"✅ [LOB DETECT] Cursor detection complete: {len(lob_columns)} LOB columns found")
    
    # ✅ FALLBACK: If no LOBs detected via cursor, try SQL-based detection
    if not lob_columns and schema and table:
        logger.warning("⚠️ Cursor-based LOB detection found 0 LOBs, trying SQL-based detection...")
        lob_columns = detect_lob_columns_sql_based(schema, table)
    
    if lob_columns:
        logger.info(f"📂 [LOB DETECT] Final LOB columns: {list(lob_columns.keys())}")
    else:
        logger.warning("⚠️ [LOB DETECT] No LOB columns detected by any method")
    
    return lob_columns


def process_oracle_lob_value_enhanced(value: Any, column_name: str, lob_type: str, cursor_connection=None) -> Any:
    """✅ ENHANCED: Process Oracle LOB values with proper state preservation"""
    logger.debug(f"🔍 [ORACLE LOB] {column_name}: Processing {lob_type}, type: {type(value)}")
    
    if value is None:
        logger.debug(f"✅ [ORACLE LOB] {column_name}: TRUE_NULL → NULL")
        return None
    
    try:
        processed_content = None
        
        if lob_type in ['CLOB', 'NCLOB', 'LONG']:
            # Text LOB processing
            if hasattr(value, 'read'):
                try:
                    # ✅ CRITICAL FIX: Proper Oracle LOB reading
                    logger.debug(f"🔍 [ORACLE LOB] {column_name}: Reading LOB object...")
                    raw_content = value.read()
                    logger.debug(f"🔍 [ORACLE LOB] {column_name}: Read complete, type: {type(raw_content)}, length: {len(raw_content) if raw_content is not None else 'None'}")
                    
                    if raw_content is None:
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: LOB read returned None → NULL")
                        return None
                    elif isinstance(raw_content, bytes):
                        if len(raw_content) == 0:
                            logger.debug(f"✅ [ORACLE LOB] {column_name}: EMPTY_CLOB (0 bytes) → Empty String")
                            return ""  # ✅ EMPTY_CLOB becomes empty string
                        else:
                            processed_content = raw_content.decode('utf-8', errors='replace')
                            logger.debug(f"✅ [ORACLE LOB] {column_name}: CLOB with data ({len(processed_content)} chars)")
                            return processed_content
                    elif isinstance(raw_content, str):
                        if len(raw_content) == 0:
                            logger.debug(f"✅ [ORACLE LOB] {column_name}: EMPTY_CLOB (0 chars) → Empty String")
                            return ""  # ✅ EMPTY_CLOB becomes empty string
                        else:
                            logger.debug(f"✅ [ORACLE LOB] {column_name}: CLOB with data ({len(raw_content)} chars)")
                            return raw_content
                    else:
                        # Fallback for unknown types
                        processed_content = str(raw_content)
                        logger.debug(f"⚠️ [ORACLE LOB] {column_name}: Unknown type fallback → {len(processed_content)} chars")
                        return processed_content
                        
                except Exception as read_error:
                    logger.error(f"❌ [ORACLE LOB] {column_name}: Read failed: {read_error}")
                    logger.error(f"❌ [ORACLE LOB] {column_name}: LOB object type: {type(value)}")
                    
                    # ✅ ENHANCED FALLBACK: Try alternative approaches
                    try:
                        # Try direct string conversion
                        fallback_content = str(value)
                        if fallback_content and len(fallback_content) > 0:
                            logger.warning(f"⚠️ [ORACLE LOB] {column_name}: Using fallback string conversion")
                            return fallback_content
                        else:
                            logger.warning(f"⚠️ [ORACLE LOB] {column_name}: Fallback empty → Empty String")
                            return ""
                    except Exception:
                        logger.error(f"❌ [ORACLE LOB] {column_name}: All fallbacks failed → NULL")
                        return None
            else:
                # Direct value (not a LOB object)
                if isinstance(value, (str, bytes)):
                    if len(value) == 0:
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: Direct empty value → Empty String")
                        return ""
                    else:
                        processed_content = value.decode('utf-8', errors='replace') if isinstance(value, bytes) else value
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: Direct value ({len(processed_content)} chars)")
                        return processed_content
                else:
                    processed_content = str(value) if value else ""
                    logger.debug(f"✅ [ORACLE LOB] {column_name}: Converted to string ({len(processed_content)} chars)")
                    return processed_content
                
        elif lob_type in ['BLOB', 'LONG RAW', 'RAW', 'BFILE']:
            # Binary LOB processing
            if hasattr(value, 'read'):
                try:
                    logger.debug(f"🔍 [ORACLE LOB] {column_name}: Reading BLOB object...")
                    raw_content = value.read()
                    logger.debug(f"🔍 [ORACLE LOB] {column_name}: BLOB read complete, type: {type(raw_content)}, length: {len(raw_content) if raw_content is not None else 'None'}")
                    
                    if raw_content is None:
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: BLOB read returned None → NULL")
                        return None
                    elif len(raw_content) == 0:
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: EMPTY_BLOB → Empty Bytes")
                        return b""  # ✅ EMPTY_BLOB becomes empty bytes
                    else:
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: BLOB with data ({len(raw_content)} bytes)")
                        return raw_content
                        
                except Exception as read_error:
                    logger.error(f"❌ [ORACLE LOB] {column_name}: BLOB read failed: {read_error}")
                    
                    # ✅ ENHANCED FALLBACK for BLOB
                    try:
                        if hasattr(value, '__len__') and len(value) == 0:
                            logger.warning(f"⚠️ [ORACLE LOB] {column_name}: BLOB fallback empty → Empty Bytes")
                            return b""
                        else:
                            logger.error(f"❌ [ORACLE LOB] {column_name}: BLOB fallback failed → NULL")
                            return None
                    except Exception:
                        logger.error(f"❌ [ORACLE LOB] {column_name}: All BLOB fallbacks failed → NULL")
                        return None
            else:
                # Direct BLOB value
                if isinstance(value, bytes):
                    if len(value) == 0:
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: Direct empty BLOB → Empty Bytes")
                        return b""
                    else:
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: Direct BLOB ({len(value)} bytes)")
                        return value
                else:
                    # Convert to bytes
                    try:
                        processed_content = bytes(str(value), 'utf-8') if value else b""
                        logger.debug(f"✅ [ORACLE LOB] {column_name}: Converted to bytes ({len(processed_content)} bytes)")
                        return processed_content
                    except Exception:
                        logger.error(f"❌ [ORACLE LOB] {column_name}: Bytes conversion failed → NULL")
                        return None
        
        return value  # Fallback for unknown LOB types
        
    except Exception as e:
        logger.error(f"❌ [ORACLE LOB] {column_name}: Critical processing error: {e}")
        logger.error(f"❌ [ORACLE LOB] {column_name}: Value type: {type(value)}")
        return None


def fetch_oracle_table_data(schema: str, table: str, batch_size: int = 1000) -> Iterator[OracleDataWithMetadata]:
    """
    ✅ REFACTORED: Oracle data export using centralized connection with FIXED LOB processing
    """
    total_rows = 0
    
    try:
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
            cursor.arraysize = batch_size
            
            # Use quoted identifiers
            query = f'SELECT * FROM "{schema.upper()}"."{table.upper()}"'
            logger.info(f"🚀 Fetching Oracle table {schema.upper()}.{table.upper()}...")
            
            cursor.execute(query)
            
            # Get metadata
            columns = [desc[0] for desc in cursor.description]
            
            # ✅ ENHANCED: Try multiple LOB detection methods with fallback
            lob_columns = detect_lob_columns(cursor, schema, table)
            
            logger.info(f"📊 Table {table}: {len(columns)} columns, {len(lob_columns)} LOB columns")
            if lob_columns:
                logger.info(f"📂 LOB columns: {lob_columns}")
            else:
                logger.warning("⚠️ No LOB columns detected - this might be an issue if LOBs are expected")
            
            # Get date columns
            try:
                from services.db2_services.data_sanitizer import get_date_columns_from_metadata
                date_columns = get_date_columns_from_metadata(None, schema, table, "oracle")
                logger.info(f"📅 Date columns: {date_columns}")
            except ImportError:
                logger.warning("⚠️ Data sanitizer not available, using empty date columns")
                date_columns = set()
            
            batch_count = 0
            
            # ✅ ENHANCED STREAMING: Process in batches with FIXED LOB handling
            while True:
                rows = cursor.fetchmany(batch_size)
                if not rows:
                    break
                
                batch_data = []
                for row in rows:
                    row_dict = {}
                    
                    for i, col_value in enumerate(row):
                        col_name = columns[i]
                        
                        # ✅ ENHANCED LOB PROCESSING: Use fixed LOB handler
                        if col_name in lob_columns:
                            processed_value = process_oracle_lob_value_enhanced(
                                col_value, col_name, lob_columns[col_name], cursor
                            )
                            row_dict[col_name] = processed_value
                            
                            # ✅ DEBUG: Log LOB processing results for first few rows
                            if total_rows < 5:
                                logger.info(f"🔍 [DEBUG] Row {total_rows} LOB {col_name}: {type(processed_value)}, "
                                          f"length: {len(processed_value) if processed_value is not None else 'None'}")
                        else:
                            row_dict[col_name] = col_value
                    
                    total_rows += 1
                    batch_data.append(row_dict)
                
                batch_count += 1
                logger.info(f"📦 Oracle batch {batch_count}: {len(rows)} rows (total: {total_rows:,})")
                
                # ✅ YIELD: Return with complete metadata
                yield OracleDataWithMetadata(
                    data=batch_data,
                    columns=columns,
                    date_columns=date_columns,
                    lob_columns=lob_columns,
                    table_info={
                        'batch_number': batch_count,
                        'total_rows_so_far': total_rows,
                        'schema': schema,
                        'table': table,
                        'source_type': 'oracle'
                    }
                )
                    
    except OracleConnectionError as e:
        logger.error(f"❌ Oracle connection failed for {schema}.{table}: {e}")
        raise
    except Exception as e:
        logger.error(f"❌ Oracle export failed for {schema}.{table}: {e}")
        raise
    finally:
        logger.info(f"✅ Oracle export completed: {total_rows:,} total rows from {schema}.{table}")


# ✅ BACKWARD COMPATIBILITY: Keep original function name
def process_oracle_lob_value(value: Any, column_name: str, lob_type: str) -> Any:
    """✅ REDIRECT: Use enhanced version for backward compatibility"""
    return process_oracle_lob_value_enhanced(value, column_name, lob_type)


# ✅ UTILITY: Test Oracle LOB detection directly
def test_oracle_lob_detection(schema: str, table: str):
    """Test Oracle LOB detection directly for debugging using centralized connection"""
    print(f"🧪 Testing Oracle LOB detection for {schema}.{table}")
    
    try:
        # Test SQL-based detection
        sql_lobs = detect_lob_columns_sql_based(schema, table)
        print(f"📊 SQL-based detection: {len(sql_lobs)} LOB columns")
        for col, lob_type in sql_lobs.items():
            print(f"   {col}: {lob_type}")
        
        # Test cursor-based detection
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
            
            query = f'SELECT * FROM "{schema.upper()}"."{table.upper()}" WHERE ROWNUM <= 1'
            cursor.execute(query)
            
            cursor_lobs = detect_lob_columns(cursor)
            print(f"📊 Cursor-based detection: {len(cursor_lobs)} LOB columns")
            for col, lob_type in cursor_lobs.items():
                print(f"   {col}: {lob_type}")
            
            # Compare results
            if sql_lobs == cursor_lobs:
                print("✅ Both methods agree!")
            else:
                print("⚠️ Methods disagree:")
                print(f"   SQL only: {set(sql_lobs.keys()) - set(cursor_lobs.keys())}")
                print(f"   Cursor only: {set(cursor_lobs.keys()) - set(sql_lobs.keys())}")
        
    except OracleConnectionError as e:
        print(f"❌ LOB detection test failed (connection error): {e}")
    except Exception as e:
        print(f"❌ LOB detection test failed: {e}")
        import traceback
        print(traceback.format_exc())


# ✅ UTILITY: Test Oracle LOB reading directly  
def test_oracle_lob_reading(schema: str, table: str, lob_columns: list):
    """Test Oracle LOB reading directly for debugging using centralized connection"""
    try:
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
            
            # ✅ FIXED: Build query without f-string backslashes
            col_selects = []
            col_status_selects = []
            col_length_selects = []
            where_conditions = []
            
            for col in lob_columns:
                col_selects.append(f'"{col}"')
                null_status = f'CASE WHEN "{col}" IS NULL THEN \'NULL\' ELSE \'NOT_NULL\' END'
                col_status_selects.append(f'{null_status} as {col}_status')
                col_length_selects.append(f'DBMS_LOB.GETLENGTH("{col}") as {col}_length')
                where_conditions.append(f'"{col}" IS NOT NULL')
            
            test_query = f"""
            SELECT {', '.join(col_selects)},
                   {', '.join(col_status_selects)},
                   {', '.join(col_length_selects)}
            FROM "{schema.upper()}"."{table.upper()}"
            WHERE {' OR '.join(where_conditions)}
            AND ROWNUM <= 5
            ORDER BY ROWNUM
            """
            
            print(f"🧪 Testing Oracle LOB reading for {schema}.{table}")
            print(f"🔍 Query: {test_query}")
            
            cursor.execute(test_query)
            
            for row_idx, row in enumerate(cursor.fetchall()):
                print(f"🔍 Row {row_idx}:")
                
                for i, col in enumerate(lob_columns):
                    lob_value = row[i]
                    status = row[len(lob_columns) + i]
                    length = row[len(lob_columns) * 2 + i]
                    
                    print(f"   {col}: type={type(lob_value)}, status={status}, length={length}")
                    
                    if lob_value is not None:
                        if hasattr(lob_value, 'read'):
                            try:
                                content = lob_value.read()
                                print(f"   {col} READ: type={type(content)}, length={len(content) if content else 0}")
                                if isinstance(content, (str, bytes)) and len(content) > 0:
                                    preview = str(content)[:50] + "..." if len(str(content)) > 50 else str(content)
                                    print(f"   {col} PREVIEW: {preview}")
                            except Exception as e:
                                print(f"   {col} read ERROR: {e}")
                        else:
                            preview = str(lob_value)[:50] + "..." if len(str(lob_value)) > 50 else str(lob_value)
                            print(f"   {col} DIRECT: {preview}")
                
                print("-" * 50)
        
    except OracleConnectionError as e:
        print(f"❌ Oracle LOB test failed (connection error): {e}")
    except Exception as e:
        print(f"❌ Oracle LOB test failed: {e}")
        import traceback
        print(traceback.format_exc())


# ✅ LEGACY SUPPORT: Simple iterator interface for backward compatibility
def fetch_oracle_table_data_simple(schema: str, table: str, batch_size: int = 1000) -> Iterator[Dict[str, Any]]:
    """
    ✅ COMPATIBILITY: Simple interface for backward compatibility
    """
    for batch_with_metadata in fetch_oracle_table_data(schema, table, batch_size):
        for row in batch_with_metadata.data:
            yield row

# Made with Bob
