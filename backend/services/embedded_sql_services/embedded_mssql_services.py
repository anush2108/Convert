# services/embedded_sql_services/embedded_mssql_services.py 
import os
import re
from typing import List, Dict, Any, Tuple, Union

from connections.sql_connection import get_mssql_connection
from utils.helper.config_loader import load_yaml_config
from services.embedded_sql_services.watsonx_emb_sql_mssql import MSSQL_FUNCTION_PATTERNS

# Reuse same config file; allowed_table_columns are Maximo tables/columns,
# same logical tables for Oracle/MSSQL migration.
CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "config", "embedded_sql.yml")
CONFIG = load_yaml_config(CONFIG_PATH)

# New dict keyed by (table, column) with value as identifier_column_name
ALLOWED_TABLE_COLUMNS: Dict[Tuple[str, str], str] = {
    (entry["table"].upper(), entry["column"].upper()): entry.get("identifier_column_name", "?")
    for entry in CONFIG.get("allowed_table_columns", [])
}


def load_allowed_table_columns() -> Dict[Tuple[str, str], str]:
    """Return allowed table-column pairs with their identifier column names (MSSQL)."""
    return ALLOWED_TABLE_COLUMNS


def _get_current_schema(cursor) -> str:
    """
    Determine current/default schema for MSSQL.
    Commonly 'dbo' for Maximo, but we fetch via SCHEMA_NAME() for correctness.
    """
    cursor.execute("SELECT SCHEMA_NAME()")
    row = cursor.fetchone()
    if not row or not row[0]:
        # Fallback to dbo if we can't determine it
        return "DBO"
    return str(row[0]).strip()


def fetch_existing_table_columns_mssql() -> List[Dict[str, str]]:
    """
    Fetch table/column pairs that actually exist in MSSQL,
    filtered by allowed_table_columns from config.
    """
    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        schema = _get_current_schema(cursor).upper()
        allowed_pairs_with_id = load_allowed_table_columns()
        allowed_tables = {tbl for (tbl, _) in allowed_pairs_with_id.keys()}
        if not allowed_tables:
            return []
        # Build IN clause for table names
        in_clause = "(" + ",".join(f"'{tbl}'" for tbl in sorted(allowed_tables)) + ")"
        # MSSQL metadata via INFORMATION_SCHEMA
        query = f"""
            SELECT TABLE_NAME, COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = ?
              AND TABLE_NAME IN {in_clause}
        """
        cursor.execute(query, (schema,))
        existing_pairs = {(row[0].upper(), row[1].upper()) for row in cursor.fetchall()}
        # Return including identifier_column_name for UI
        return [
            {
                "table": tbl,
                "column": col,
                "identifier_column_name": allowed_pairs_with_id.get((tbl, col), "?"),
            }
            for (tbl, col) in sorted(allowed_pairs_with_id.keys())
            if (tbl, col) in existing_pairs
        ]


def fetch_matching_rows_mssql(table: str, function_name: str) -> Union[List[Dict[str, Any]], Dict[str, str]]:
    """
    Existing behavior preserved: Fetch rows from MSSQL where allowed text columns contain the given function pattern.

    Returns rows with keys:
      - TABLE_NAME (upper-case)
      - COLUMN_NAME (upper-case)
      - IDENTIFIER_VALUE (value of identifier column or "?" if unknown)
      - <COLUMN_NAME> (the actual column content, key is the upper-case column name)
    """
    table = (table or "").strip().upper()
    raw_function_name = (function_name or "").strip()
    if not table:
        return {"error": "Table is required."}
    if not raw_function_name:
        return {"error": "function_name is required."}

    # Normalize function name → robust LIKE pattern
    key = raw_function_name.lower().strip().strip("'").strip('"')
    base_pattern = MSSQL_FUNCTION_PATTERNS.get(key, raw_function_name)
    base_pattern = re.sub(r"[()]", "", base_pattern)
    like_pattern = f"%{base_pattern}%"

    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        schema = _get_current_schema(cursor).upper()
        allowed_pairs = load_allowed_table_columns()  # dict[(tbl,col)] -> identifier_column_name

        # list of valid columns for this table (already uppercase)
        valid_columns = [col for (tbl, col) in allowed_pairs.keys() if tbl == table]
        if not valid_columns:
            return {"error": f"Table '{table}' has no allowed columns."}

        result: List[Dict[str, Any]] = []

        for col in sorted(valid_columns):
            try:
                identifier_col = allowed_pairs.get((table, col), "?")
                # Build SELECT clause: include identifier column if known and not same as text column
                select_list = f"t.[{col}]"
                if identifier_col and identifier_col != "?" and identifier_col.upper() != col.upper():
                    select_list = f"t.[{col}], t.[{identifier_col}]"

                # Note: table and column names are interpolated (they are trusted from config) - keep this consistent with existing style
                query = f"""
                    SELECT TOP 100
                        '{table}' AS table_name,
                        '{col}' AS column_name,
                        {select_list}
                    FROM [{schema}].[{table}] t
                    WHERE UPPER(CAST(t.[{col}] AS NVARCHAR(MAX))) LIKE UPPER(?)
                """

                # Execute with param for pattern only
                cursor.execute(query, (like_pattern,))
                desc_cols = [d[0] for d in cursor.description]
                for row in cursor.fetchall():
                    row_map = dict(zip(desc_cols, row))

                    # Extract the raw text value
                    raw_value = None
                    # The SELECT returns t.[{col}] as a positional column; find it in desc_cols
                    col_key = None
                    for k in desc_cols:
                        if k.upper() == col.upper():
                            col_key = k
                            break
                    if col_key is not None:
                        raw_value = row_map.get(col_key)
                    else:
                        if len(desc_cols) >= 3:
                            raw_value = row_map.get(desc_cols[2])

                    # Clean newline encodings etc.
                    cleaned = raw_value
                    if isinstance(raw_value, str):
                        cleaned = raw_value.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "\n")
                        cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
                        lines = cleaned.split("\n")
                        while lines and lines[0].strip() == "":
                            lines.pop(0)
                        while lines and lines[-1].strip() == "":
                            lines.pop()
                        cleaned = "\n".join(lines)

                    # Identifier value
                    identifier_value = "?"
                    if identifier_col and identifier_col != "?" and identifier_col.upper() != col.upper():
                        id_key = None
                        for k in desc_cols:
                            if k.upper() == identifier_col.upper():
                                id_key = k
                                break
                        if id_key:
                            identifier_value = row_map.get(id_key) or "?"
                        else:
                            identifier_value = "?"

                    # Compose response dict with uppercase keys expected by frontend
                    entry = {
                        "TABLE_NAME": table,
                        "COLUMN_NAME": col,
                        "IDENTIFIER_VALUE": identifier_value,
                        col.upper(): cleaned,
                    }
                    result.append(entry)

            except Exception as e:
                result.append({
                    "error": str(e),
                    "table": table,
                    "column": col
                })

        return result

'''def fetch_all_functions_for_table_mssql(table: str):
    table = (table or "").strip().upper()
    if not table:
        return {"error": "Table is required."}

    allowed_pairs = load_allowed_table_columns()
    valid_columns = [col for (tbl, col) in allowed_pairs.keys() if tbl == table]
    if not valid_columns:
        return {"error": f"No allowed YAML columns found for table '{table}'."}

    results = []

    # Build CASE WHEN logic from MSSQL_FUNCTION_PATTERNS
    case_parts = []
    for func_key in MSSQL_FUNCTION_PATTERNS.keys():
        func_lower = func_key.lower()
        case_parts.append(
            f"CASE WHEN SEARCH_TEXT LIKE '%{func_lower}%' THEN ',{func_lower}' ELSE '' END"
        )

    case_expr = " +\n            ".join(case_parts)

    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        schema = _get_current_schema(cursor).upper()

        for col in sorted(valid_columns):

            identifier_col_name = allowed_pairs.get((table, col), "?")
            include_identifier = (
                isinstance(identifier_col_name, str)
                and identifier_col_name not in ("", "?")
                and identifier_col_name.upper() != col.upper()
            )

            # IMPORTANT: Include identifier column in SEARCH_TARGET + MATCH_LOGIC + final SELECT
            id_select = f", t.[{identifier_col_name}] AS IDENT_VAL" if include_identifier else ", NULL AS IDENT_VAL"

            sql = f"""
WITH SEARCH_TARGET AS (
    SELECT 
        t.[{col}] AS SEARCH_TEXT
        {id_select}
    FROM [{schema}].[{table}] t
),
MATCH_LOGIC AS (
    SELECT 
        SEARCH_TEXT,
        IDENT_VAL,
        (
            {case_expr}
        ) AS RAW_MATCHES
    FROM SEARCH_TARGET
)
SELECT 
    SEARCH_TEXT,
    IDENT_VAL,
    STUFF(RAW_MATCHES, 1, 1, '') AS MATCHED_FUNCTIONS
FROM MATCH_LOGIC
WHERE RAW_MATCHES <> '';
"""

            try:
                cursor.execute(sql)
                desc = [d[0] for d in cursor.description]

                for row in cursor.fetchall():
                    row_map = dict(zip(desc, row))

                    search_text = row_map.get("SEARCH_TEXT") or ""
                    matched_functions = (row_map.get("MATCHED_FUNCTIONS") or "").strip()

                    # Fetch identifier value properly
                    if include_identifier:
                        ident_name = identifier_col_name
                        ident_value = row_map.get("IDENT_VAL") or ""
                    else:
                        ident_name = ""
                        ident_value = ""

                    results.append({
                        "TABLE_NAME": table,
                        "COLUMN_NAME": col,
                        "MATCHED_FUNCTIONS": matched_functions,
                        "IDENTIFIER_NAME": ident_name,
                        col.upper(): search_text
                    })

            except Exception as e:
                results.append({"error": str(e), "table": table, "column": col})

    return results
'''
#final
'''
def fetch_all_functions_for_table_mssql(table: str):
    table = (table or "").strip().upper()
    if not table:
        return {"error": "Table is required."}

    allowed_pairs = load_allowed_table_columns()
    valid_columns = [col for (tbl, col) in allowed_pairs.keys() if tbl == table]
    if not valid_columns:
        return {"error": f"No allowed YAML columns found for table '{table}'."}

    results = []

    # Build CASE WHEN logic from MSSQL_FUNCTION_PATTERNS
    case_parts = []
    for func_key in MSSQL_FUNCTION_PATTERNS.keys():
        func_lower = func_key.lower()
        case_parts.append(
            f"CASE WHEN SEARCH_TEXT LIKE '%{func_lower}%' THEN ',{func_lower}' ELSE '' END"
        )

    case_expr = " +\n            ".join(case_parts)

    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        schema = _get_current_schema(cursor).upper()

        for col in sorted(valid_columns):

            identifier_col_name = allowed_pairs.get((table, col), "?")
            include_identifier = (
                isinstance(identifier_col_name, str)
                and identifier_col_name not in ("", "?")
                and identifier_col_name.upper() != col.upper()
            )

            # IMPORTANT: Include identifier column in SEARCH_TARGET + MATCH_LOGIC + final SELECT
            id_select = f", t.[{identifier_col_name}] AS IDENT_VAL" if include_identifier else ", NULL AS IDENT_VAL"

            sql = f"""
WITH SEARCH_TARGET AS (
    SELECT 
        t.[{col}] AS SEARCH_TEXT
        {id_select}
    FROM [{schema}].[{table}] t
),
MATCH_LOGIC AS (
    SELECT 
        SEARCH_TEXT,
        IDENT_VAL,
        (
            {case_expr}
        ) AS RAW_MATCHES
    FROM SEARCH_TARGET
)
SELECT 
    SEARCH_TEXT,
    IDENT_VAL,
    STUFF(RAW_MATCHES, 1, 1, '') AS MATCHED_FUNCTIONS
FROM MATCH_LOGIC
WHERE RAW_MATCHES <> '';
"""

            try:
                cursor.execute(sql)
                desc = [d[0] for d in cursor.description]

                for row in cursor.fetchall():
                    row_map = dict(zip(desc, row))

                    search_text = row_map.get("SEARCH_TEXT") or ""
                    matched_functions = (row_map.get("MATCHED_FUNCTIONS") or "").strip()

                    # Fetch identifier value properly
                    if include_identifier:
                        ident_name = identifier_col_name
                        ident_value = row_map.get("IDENT_VAL") or ""
                    else:
                        ident_name = ""
                        ident_value = ""

                    # --- Convert literal escape sequences into actual control characters ---
                    # --- CLEAN XML: remove all newlines and tabs and normalize spaces ---
                    cleaned_text = search_text or ""

                    if isinstance(cleaned_text, str):
                        # Remove actual newlines, tabs, carriage returns
                        cleaned_text = cleaned_text.replace("\r", " ")
                        cleaned_text = cleaned_text.replace("\n", " ")
                        cleaned_text = cleaned_text.replace("\t", " ")

                        # Remove *escaped* versions too
                        cleaned_text = cleaned_text.replace("\\r", " ")
                        cleaned_text = cleaned_text.replace("\\n", " ")
                        cleaned_text = cleaned_text.replace("\\t", " ")

                        # Collapse multiple spaces into one
                        cleaned_text = " ".join(cleaned_text.split())

                    else:
                        cleaned_text = ""


                    results.append({
                        "TABLE_NAME": table,
                        "COLUMN_NAME": col,
                        "MATCHED_FUNCTIONS": matched_functions,
                        "IDENTIFIER_NAME": ident_name,
                        col.upper(): cleaned_text
                    })

            except Exception as e:
                results.append({"error": str(e), "table": table, "column": col})

    return results'''
    
#final2
'''
def fetch_all_functions_for_table_mssql(table: str):
    table = (table or "").strip().upper()
    if not table:
        return {"error": "Table name is required"}

    allowed_pairs = load_allowed_table_columns()

    columns = [
        (tbl, col, ident_col)
        for (tbl, col), ident_col in allowed_pairs.items()
        if tbl.upper() == table
    ]

    if not columns:
        return {"error": f"No allowed YAML columns found for table '{table}'"}

    results = []

    with get_mssql_connection() as conn:
        cursor = conn.cursor(as_dict=True)

        for tbl, col, ident_col in columns:

            sql = f"""
            WITH SEARCH_TARGET AS (
                SELECT CAST({col} AS VARCHAR(MAX)) AS SEARCH_TEXT
                FROM {tbl}
            ),
            MATCH_LOGIC AS (
                SELECT
                    SEARCH_TEXT,
                    (
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%nolock%'            THEN ',nolock'            ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%cast%'              THEN ',cast'              ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%year%'              THEN ',year'              ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%current_date%'      THEN ',current_date'      ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%convert%'           THEN ',convert'           ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%datepart%'          THEN ',datepart'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%current_timestamp%' THEN ',current_timestamp' ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%top%'               THEN ',top'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%sys%'               THEN ',sys'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%dbo%'               THEN ',dbo'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%identity%'          THEN ',identity'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%row_number%'        THEN ',row_number'        ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%newid%'             THEN ',newid'             ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%getdate%'           THEN ',getdate'           ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%getutcdate%'        THEN ',getutcdate'        ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%dateadd%'           THEN ',dateadd'           ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%datediff%'          THEN ',datediff'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%isnull%'            THEN ',isnull'            ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%charindex%'         THEN ',charindex'         ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%patindex%'          THEN ',patindex'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%substring%'         THEN ',substring'         ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%len%'               THEN ',len'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%left%'              THEN ',left'              ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%right%'             THEN ',right'             ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%stuff%'             THEN ',stuff'             ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%string_agg%'        THEN ',string_agg'        ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%xml%'               THEN ',xml'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%isnumeric%'         THEN ',isnumeric'         ELSE '' END +
                        CASE WHEN SEARCH_TEXT LIKE '%+%'                        THEN ',+'                 ELSE '' END
                    ) AS RAW_MATCHES
                FROM SEARCH_TARGET
            )
            SELECT
                SEARCH_TEXT,
                STUFF(RAW_MATCHES, 1, 1, '') AS MATCHED_FUNCTIONS
            FROM MATCH_LOGIC
            WHERE RAW_MATCHES <> ''
            """

            cursor.execute(sql)

            for row in cursor.fetchall():
                cleaned_text = row["SEARCH_TEXT"].strip() if row["SEARCH_TEXT"] else ""

                results.append({
                    "TABLE_NAME": table,
                    "COLUMN_NAME": col,
                    "MATCHED_FUNCTIONS": row["MATCHED_FUNCTIONS"],
                    # ✅ EXACTLY from YAML
                    "IDENTIFIER_NAME": ident_col,
                    col.upper(): cleaned_text
                })

    return results
'''
#final4
def fetch_all_functions_for_table_mssql(table: str):
    table = (table or "").strip().upper()
    if not table:
        return {"error": "Table name is required"}

    allowed_pairs = load_allowed_table_columns()

    columns = [
        (tbl, col, ident_col)
        for (tbl, col), ident_col in allowed_pairs.items()
        if tbl.upper() == table
    ]

    if not columns:
        return {"error": f"No allowed YAML columns found for table '{table}'"}

    results = []

    with get_mssql_connection() as conn:
        cursor = conn.cursor(as_dict=True)

        for tbl, col, ident_col in columns:

            # ✅ Handle multiple identifier columns (OBJECTNAME and ATTRIBUTENAME)
            ident_cols = [c.strip() for c in ident_col.replace("AND", ",").replace("and", ",").split(",")]

            ident_select = ", ".join(ident_cols)
            ident_json = " + ',' + ".join([f"ISNULL(CAST({c} AS VARCHAR(255)),'')" for c in ident_cols])

            sql = f"""
            WITH SEARCH_TARGET AS (
                SELECT
                    CAST({col} AS VARCHAR(MAX)) AS SEARCH_TEXT,
                    {ident_select}
                FROM {tbl}
            ),
            MATCH_LOGIC AS (
                SELECT
                    SEARCH_TEXT,
                    {ident_json} AS IDENTIFIER_VALUE,
                    (
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%nolock%'            THEN ',nolock'            ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%cast%'              THEN ',cast'              ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%year%'              THEN ',year'              ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%current_date%'      THEN ',current_date'      ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%convert%'           THEN ',convert'           ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%datepart%'          THEN ',datepart'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%current_timestamp%' THEN ',current_timestamp' ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '% top %'              THEN ',top'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%sys.%'              THEN ',sys'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%dbo%'               THEN ',dbo'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%identity%'          THEN ',identity'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%row_number%'        THEN ',row_number'        ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%newid%'             THEN ',newid'             ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%getdate%'           THEN ',getdate'           ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%getutcdate%'        THEN ',getutcdate'        ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%dateadd%'           THEN ',dateadd'           ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%datediff%'          THEN ',datediff'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%isnull%'            THEN ',isnull'            ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%charindex%'         THEN ',charindex'         ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%patindex%'          THEN ',patindex'          ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%substring%'         THEN ',substring'         ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%len%'               THEN ',len'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%left(%'             THEN ',left'              ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%right%'             THEN ',right'             ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%stuff%'             THEN ',stuff'             ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%string_agg%'        THEN ',string_agg'        ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%xml%'               THEN ',xml'               ELSE '' END +
                        CASE WHEN LOWER(SEARCH_TEXT) LIKE '%isnumeric%'         THEN ',isnumeric'         ELSE '' END +
                        CASE WHEN SEARCH_TEXT LIKE '%+%'                        THEN ',+'                 ELSE '' END
                    ) AS RAW_MATCHES
                FROM SEARCH_TARGET
            )
            SELECT
                SEARCH_TEXT,
                IDENTIFIER_VALUE,
                STUFF(RAW_MATCHES, 1, 1, '') AS MATCHED_FUNCTIONS
            FROM MATCH_LOGIC
            WHERE RAW_MATCHES <> ''
            """

            cursor.execute(sql)

            for row in cursor.fetchall():
                cleaned_text = row["SEARCH_TEXT"].strip() if row["SEARCH_TEXT"] else ""

                results.append({
                    "TABLE_NAME": table,
                    "COLUMN_NAME": col,
                    "MATCHED_FUNCTIONS": row["MATCHED_FUNCTIONS"],
                    "IDENTIFIER_NAME": ident_col,              # from YAML
                    "IDENTIFIER_VALUE": row["IDENTIFIER_VALUE"],  # ✅ actual value
                    col.upper(): cleaned_text
                })

    return results


    
 



def convert_all_functions_for_table_mssql(table: str):
    """
    Convert ALL embedded SQL statements for a given MSSQL table.

    Uses:
      - fetch_all_functions_for_table_mssql(table)   # your working fetcher
      - call_mssql_model(sql_string)                 # deterministic + LLM fallback

    Returns list of dicts like:
        {
            "TABLE_NAME","COLUMN_NAME","IDENTIFIER_NAME","IDENTIFIER_VALUE",
            "MATCHED_FUNCTIONS","ORIGINAL_SQL","CONVERTED_SQL"
        }
    """
    import logging

    # import the model caller lazily to avoid circular imports
    try:
        from services.embedded_sql_services.watsonx_emb_sql_mssql import call_mssql_model
    except Exception as e:
        logging.exception("Failed to import call_mssql_model")
        return {"error": "Internal import error: call_mssql_model not available", "detail": str(e)}

    # fetch helper is in the same module (you said it's working), so call it directly
    try:
        fetched = fetch_all_functions_for_table_mssql(table)
    except Exception as e:
        logging.exception("Error calling fetch_all_functions_for_table_mssql")
        return {"error": "Error fetching rows", "detail": str(e)}

    # propagate fetch error structure
    if isinstance(fetched, dict) and "error" in fetched:
        return fetched

    results = []
    for row in fetched:
        try:
            # defensive reads
            table_name = row.get("TABLE_NAME", "") if isinstance(row, dict) else ""
            column = row.get("COLUMN_NAME", "") if isinstance(row, dict) else ""
            ident_name = row.get("IDENTIFIER_NAME", "") if isinstance(row, dict) else ""
            ident_value = row.get("IDENTIFIER_VALUE", "") if isinstance(row, dict) else ""
            matched = row.get("MATCHED_FUNCTIONS", "") if isinstance(row, dict) else ""

            # SQL text is stored under column.upper() per your fetcher
            sql_text = ""
            if isinstance(row, dict):
                sql_text = row.get(column.upper(), "") or row.get("ORIGINAL_SQL", "") or ""

            if not sql_text:
                results.append({
                    "TABLE_NAME": table_name,
                    "COLUMN_NAME": column,
                    "IDENTIFIER_NAME": ident_name,
                    #"IDENTIFIER_VALUE": ident_value,
                    "MATCHED_FUNCTIONS": matched,
                    "ORIGINAL_SQL": sql_text,
                    "CONVERTED_SQL": "",
                    "error": "no SQL text found for this row"
                })
                continue

            # convert
            try:
                converted = call_mssql_model(sql_text)
            except Exception as e:
                logging.exception("Error converting SQL text")
                converted = f"__conversion_error__: {str(e)}"

            results.append({
                "TABLE_NAME": table_name,
                "COLUMN_NAME": column,
                "IDENTIFIER_NAME": ident_name,
                #"IDENTIFIER_VALUE": ident_value,
                "MATCHED_FUNCTIONS": matched,
                "ORIGINAL_SQL": sql_text,
                "CONVERTED_SQL": converted,
            })

        except Exception as e:
            logging.exception("Unhandled error while processing a fetched row")
            results.append({"error": "row processing error", "detail": str(e), "row": row})

    return results




def fetch_all_mssql_schemas() -> List[str]:
    """Fetch all MSSQL schemas (for dropdowns, debugging, etc.)"""
    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sys.schemas")
        return [row[0] for row in cursor.fetchall()]