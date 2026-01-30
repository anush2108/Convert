# utils/mapping/oracle_type_mapper.py

def oracle_to_db2_type(data_type, length=None, precision=None, scale=None) -> str:
    """
    ✅ BULLETPROOF: Oracle to DB2 data type mapping with perfect LOB handling
    """
    # Clean the data type - remove size specifiers and normalize
    original_data_type = data_type
    data_type = data_type.upper().strip()
    
    # Remove size specifiers for base type detection
    base_type = data_type.split('(')[0].strip()
    
    # Convert parameters to integers if they exist
    if length not in (None, "", "None", "NULL"):
        try:
            length = int(length)
        except (ValueError, TypeError):
            length = None
    
    if precision not in (None, "", "None", "NULL"):
        try:
            precision = int(precision)
        except (ValueError, TypeError):
            precision = None
            
    if scale not in (None, "", "None", "NULL"):
        try:
            scale = int(scale)
        except (ValueError, TypeError):
            scale = None

    # ✅ CHARACTER TYPES - Enhanced LOB detection
    if base_type in ['CHAR', 'NCHAR']:
        actual_length = length or 1
        # DB2 CHAR max is 254
        return f"CHAR({min(actual_length, 254)})"
    
    elif base_type in ['VARCHAR2', 'NVARCHAR2', 'VARCHAR', 'NVARCHAR']:
        # Oracle VARCHAR2 can be up to 32767 in 12c+
        if length and length > 32672:  # DB2 VARCHAR max is 32672
            return "CLOB(1M)"
        actual_length = length or 255
        return f"VARCHAR({min(actual_length, 32672)})"
    
    # ✅ NUMERIC TYPES - Complete Oracle NUMBER mapping
    elif base_type == 'NUMBER':
        if precision is None and scale is None:
            # NUMBER without precision/scale can store very large values
            return "DECIMAL(31, 0)"
        elif scale is not None and precision is not None:
            # NUMBER(p,s) format
            if scale < 0:
                # Negative scale (NUMBER(5,-2) means round to hundreds)
                # Map to larger precision to accommodate
                safe_precision = min(precision + abs(scale), 31)
                return f"DECIMAL({safe_precision}, 0)"
            else:
                safe_precision = min(precision, 31)
                safe_scale = min(scale, safe_precision)
                return f"DECIMAL({safe_precision}, {safe_scale})"
        elif precision is not None:
            # NUMBER(p) format - integer
            safe_precision = min(precision, 31)
            return f"DECIMAL({safe_precision}, 0)"
        else:
            return "DECIMAL(31, 0)"
    
    elif base_type in ['INTEGER', 'INT']:
        return "INTEGER"
    
    elif base_type == 'SMALLINT':
        return "SMALLINT"
    
    # ✅ FLOATING POINT TYPES
    elif base_type == 'FLOAT':
        if precision and precision <= 63:
            # Oracle FLOAT(p) where p is binary precision
            if precision <= 24:
                return "REAL"
            else:
                return "DOUBLE"
        return "DOUBLE"
    
    elif base_type == 'BINARY_FLOAT':
        return "REAL"
    
    elif base_type == 'BINARY_DOUBLE':
        return "DOUBLE"
    
    # ✅ DATE/TIME TYPES - Complete temporal mapping
    elif base_type == 'DATE':
        # Oracle DATE includes time component
        return "TIMESTAMP"
    
    elif base_type.startswith('TIMESTAMP'):
        # Extract precision from TIMESTAMP(n)
        if '(' in data_type and ')' in data_type:
            try:
                ts_precision = int(data_type.split('(')[1].split(')')[0])
                safe_precision = min(ts_precision, 12)  # DB2 max is 12
                
                # Check for timezone variants
                if 'WITH TIME ZONE' in data_type:
                    return f"TIMESTAMP({safe_precision}) WITH TIME ZONE"
                elif 'WITH LOCAL TIME ZONE' in data_type:
                    # DB2 doesn't have local time zone, use regular timezone
                    return f"TIMESTAMP({safe_precision}) WITH TIME ZONE"
                else:
                    return f"TIMESTAMP({safe_precision})"
            except (ValueError, IndexError):
                pass
        
        # Default handling for TIMESTAMP variants
        if 'WITH TIME ZONE' in data_type:
            return "TIMESTAMP(6) WITH TIME ZONE"
        elif 'WITH LOCAL TIME ZONE' in data_type:
            return "TIMESTAMP(6) WITH TIME ZONE"
        else:
            return "TIMESTAMP(6)"
    
    elif base_type.startswith('INTERVAL'):
        # Oracle INTERVAL types don't have direct DB2 equivalents
        if 'YEAR' in data_type and 'MONTH' in data_type:
            return "VARCHAR(20)"  # Store as string: +000000000-00
        elif 'DAY' in data_type and 'SECOND' in data_type:
            return "VARCHAR(30)"  # Store as string: +000000000 00:00:00.000000000
        else:
            return "VARCHAR(50)"
    
    # ✅ LOB TYPES - Complete LOB mapping
    elif base_type == 'CLOB':
        return "CLOB(2G)"
    
    elif base_type == 'NCLOB':
        # DB2 DBCLOB for double-byte character LOBs
        return "DBCLOB(1G)"
    
    elif base_type == 'BLOB':
        return "BLOB(2G)"
    
    elif base_type == 'BFILE':
        # BFILE is external file reference, store path as VARCHAR
        return "VARCHAR(2000)"
    
    # ✅ RAW/BINARY TYPES
    elif base_type == 'RAW':
        if length and length <= 32672:
            return f"VARCHAR({length}) FOR BIT DATA"
        else:
            return "BLOB(1M)"
    
    elif base_type in ['LONG', 'LONG RAW']:
        if base_type == 'LONG':
            return "CLOB(2G)"
        else:  # LONG RAW
            return "BLOB(2G)"
    
    # ✅ SPECIAL ORACLE TYPES
    elif base_type == 'XMLTYPE':
        return "XML"  # DB2 has native XML support
    
    elif base_type in ['ROWID', 'UROWID']:
        if base_type == 'ROWID':
            return "CHAR(18)"  # Fixed length ROWID
        else:
            # UROWID can vary, use actual length if provided
            actual_length = length or 4000
            return f"VARCHAR({min(actual_length, 4000)})"
    
    elif base_type == 'ROWNUM':
        return "BIGINT"
    
    # ✅ USER-DEFINED TYPES
    elif base_type in ['OBJECT', 'VARRAY', 'TABLE', 'REF']:
        # Complex types stored as CLOB (serialized)
        return "CLOB(1M)"
    
    elif base_type == 'ANYDATA':
        return "CLOB(1M)"
    
    elif base_type == 'ANYTYPE':
        return "VARCHAR(4000)"
    
    elif base_type == 'ANYDATASET':
        return "CLOB(1M)"
    
    # ✅ ORACLE 12c+ TYPES
    elif base_type == 'JSON':
        return "CLOB(1M)"  # JSON stored as CLOB
    
    elif base_type.startswith('TIMESTAMP') and 'FRACTIONAL SECONDS' in data_type:
        return "TIMESTAMP(9)"
    
    # ✅ FALLBACK - Safe default for unknown types
    else:
        # Log unknown type for debugging
        print(f"⚠️ Unknown Oracle type '{original_data_type}' -> using VARCHAR(1024) fallback")
        return "VARCHAR(1024)"

def is_oracle_lob_type(data_type: str, length=None) -> bool:
    """
    ✅ NEW: Detect if Oracle type is a LOB type
    """
    base_type = data_type.upper().split('(')[0]
    
    # Direct LOB types
    if base_type in ['CLOB', 'NCLOB', 'BLOB', 'LONG', 'LONG RAW', 'BFILE']:
        return True
    
    # Large VARCHAR2/NVARCHAR2
    if base_type in ['VARCHAR2', 'NVARCHAR2'] and isinstance(length, int) and length > 32672:
        return True
    
    # RAW with large size
    if base_type == 'RAW' and isinstance(length, int) and length > 32672:
        return True
    
    return False

def get_oracle_date_columns(data_type: str) -> bool:
    """
    ✅ NEW: Detect if Oracle type is a date/time type
    """
    base_type = data_type.upper().split('(')[0]
    return (base_type in ['DATE'] or 
            base_type.startswith('TIMESTAMP') or 
            base_type.startswith('INTERVAL'))

def is_oracle_number_type(data_type: str) -> bool:
    """
    ✅ NEW: Detect if Oracle type is numeric
    """
    base_type = data_type.upper().split('(')[0]
    return base_type in [
        'NUMBER', 'INTEGER', 'INT', 'SMALLINT', 'FLOAT', 
        'BINARY_FLOAT', 'BINARY_DOUBLE'
    ]

# ✅ COMPATIBILITY: Maintain existing function signature
def map_oracle_type(data_type: str, length=None, precision=None, scale=None) -> str:
    """Legacy function name for backward compatibility"""
    return oracle_to_db2_type(data_type, length, precision, scale)

# ✅ UTILITY: Oracle-specific type analysis
def analyze_oracle_number(precision, scale):
    """
    ✅ Helper function to analyze Oracle NUMBER types
    """
    if precision is None and scale is None:
        return "DECIMAL(31, 0)", "floating_point_number"
    elif scale is not None and scale < 0:
        return f"DECIMAL({min(precision + abs(scale), 31)}, 0)", "rounded_integer"
    elif scale is not None and scale > 0:
        return f"DECIMAL({min(precision, 31)}, {min(scale, precision)})", "fixed_point_decimal"
    else:
        return f"DECIMAL({min(precision, 31)}, 0)", "integer"
