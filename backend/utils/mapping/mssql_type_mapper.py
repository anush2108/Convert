# utils/mapping/mssql_type_mapper.py

def mssql_to_db2_type(data_type, length=None, precision=None, scale=None) -> str:
    """
    ✅ PRODUCTION-GRADE: SQL Server to DB2 type mapping for Maximo.
    Fixed: VARBINARY mapping uses 'FOR BIT DATA' to prevent SQL0401N errors.
    """
    original_data_type = data_type
    data_type = data_type.upper().strip()
    base_type = data_type.split('(')[0]

    # --- Handle special hard-coded overrides (table.column specific) ---
    special_overrides = {
        "ltpatoken.token": "VARCHAR(2000 OCTETS)",
        "maxlicprodlst.prodname": "VARCHAR(1024 OCTETS)",
        "maxlicprodlst.proddesc": "VARCHAR(1024 OCTETS)",
        "procrule.procrule": "VARCHAR(4000 OCTETS)",
        "maxlicselfsrvapps.prdname": "VARCHAR(1024 OCTETS)",
        "maxlicselfsrvapps.appname": "VARCHAR(20 OCTETS)",
        "rowstamp": "BIGINT",
    }
    if original_data_type.lower() in special_overrides:
        return special_overrides[original_data_type.lower()]

    # --- Handle MAX or LOB types ---
    if 'MAX' in data_type or data_type.endswith('(MAX)'):
        if base_type in ['VARCHAR', 'NVARCHAR']:
            return "BLOB(1G)"
        elif base_type in ['VARBINARY']:
            return "BLOB(2G)"
            
    if base_type in ['IMAGE', 'BLOB', 'LONG RAW']:
        return "BLOB(1G) LOGGED"
    if base_type in ['CLOB', 'LONG', 'NTEXT', 'TEXT']:
        return "CLOB(1G)"

    # --- Convert parameters to numeric if possible ---
    def try_int(val):
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    length = try_int(length)
    precision = try_int(precision)
    scale = try_int(scale)

    # --- CHARACTER TYPES ---
    if base_type == 'VARCHAR':
        if length == -1:
            return "BLOB(1G)"
        elif length:
            return f"VARGRAPHIC({length})"
        else:
            return "VARGRAPHIC"

    elif base_type == 'NVARCHAR':
        if length == -1:
            return "BLOB(1G)"
        elif length:
            return f"VARCHAR({length} CODEUNITS32)"
        else:
            return "VARCHAR(4000 CODEUNITS32)"

    elif base_type == 'CHAR':
        if length and length > 63:
            return f"VARCHAR({length})"
        elif length:
            return f"CHAR({length})"
        else:
            return "CHAR(1)"

    elif base_type == 'NCHAR':
        if length and length > 256:
            return f"VARCHAR({length} CODEUNITS32)"
        elif length:
            return f"CHAR({length} CODEUNITS32)"
        else:
            return "CHAR(1 CODEUNITS32)"

    # --- NUMERIC TYPES ---
    elif base_type == 'NUMBER':
        if precision is not None and scale is not None:
            if precision >= 32 and scale > 0:
                return "DECFLOAT(34)"
            elif scale == 0:
                return "BIGINT"
            else:
                return f"DECIMAL({precision},{scale})"
        elif precision is not None and scale == 0:
            return "BIGINT"
        return "DECFLOAT(34)"

    elif base_type in ['NUMERIC', 'DECIMAL']:
        if precision is not None and scale is not None:
            return f"DECIMAL({precision},{scale})"
        return "DECIMAL(31,0)"

    elif base_type in ['INT', 'INTEGER']:
        return "INTEGER"

    elif base_type == 'BIGINT':
        return "BIGINT"

    elif base_type == 'BIT':
        return "SMALLINT"

    elif base_type in ['TINYINT', 'SMALLINT']:
        return "SMALLINT"

    # --- DATE / TIME TYPES ---
    elif base_type == 'DATETIME':
        return "TIMESTAMP"

    elif base_type == 'TIME':
        return "TIME"

    elif base_type == 'DATE':
        return "DATE"

    elif base_type in ['TIMESTAMP', 'ROWVERSION']:
        return "BIGINT"

    # --- BINARY / RAW TYPES ---
    # ✅ FIX: Using 'FOR BIT DATA' ensures DB2 accepts raw bytes from Python
    elif base_type == 'VARBINARY':
        if length == -1:
            return "BLOB(2G)"
        elif length:
            return f"VARCHAR({length}) FOR BIT DATA"
        else:
            return "VARCHAR(4000) FOR BIT DATA"

    elif base_type == 'RAW':
        if length:
            return f"VARCHAR({length}) FOR BIT DATA"
        else:
            return "VARCHAR(4000) FOR BIT DATA"

    # --- FLOATING POINT TYPES ---
    elif base_type in ['FLOAT', 'DOUBLE']:
        return "DOUBLE"

    # --- OTHER SPECIAL TYPES ---
    elif base_type == 'XML':
        return "XML"

    elif base_type in ['GEOGRAPHY', 'GEOMETRY']:
        return "BLOB(1G)"

    # --- FALLBACK ---
    return "VARCHAR(4000)"


def is_mssql_lob_type(data_type: str, length=None) -> bool:
    """Detect if MSSQL type is a LOB type"""
    data_type = data_type.upper().strip()
    base_type = data_type.split('(')[0]
    if base_type in ['TEXT', 'NTEXT', 'IMAGE', 'BLOB', 'CLOB', 'LONG RAW']:
        return True
    if 'MAX' in data_type or data_type.endswith('(MAX)'):
        return True
    if isinstance(length, int) and (length == -1 or length > 32672):
        return True
    return False


def get_mssql_date_columns(data_type: str) -> bool:
    """Detect if MSSQL type is a date/time type"""
    base_type = data_type.upper().split('(')[0]
    return base_type in [
        'DATE', 'TIME', 'DATETIME', 'DATETIME2', 'SMALLDATETIME',
        'DATETIMEOFFSET', 'TIMESTAMP'
    ]


def map_mssql_type(data_type: str, length=None, precision=None, scale=None) -> str:
    """Legacy compatibility"""
    return mssql_to_db2_type(data_type, length, precision, scale)