# services/db2_services/data_sanitizer.py

import logging
from typing import Any, Dict, List, Set, Optional
from datetime import datetime, date
import re
from connections.oracle_connection import get_oracle_connection

logger = logging.getLogger(__name__)

def get_date_columns_from_metadata(creds: dict, schema: str, table: str, source_type: str) -> Set[str]:
    """
    ✅ CENTRALIZED: Get date columns from database metadata
    Uses centralized connection string builder for SSL/TLS compliance.
    """
    date_columns = set()
    
    try:
        if source_type.lower() == "mssql":
            import pyodbc
            from connections.sql_connection import build_mssql_connection_string
            
            # ✅ CENTRALIZED: Use centralized connection string builder
            conn_str = build_mssql_connection_string(
                server=creds['server'],
                database=creds['database'],
                user=creds['user'],
                password=creds['password'],
                port=int(creds.get('port', 1433)),
                encrypt=creds.get('encrypt', 'no'),
                trust_server_certificate=creds.get('trust_server_certificate', 'yes'),  # Driver 18 compliance
                ssl_cert_path=creds.get('ssl_cert_path')
            )
            conn = pyodbc.connect(conn_str, timeout=30)
            
            cursor = conn.cursor()
            cursor.execute("""
                SELECT COLUMN_NAME, DATA_TYPE
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?
                AND DATA_TYPE IN ('date', 'datetime', 'datetime2', 'time', 'timestamp', 'smalldatetime', 'datetimeoffset')
            """, (schema, table))
            
            for row in cursor.fetchall():
                date_columns.add(row[0])
                logger.debug(f"📅 MSSQL date column: {row[0]} ({row[1]})")
            
            cursor.close()
            conn.close()
            
        elif source_type.lower() == "oracle":
            with get_oracle_connection() as conn:
                cursor = conn.cursor()
                
                cursor.execute("""
                    SELECT COLUMN_NAME, DATA_TYPE
                    FROM ALL_TAB_COLUMNS
                    WHERE OWNER = UPPER(:1)
                    AND TABLE_NAME = UPPER(:2)
                    AND DATA_TYPE LIKE '%DATE%' OR DATA_TYPE LIKE '%TIMESTAMP%'
                    ORDER BY COLUMN_ID
                """, (schema, table))
                
                for row in cursor.fetchall():
                    date_columns.add(row[0])
                    logger.debug(f"📅 Oracle date column: {row[0]} ({row[1]})")
                
                cursor.close()
            
    except Exception as e:
        logger.error(f"❌ Could not detect date columns for {schema}.{table}: {e}")
    
    logger.info(f"✅ Found {len(date_columns)} date columns for {schema}.{table}")
    return date_columns

def sanitize_date_value(value: Any, column_name: str) -> Optional[str]:
    """
    ✅ BULLETPROOF: Sanitize date values for DB2
    """
    if value is None:
        return None
    
    try:
        result_date = None
        
        if isinstance(value, datetime):
            result_date = value
        elif isinstance(value, date):
            result_date = datetime.combine(value, datetime.min.time())
        elif isinstance(value, str):
            if not value.strip():
                return None
            
            # Try multiple date formats
            date_formats = [
                '%Y-%m-%d %H:%M:%S',
                '%Y-%m-%d %H:%M:%S.%f',
                '%Y-%m-%d',
                '%Y/%m/%d %H:%M:%S',
                '%Y/%m/%d',
                '%d-%m-%Y %H:%M:%S',
                '%d-%m-%Y',
                '%d/%m/%Y %H:%M:%S',
                '%d/%m/%Y'
            ]
            
            for fmt in date_formats:
                try:
                    result_date = datetime.strptime(value.strip(), fmt)
                    break
                except ValueError:
                    continue
            
            if result_date is None:
                # Try ISO format
                try:
                    result_date = datetime.fromisoformat(value.replace('Z', '+00:00'))
                except:
                    logger.warning(f"⚠️ Could not parse date string: {value}")
                    return None
        
        if result_date is None:
            return None
        
        # ✅ VALIDATE: DB2 date range (0001-01-01 to 9999-12-31)
        if result_date.year < 1:
            logger.warning(f"⚠️ Date {result_date} before year 1, using 0001-01-01")
            return '0001-01-01'
        elif result_date.year > 9999:
            logger.warning(f"⚠️ Date {result_date} after year 9999, using 9999-12-31")
            return '9999-12-31'
        
        # Return only date part for DB2 DATE columns
        return result_date.strftime('%Y-%m-%d')
        
    except Exception as e:
        logger.error(f"❌ Error sanitizing date value {value} for {column_name}: {e}")
        return None

def sanitize_lob_value(value: Any, column_name: str, lob_type: str) -> Any:
    """
    ✅ ENHANCED: Sanitize LOB values for DB2
    """
    if value is None:
        return None
    
    try:
        if lob_type.upper() in ['CLOB', 'NCLOB', 'TEXT', 'NTEXT', 'LONG', 'VARCHAR(MAX)', 'NVARCHAR(MAX)']:
            # Text LOBs
            if isinstance(value, bytes):
                result = value.decode('utf-8', errors='replace')
            elif isinstance(value, str):
                result = value
            else:
                result = str(value) if value else None
            
            # Remove problematic characters
            if result:
                result = result.replace('\x00', '').replace('\r\n', '\n')
                # Limit size if extremely large (2GB limit for DB2 CLOB)
                if len(result) > 2_000_000_000:  # 2GB limit
                    logger.warning(f"⚠️ Truncating large CLOB in {column_name}")
                    result = result[:2_000_000_000]
            
            return result
            
        elif lob_type.upper() in ['BLOB', 'IMAGE', 'VARBINARY(MAX)', 'LONG RAW', 'RAW']:
            # Binary LOBs
            if isinstance(value, bytes):
                result = value
            elif isinstance(value, str):
                result = value.encode('utf-8')
            else:
                result = bytes(str(value), 'utf-8') if value else None
            
            # Limit size if extremely large (2GB limit for DB2 BLOB)
            if result and len(result) > 2_000_000_000:  # 2GB limit
                logger.warning(f"⚠️ Truncating large BLOB in {column_name}")
                result = result[:2_000_000_000]
            
            return result
        
        return value
        
    except Exception as e:
        logger.error(f"❌ Error sanitizing LOB value for {column_name}: {e}")
        return None

def sanitize_value_for_db2(value: Any, column_name: str) -> Any:
    """
    ✅ ENHANCED: General value sanitization for DB2
    """
    if value is None:
        return None
    
    try:
        # Boolean values
        if isinstance(value, bool):
            return 1 if value else 0
        
        # Numeric values
        if isinstance(value, (int, float)):
            return value
        
        # String values
        if isinstance(value, str):
            # Remove null bytes and problematic characters
            result = value.replace('\x00', '')
            result = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', result)
            
            # Truncate if too long for VARCHAR
            if len(result) > 32672:  # DB2 VARCHAR limit
                logger.warning(f"⚠️ Truncating long string in {column_name}")
                result = result[:32672]
            
            return result
        
        # Bytes
        if isinstance(value, (bytes, bytearray)):
            try:
                return value.decode('utf-8', errors='replace')
            except:
                return str(value)
        
        # Everything else
        return value
        
    except Exception as e:
        logger.warning(f"⚠️ Error sanitizing value for {column_name}: {e}")
        return str(value) if value is not None else None

def sanitize_row_data(row_dict: Dict[str, Any], date_columns: Set[str], lob_columns: Dict[str, str] = None) -> Dict[str, Any]:
    """
    ✅ COMPLETE: Sanitize entire row with date and LOB handling
    """
    sanitized_row = {}
    lob_columns = lob_columns or {}
    
    for column_name, value in row_dict.items():
        if column_name in date_columns:
            # Date column
            sanitized_row[column_name] = sanitize_date_value(value, column_name)
        elif column_name in lob_columns:
            # LOB column
            sanitized_row[column_name] = sanitize_lob_value(value, column_name, lob_columns[column_name])
        else:
            # Regular column
            sanitized_row[column_name] = sanitize_value_for_db2(value, column_name)
    
    return sanitized_row

def estimate_data_size(data: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    ✅ UTILITY: Estimate data size for migration planning
    """
    if not data:
        return {"row_count": 0, "estimated_size_mb": 0}
    
    row_count = len(data)
    
    # Calculate estimated size
    total_size = 0
    sample_size = min(100, row_count)  # Sample first 100 rows
    
    for i in range(sample_size):
        row = data[i]
        row_size = 0
        for value in row.values():
            if value is not None:
                if isinstance(value, str):
                    row_size += len(value.encode('utf-8'))
                elif isinstance(value, bytes):
                    row_size += len(value)
                else:
                    row_size += len(str(value))
        total_size += row_size
    
    # Estimate average row size and total
    avg_row_size = total_size / sample_size if sample_size > 0 else 0
    estimated_total_size = avg_row_size * row_count
    estimated_size_mb = estimated_total_size / (1024 * 1024)
    
    return {
        "row_count": row_count,
        "estimated_size_mb": round(estimated_size_mb, 2),
        "avg_row_size_bytes": round(avg_row_size, 2)
    }
