# services/embedded_sql_services/embedded_services.py
import os
import oracledb
from typing import List, Dict, Any, Tuple
from connections.oracle_connection import get_oracle_connection
from utils.helper.config_loader import load_yaml_config

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "config", "embedded_sql.yml")
CONFIG = load_yaml_config(CONFIG_PATH)

# New dict keyed by (table, column) with value as identifier_column_name
ALLOWED_TABLE_COLUMNS: Dict[Tuple[str, str], str] = {
    (entry["table"].upper(), entry["column"].upper()): entry.get("identifier_column_name", "?")
    for entry in CONFIG.get("allowed_table_columns", [])
}


def load_allowed_table_columns() -> Dict[Tuple[str, str], str]:
    """Return allowed table-column pairs with their identifier column names"""
    return ALLOWED_TABLE_COLUMNS


def fetch_existing_table_columns() -> List[Dict[str, str]]:
    with get_oracle_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') FROM dual")
        schema_row = cursor.fetchone()
        if not schema_row or not schema_row[0]:
            raise RuntimeError("Unable to determine CURRENT_SCHEMA from Oracle.")
        schema = str(schema_row[0]).strip().upper()
        allowed_pairs_with_id = load_allowed_table_columns()
        allowed_tables = {tbl for (tbl, _) in allowed_pairs_with_id.keys()}
        if not allowed_tables:
            return []
        in_clause = "(" + ",".join(f"'{tbl}'" for tbl in sorted(allowed_tables)) + ")"
        query = f"""
            SELECT table_name, column_name
            FROM all_tab_columns
            WHERE owner = :schema
              AND table_name IN {in_clause}
        """
        cursor.execute(query, {"schema": schema})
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


def fetch_matching_rows(table: str, function_name: str) -> List[Dict[str, Any]] | Dict[str, str]:
    table = (table or "").strip().upper()
    function_name = (function_name or "").strip()
    if not table:
        return {"error": "Table is required."}
    if not function_name:
        return {"error": "function_name is required."}
    with get_oracle_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') FROM dual")
        schema_row = cursor.fetchone()
        if not schema_row or not schema_row[0]:
            return {"error": "Unable to determine CURRENT_SCHEMA from Oracle."}
        schema = str(schema_row[0]).strip().upper()
        allowed_pairs_with_id = load_allowed_table_columns()
        valid_columns = [col for (tbl, col) in allowed_pairs_with_id.keys() if tbl == table]
        if not valid_columns:
            return {"error": f"Table '{table}' is not allowed or has no allowed columns."}
        result: List[Dict[str, Any]] = []
        for col in sorted(valid_columns):
            identifier_col = allowed_pairs_with_id.get((table, col), "?")
            # Build SELECT list
            select_columns = f't."{col}"'
            # Add identifier column if known and not '?', else handle accordingly
            if identifier_col and identifier_col != "?" and identifier_col.upper() != col.upper():
                select_columns += f', t."{identifier_col}"'
            try:
                query = f'''
                    SELECT :table_name AS table_name,
                           :column_name AS column_name,
                           {select_columns}
                    FROM "{schema}"."{table}" t
                    WHERE UPPER(t."{col}") LIKE UPPER(:pattern)
                    FETCH FIRST 100 ROWS ONLY
                '''
                cursor.execute(
                    query,
                    {
                        "pattern": f"%{function_name}%",
                        "table_name": table,
                        "column_name": col,
                    },
                )
                columns = [desc[0] for desc in cursor.description]
                for row in cursor.fetchall():
                    row_dict = dict(zip(columns, row))
                    # If identifier column missing in row_dict (because '?'), add '?'
                    if identifier_col == "?" or identifier_col.upper() == col.upper():
                        row_dict["IDENTIFIER_VALUE"] = "?"
                    else:
                        # identifier_col value is included automatically as per select_columns
                        idx = columns.index(identifier_col)
                        row_dict["IDENTIFIER_VALUE"] = row[idx]
                    result.append(row_dict)
            except Exception as e:
                result.append({"error": str(e), "column": col})
        return result


'''def _collapse_to_single_line(text: str) -> str:
    """Convert text to single-line by removing newlines/tabs and collapsing spaces."""
    if not isinstance(text, str):
        return ""
    # Replace CR/LF/TAB and escaped versions with a space, then collapse multiple spaces
    text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = text.replace("\\r", " ").replace("\\n", " ").replace("\\t", " ")
    return " ".join(text.split())
'''
def _collapse_to_single_line(text: str) -> str:
    """Convert text to single-line by removing newlines/tabs and collapsing spaces.

    Accepts str *or* Oracle LOB objects (calls .read()) and returns a safe single-line string.
    """
    # handle None early
    if text is None:
        return ""

    # If Oracle returned a LOB object, convert to string
    # oracledb LOB objects expose .read(); other DB drivers may differ.
    if hasattr(text, "read"):
        try:
            text = text.read()
        except Exception:
            # fallback to str() if read() fails for any reason
            text = str(text)

    # ensure we are working with a string
    if not isinstance(text, str):
        try:
            text = str(text)
        except Exception:
            return ""

    # Replace CR/LF/TAB and escaped versions with a space, then collapse multiple spaces
    text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = text.replace("\\r", " ").replace("\\n", " ").replace("\\t", " ")

    return " ".join(text.split())


def fetch_all_functions_for_table_oracle(table: str) -> List[Dict[str, Any]] | Dict[str, str]:
    """
    Scan YAML-allowed columns for the given Oracle table and detect Oracle functions
    using the provided CTE + REGEXP_LIKE / CASE WHEN pattern.
    Returns list of dicts with:
      - TABLE_NAME
      - COLUMN_NAME
      - MATCHED_FUNCTIONS (comma-separated)
      - IDENTIFIER_NAME
      - IDENTIFIER_VALUE
      - <COLUMN_NAME> (uppercased) -> cleaned single-line value
    """
    table = (table or "").strip().upper()
    if not table:
        return {"error": "Table is required."}

    allowed_pairs = load_allowed_table_columns()
    valid_columns = [col for (tbl, col) in allowed_pairs.keys() if tbl == table]
    if not valid_columns:
        return {"error": f"No allowed YAML columns found for table '{table}'."}

    # Oracle-specific function patterns (as per provided SQL)
    oracle_funcs = [
        "substr", "to_date", "trunc", "varchar2", "null", "dual", " cte ",
        "COALESCE", ">=", "<=", "!=", "sysdate", "rownum", "connect"
    ]

    # Build CASE WHEN expression list exactly like the user provided SQL (TRIM(BOTH ',' FROM ...))
    case_parts = []
    for f in oracle_funcs:
        patt_esc = f.replace("'", "''")
        case_parts.append(f"CASE WHEN REGEXP_LIKE(SEARCH_TEXT, '{patt_esc}', 'i') THEN '{patt_esc},' ELSE NULL END")
    case_expr = " ||\n        ".join(case_parts)

    # Build regex alternation for WHERE clause (as provided)
    regex_alt = "|".join([f if f in (">=", "<=", "!=") else f for f in oracle_funcs])

    results: List[Dict[str, Any]] = []

    with get_oracle_connection() as conn:
        cursor = conn.cursor()
        # Determine current schema
        cursor.execute("SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') FROM dual")
        schema_row = cursor.fetchone()
        if not schema_row or not schema_row[0]:
            return {"error": "Unable to determine CURRENT_SCHEMA from Oracle."}
        schema = str(schema_row[0]).strip().upper()

        for col in sorted(valid_columns):
            identifier_col_name = allowed_pairs.get((table, col), "?")
            wants_identifier = (
                isinstance(identifier_col_name, str)
                and identifier_col_name not in ("", "?")
                and identifier_col_name.upper() != col.upper()
            )

            # Verify identifier column exists in this schema.table
            include_identifier = False
            if wants_identifier:
                try:
                    meta_q = """
                        SELECT 1
                        FROM all_tab_columns
                        WHERE owner = :owner
                          AND table_name = :table_name
                          AND column_name = :col_name
                    """
                    cursor.execute(meta_q, {"owner": schema, "table_name": table, "col_name": identifier_col_name})
                    if cursor.fetchone():
                        include_identifier = True
                except Exception:
                    include_identifier = False

            id_select = f', t."{identifier_col_name}" AS IDENT_VAL' if include_identifier else ', NULL AS IDENT_VAL'

            # Compose Oracle SQL using user template exactly
            sql = f'''
WITH SEARCH_TARGET AS (
    SELECT t."{col}" AS SEARCH_TEXT
    {id_select}
    FROM "{schema}"."{table}" t
)
SELECT
    SEARCH_TEXT,
    IDENT_VAL,
    TRIM(BOTH ',' FROM
        {case_expr}
    ) AS MATCHED_FUNCTIONS
FROM SEARCH_TARGET
WHERE REGEXP_LIKE(SEARCH_TEXT, '{regex_alt}', 'i')
''' 
            try:
                cursor.execute(sql)
                desc = [d[0] for d in cursor.description]
                rows = cursor.fetchall()
                for row in rows:
                    row_map = dict(zip(desc, row))
                    raw_text = row_map.get("SEARCH_TEXT") or ""
                    cleaned = _collapse_to_single_line(raw_text)

                    if include_identifier:
                        ident_name = identifier_col_name
                        ident_value = row_map.get("IDENT_VAL") or ""
                    else:
                        ident_name = ""
                        ident_value = ""

                    matched_funcs = (row_map.get("MATCHED_FUNCTIONS") or "").strip()

                    results.append({
                        "TABLE_NAME": table,
                        "COLUMN_NAME": col,
                        "MATCHED_FUNCTIONS": matched_funcs,
                        "IDENTIFIER_NAME": ident_name,
                        "IDENTIFIER_VALUE": ident_value,
                        col.upper(): cleaned
                    })

            except Exception as e:
                results.append({"error": str(e), "table": table, "column": col})

    return results

def convert_all_functions_for_table_oracle(table: str):
    """
    Convert ALL embedded SQL statements for a given Oracle table.
    Uses:
        - fetch_all_functions_for_table_oracle(table)
        - call_model(sql_string)
    Returns list of:
        {
            TABLE_NAME,
            COLUMN_NAME,
            IDENTIFIER_NAME,
            IDENTIFIER_VALUE,
            MATCHED_FUNCTIONS,
            ORIGINAL_SQL,
            CONVERTED_SQL
        }
    """
    from services.embedded_sql_services.watsonx_emb_sql import call_model

    fetched = fetch_all_functions_for_table_oracle(table)

    if isinstance(fetched, dict) and "error" in fetched:
        return fetched
    
    results = []

    for row in fetched:
        table_name = row["TABLE_NAME"]
        column = row["COLUMN_NAME"]
        ident_name = row.get("IDENTIFIER_NAME", "")
        ident_value = row.get("IDENTIFIER_VALUE", "")
        matched = row.get("MATCHED_FUNCTIONS", "")

        # The text is stored under the COLUMN_NAME uppercased
        sql_text = row.get(column.upper(), "")

        # Convert using your existing function
        converted = call_model(sql_text)

        results.append({
            "TABLE_NAME": table_name,
            "COLUMN_NAME": column,
            "IDENTIFIER_NAME": ident_name,
            "IDENTIFIER_VALUE": ident_value,
            "MATCHED_FUNCTIONS": matched,
            "ORIGINAL_SQL": sql_text,
            "CONVERTED_SQL": converted,
        })

    return results



def fetch_all_schemas() -> List[str]:
    """Fetch all Oracle schemas"""
    with get_oracle_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT USERNAME FROM ALL_USERS")
        return [row[0] for row in cursor.fetchall()]