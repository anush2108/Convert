# services/embedded_sql_services/watsonx_emb_sql.py
import re
import logging
import sys
import os

from ibm_watsonx_ai.foundation_models import ModelInference
from ibm_watsonx_ai import Credentials
from dotenv import load_dotenv

load_dotenv()

# ====== Credentials ======
WATSONX_URL = os.getenv("WATSONX_URL")
WATSONX_API_KEY = os.getenv("WATSONX_API_KEY")
WATSONX_PROJECT_ID = os.getenv("WATSONX_PROJECT_ID")
WATSONX_MODEL_ID = os.getenv("WATSONX_MODEL_ID")

_model_instance = None
conversation_history = []

# ====== Function lists (Oracle + placeholder for MSSQL) ======
# Raw Oracle function/operator list (for UI, reference, etc.)
ORACLE_FUNCTIONS = [
    "substr",
    "to_date",
    "to_timestamp",
    "trunc",
    "varchar2",
    "null",
    "NULL",
    "dual",
    " cte ",
    "COALESCE",
    "> =",
    "< =",
    "! =",
    "sysdate",
    "rownum",
    "connect",
]

# Pattern map used when SEARCHING embedded SQL text in Oracle
# key: normalized function name (lowercased & trimmed)
# value: pattern to use in a LIKE '%pattern%' search
ORACLE_FUNCTION_PATTERNS = {
    "substr": "SUBSTR(",
    "to_date": "TO_DATE(",
    "to_timestamp": "TO_TIMESTAMP(",
    "trunc": "TRUNC(",
    "varchar2": "VARCHAR2",
    # Treat any "null"/"NULL" search as generic NULL usage
    "null": " NULL ",
    "dual": " DUAL ",
    # " cte " in list => CTE usually appears as "WITH <name> AS ( ... )"
    "cte": "WITH ",
    "coalesce": "COALESCE(",
    # Operators with spaces in your list normalize to canonical form
    "> =": ">=",
    "< =": "<=",
    "! =": "!=",
    "sysdate": "SYSDATE",
    "rownum": "ROWNUM",
    # CONNECT usually shows up in CONNECT BY queries
    "connect": "CONNECT BY",
}

# Placeholder – you can fill this when you wire MSSQL later
MSSQL_FUNCTIONS = [
    # Example / future use:
    # "nolock", "NOLOCK", "cast", "CAST", ...
]

# ====== Deterministic regex rules ======
ORACLE_TO_DB2_RULES = {
    # NVL / NVL2
    r"\bNVL\s*\(": "COALESCE(",
    r"\bNVL2\s*\(": "__NVL2__(",

    # Dates / timestamps
    r"\bSYSDATE\b": "CURRENT DATE",
    r"\bSYSTIMESTAMP\b": "CURRENT TIMESTAMP",
    r"\bTO_TIMESTAMP\s*\(": "__TO_TIMESTAMP__(",

    # We normalize TO_DATE / TO_CHAR with helpers below
    r"\bTO_DATE\s*\(": "__TO_DATE__(",
    r"\bTO_CHAR\s*\(": "__TO_CHAR__(",

    # DUAL
    r"\bFROM\s+DUAL\b": "FROM SYSIBM.SYSDUMMY1",

    # Oracle (+) outer-join marker (handled later)
    r"\(\+\)": "__ORA_OUTER__",

    # TRUNC(date_expr[, fmt]) -> we piggyback on TO_DATE logic to end as DATE(...)
    r"\bTRUNC\s*\(": "__TO_DATE__(",

    # VARCHAR2 type name
    r"\bVARCHAR2\b": "VARCHAR",

    # Spaced comparison operators
    r">\s*=": ">=",
    r"<\s*=": "<=",
    r"!\s*=": "<>",
}

# Post-normalization
POST_NORMALIZE_RULES = {
    r"__NVL2__\s*\(\s*([^,]+)\s*,\s*([^,]+)\s*,\s*([^)]+)\)": r"(CASE WHEN \1 IS NOT NULL THEN \2 ELSE \3 END)",
    # If someone uses CURRENT DATE - col  -> ensure DATE(col)
    r"(CURRENT\s+DATE)\s*-\s*(?!DATE\()([a-zA-Z_][\w]*)": r"\1 - DATE(\2)",
    r"__ORA_OUTER__": "",   # placeholder removal (we'll handle outer joins separately)
    r"__TO_DATE__\s*\(": "TO_DATE(",
    r"__TO_CHAR__\s*\(": "TO_CHAR(",
    
}

ORACLE_TO_DB2_FORMAT_MAP = {
    "YYYY": "YYYY",
    "YY": "YY",
    "MM": "MM",
    "MON": "MON",
    "MONTH": "MONTH",
    "DD": "DD",
    "HH24": "HH24",
    "HH12": "HH12",
    "MI": "MI",
    "SS": "SS",
}


# ---------- Helpers ----------
def strip_code_fences(text: str) -> str:
    """Remove ``` fences if present."""
    text = re.sub(r"^\s*```[a-zA-Z0-9]*\s*", "", text)
    text = re.sub(r"\n?\s*```\s*$", "", text)
    return text.strip()


def apply_rules(sql: str, rules: dict) -> str:
    for pattern, repl in rules.items():
        sql = re.sub(pattern, repl, sql, flags=re.IGNORECASE)
    return sql


def _map_format_tokens(fmt: str) -> str:
    tokens = re.findall(r"[A-Za-z]+|[^A-Za-z]", fmt)
    return "".join(ORACLE_TO_DB2_FORMAT_MAP.get(t.upper(), t) for t in tokens)


def _to_date_repl(m: re.Match) -> str:
    """
    TO_DATE rules:
      - TO_DATE(str, fmt) -> TIMESTAMP_FORMAT / DATE(TIMESTAMP_FORMAT)
      - TO_DATE(expr) -> DATE(expr)
    """
    args = m.group(1)
    parts = [p.strip() for p in re.split(r",(?![^']*')", args)]
    if len(parts) == 1:
        # TO_DATE(expr) -> DATE(expr)
        return f"DATE({parts[0]})"
    fmt = parts[1].strip().strip("'").strip('"')
    mapped = _map_format_tokens(fmt)
    if any(tok in mapped for tok in ("HH", "HH12", "HH24", "MI", "SS")):
        # Datetime pattern
        return f"TIMESTAMP_FORMAT({parts[0]}, '{mapped}')"
    # Date-only pattern
    return f"DATE(TIMESTAMP_FORMAT({parts[0]}, '{mapped}'))"


def _to_char_repl(m: re.Match) -> str:
    """
    TO_CHAR -> VARCHAR_FORMAT
    """
    args = m.group(1)
    parts = [p.strip() for p in re.split(r",(?![^']*')", args)]
    if len(parts) >= 2:
        fmt = parts[1].strip().strip("'").strip('"')
        mapped = _map_format_tokens(fmt)
        return f"VARCHAR_FORMAT({parts[0]}, '{mapped}')"
    return f"VARCHAR_FORMAT({args})"

#fuction for to_timestamp
def _to_timestamp_repl(m: re.Match) -> str:
    """
    TO_TIMESTAMP rules:
      - TO_TIMESTAMP(expr) -> TIMESTAMP(expr)
      - TO_TIMESTAMP(expr, fmt) -> TIMESTAMP_FORMAT(expr, mapped_fmt)
    """
    args = m.group(1)
    parts = [p.strip() for p in re.split(r",(?![^']*')", args)]

    # TO_TIMESTAMP(expr)
    if len(parts) == 1:
        return f"TIMESTAMP({parts[0]})"

    # TO_TIMESTAMP(expr, fmt)
    fmt = parts[1].strip().strip("'").strip('"')
    mapped = _map_format_tokens(fmt)
    return f"TIMESTAMP_FORMAT({parts[0]}, '{mapped}')"



def normalize_to_date_and_to_char(sql: str) -> str:
    sql = re.sub(r"\bTO_DATE\s*\(\s*(.*?)\s*\)", _to_date_repl, sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bTO_CHAR\s*\(\s*(.*?)\s*\)", _to_char_repl, sql, flags=re.IGNORECASE)
    sql = re.sub(r"\b__TO_TIMESTAMP__\s*\(\s*(.*?)\s*\)", _to_timestamp_repl, sql, flags=re.IGNORECASE) 

    return sql


def apply_null_normalization(sql: str) -> str:
    """
    Normalize NULL checks for Oracle → Db2:

      1) col IS NOT NULL
         -> NULLIF(col,'') IS NOT NULL

      2) col IS NULL OR col = ''
         -> (NULLIF(col,'') IS NULL OR col = '')

      3) col IS NULL
         -> NULLIF(col,'') IS NULL

    Works for:
      - columns:       renewaldate
      - table columns: t.renewaldate
      - bind vars:     :CLASSSTRUCTUREID
    """
    # identifier: :BINDVAR, COL, T.COL
    identifier_pattern = r"\:?[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)?"

    # ---- (2) X IS NULL OR X = ''  ----
    def repl_null_or(m: re.Match) -> str:
        col = m.group(1)
        return f"(NULLIF({col},'') IS NULL OR {col} = '')"

    sql = re.sub(
        rf"({identifier_pattern})\s+IS\s+NULL\s+OR\s+\1\s*=\s*''",
        repl_null_or,
        sql,
        flags=re.IGNORECASE,
    )

    # ---- (1) X IS NOT NULL ----
    def repl_not_null(m: re.Match) -> str:
        col = m.group(1)
        return f"NULLIF({col},'') IS NOT NULL"

    sql = re.sub(
        rf"({identifier_pattern})\s+IS\s+NOT\s+NULL",
        repl_not_null,
        sql,
        flags=re.IGNORECASE,
    )

    # ---- (3) plain X IS NULL ----
    def repl_is_null(m: re.Match) -> str:
        col = m.group(1)
        return f"NULLIF({col},'') IS NULL"

    sql = re.sub(
        rf"({identifier_pattern})\s+IS\s+NULL\b",
        repl_is_null,
        sql,
        flags=re.IGNORECASE,
    )

    return sql


# ----- Sequence rules (preserve sequence name) -----
def apply_sequence_rules(sql: str) -> str:
    # schema.seq.NEXTVAL  -> NEXT VALUE FOR schema.seq
    sql = re.sub(
        r"([A-Za-z_][\w\.]*)\.NEXTVAL\b",
        lambda m: f"NEXT VALUE FOR {m.group(1)}",
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(
        r"([A-Za-z_][\w\.]*)\.CURRVAL\b",
        lambda m: f"PREVIOUS VALUE FOR {m.group(1)}",
        sql,
        flags=re.IGNORECASE,
    )
    return sql


# ----- Outer join fixer for Oracle (+) ----- #
def fix_oracle_outer_join(sql: str) -> str:
    """
    Convert simple Oracle (+) outer join patterns into LEFT JOIN form.
    This implementation focuses on the common two-table pattern:
      FROM t1 a, t2 b WHERE a.col = b.col(+)
    -> FROM t1 a LEFT JOIN t2 b ON a.col = b.col
    """
    original_sql = sql

    # locate FROM ... (end at WHERE / GROUP / ORDER / UNION / FETCH / LIMIT / ;)
    from_search = re.search(r"\bFROM\b", sql, flags=re.IGNORECASE)
    if not from_search:
        return sql

    start_idx = from_search.end()
    # find end of from clause
    next_clause = re.search(
        r"\b(WHERE|GROUP\s+BY|HAVING|ORDER\s+BY|UNION|FETCH|LIMIT)\b",
        sql[start_idx:],
        flags=re.IGNORECASE,
    )
    if next_clause:
        from_part = sql[start_idx : start_idx + next_clause.start()]
        rest = sql[start_idx + next_clause.start() :]
    else:
        from_part = sql[start_idx:]
        rest = ""

    # split table list (simple split on commas outside parentheses)
    tables = [t.strip() for t in re.split(r",\s*(?![^()]*\))", from_part) if t.strip()]

    # Build alias->table mapping (preserve table text)
    alias_map = {}  # alias -> table_text
    alias_order = []  # preserve order
    for entry in tables:
        tokens = re.split(r"\s+", entry)
        if len(tokens) == 1:
            tbl = tokens[0]
            alias = tokens[0]
        else:
            if len(tokens) >= 3 and tokens[-2].upper() == "AS":
                alias = tokens[-1]
                tbl = " ".join(tokens[:-2])
            else:
                alias = tokens[-1]
                tbl = " ".join(tokens[:-1])
        alias_map[alias] = tbl
        alias_order.append((alias, tbl))

    # find all equality conditions with (+) in the whole SQL (works if they appear in WHERE)
    plus_matches = list(
        re.finditer(r"([A-Za-z_][\w]*)\s*\.\s*([A-Za-z_][\w]*)\s*\(\+\)", sql)
    )
    if not plus_matches:
        return sql

    if len(alias_order) >= 2:
        for m in plus_matches:
            plus_alias = m.group(1)
            plus_col = m.group(2)

            eq_pattern_right = re.compile(
                r"([A-Za-z_][\w]*)\s*\.\s*([A-Za-z_][\w]*)\s*=\s*%s\s*\.\s*%s\(\+\)"
                % (re.escape(plus_alias), re.escape(plus_col)),
                flags=re.IGNORECASE,
            )
            eq_pattern_left = re.compile(
                r"%s\s*\.\s*%s\(\+\)\s*=\s*([A-Za-z_][\w]*)\s*\.\s*([A-Za-z_][\w]*)"
                % (re.escape(plus_alias), re.escape(plus_col)),
                flags=re.IGNORECASE,
            )
            eq_match = eq_pattern_right.search(sql) or eq_pattern_left.search(sql)
            if not eq_match:
                eq_match2 = re.search(
                    r"([A-Za-z_][\w]*)\s*\.\s*([A-Za-z_][\w]*)\s*=\s*([A-Za-z_][\w]*)\s*\.\s*([A-Za-z_][\w]*)\(\+\)",
                    sql,
                )
                if eq_match2:
                    left_alias, left_col, right_alias, right_col = eq_match2.groups()
                else:
                    continue
            else:
                if eq_pattern_right.search(sql):
                    other_alias, other_col = eq_match.group(1), eq_match.group(2)
                    left_alias, left_col = other_alias, other_col
                    right_alias, right_col = plus_alias, plus_col
                else:
                    other_alias, other_col = eq_match.group(1), eq_match.group(2)
                    left_alias, left_col = other_alias, other_col
                    right_alias, right_col = plus_alias, plus_col

            if left_alias in alias_map and right_alias in alias_map:
                left_tbl = alias_map[left_alias]
                right_tbl = alias_map[right_alias]

                new_from = (
                    f"FROM {left_tbl} {left_alias} LEFT JOIN {right_tbl} {right_alias} "
                    f"ON {left_alias}.{left_col} = {right_alias}.{right_col}"
                )
                used_aliases = {left_alias, right_alias}

                remaining = []
                for a, t in alias_order:
                    if a not in used_aliases:
                        remaining.append(f"{t} {a}")

                if remaining:
                    new_from = new_from + ", " + ", ".join(remaining)

                cond_variants = [
                    rf"{re.escape(left_alias)}\s*\.\s*{re.escape(left_col)}\s*=\s*{re.escape(right_alias)}\s*\.\s*{re.escape(right_col)}\s*\(\+\)",
                    rf"{re.escape(right_alias)}\s*\.\s*{re.escape(right_col)}\s*\(\+\)\s*=\s*{re.escape(left_alias)}\s*\.\s*{re.escape(left_col)}",
                ]
                new_where = sql
                for cv in cond_variants:
                    new_where = re.sub(
                        rf"(\s*\bAND\b\s*)?{cv}(\s*\bAND\b\s*)?",
                        " ",
                        new_where,
                        flags=re.IGNORECASE,
                    )

                pre_from = sql[: from_search.start()]
                next_clause2 = re.search(
                    r"\b(WHERE|GROUP\s+BY|HAVING|ORDER\s+BY|UNION|FETCH|LIMIT)\b",
                    sql[from_search.end() :],
                    flags=re.IGNORECASE,
                )
                if next_clause2:
                    rest_after_from = sql[from_search.end() + next_clause2.start() :]
                else:
                    rest_after_from = ""

                final_sql = (pre_from + new_from + " " + rest_after_from).strip()
                where_match = re.search(
                    r"\bWHERE\b(.*)", new_where, flags=re.IGNORECASE | re.DOTALL
                )
                if where_match:
                    remaining_where = where_match.group(1).strip()
                    remaining_where = re.sub(
                        r"^\s*(AND|OR)\s+",
                        "",
                        remaining_where,
                        flags=re.IGNORECASE,
                    )
                    remaining_where = re.sub(
                        r"\s+(AND|OR)\s*$",
                        "",
                        remaining_where,
                        flags=re.IGNORECASE,
                    )
                    if remaining_where:
                        final_sql = pre_from + new_from + " WHERE " + remaining_where
                    else:
                        final_sql = pre_from + new_from
                else:
                    final_sql = pre_from + new_from

                trailing_match = re.search(
                    r"\b(GROUP\s+BY|HAVING|ORDER\s+BY|UNION|FETCH|LIMIT)\b(.*)$",
                    sql,
                    flags=re.IGNORECASE | re.DOTALL,
                )
                if trailing_match:
                    trailing = trailing_match.group(0)
                    if trailing.strip() not in final_sql:
                        final_sql = final_sql + " " + trailing

                final_sql = re.sub(r"\s+", " ", final_sql).strip()
                return final_sql

    return original_sql


def apply_fallback_rules(sql: str) -> str:
    # Apply sequence conversion first (so NEXTVAL -> proper form)
    sql = apply_sequence_rules(sql)
    # Apply basic deterministic conversions
    sql = apply_rules(sql, ORACLE_TO_DB2_RULES)
    # Attempt to fix simple Oracle (+) outer joins
    sql = fix_oracle_outer_join(sql)
    # Apply post-normalization rules
    sql = apply_rules(sql, POST_NORMALIZE_RULES)
    # Normalize TO_DATE/TO_CHAR to Db2 variants
    sql = normalize_to_date_and_to_char(sql)
        # --- Ensure numeric date arithmetic uses DB2 interval syntax ---
    # e.g. "CURRENT DATE-365" -> "CURRENT DATE - 365 DAYS"
    sql = re.sub(r"(CURRENT\s+DATE)\s*-\s*([0-9]+)\b", r"\1 - \2 DAYS", sql, flags=re.IGNORECASE)
    # similarly for timestamp arithmetic if time-of-day should be preserved
    sql = re.sub(r"(CURRENT\s+TIMESTAMP)\s*-\s*([0-9]+)\b", r"\1 - \2 DAYS", sql, flags=re.IGNORECASE)

    # also handle cases where SYSDATE was converted to CURRENT DATE without spacing
    sql = re.sub(r"(CURRENT\s+DATE)\s*-\s*([0-9]+)\s*DAYS\s*", r"\1 - \2 DAYS", sql, flags=re.IGNORECASE)
    
    
    


    # ✅ Simplify DATE(CURRENT DATE) -> CURRENT DATE
    sql = re.sub(
        r"DATE\(\s*CURRENT\s+DATE\s*\)",
        "CURRENT DATE",
        sql,
        flags=re.IGNORECASE,
    )

    # ✅ Apply NULL / blank handling rules
    sql = apply_null_normalization(sql)

    # trim and collapse spaces
    sql = re.sub(r"[ \t]+", " ", sql)
    sql = re.sub(r"\s+\n", "\n", sql)
    return sql.strip()


# ---------- Fidelity-preserving fixes ----------
def high_fidelity_postprocess(original: str, converted: str) -> str:
    # Keep RANK() when original had RANK (avoid DENSE_RANK auto-swaps from LLM)
    if re.search(r"\bRANK\s*\(", original, flags=re.IGNORECASE) and not re.search(
        r"\bDENSE_RANK\s*\(", original, flags=re.IGNORECASE
    ):
        converted = re.sub(
            r"\bDENSE_RANK\s*\(", "RANK(", converted, flags=re.IGNORECASE
        )
    return converted


# ---------- Watsonx Model setup ----------
def getModel():
    global _model_instance
    if _model_instance is not None:
        return _model_instance
    print("🔌: Connecting to Watsonx model...")
    try:
        creds = Credentials(url=WATSONX_URL, api_key=WATSONX_API_KEY)
        _model_instance = ModelInference(
            model_id=WATSONX_MODEL_ID,
            credentials=creds,
            project_id=WATSONX_PROJECT_ID,
        )
    except Exception as e:
        logging.error(f"Error initializing Watsonx model: {e}")
        _model_instance = None
    return _model_instance


# ---------- Final conversion (deterministic-first) ----------
def call_model(full_query: str) -> str:
    """
    Convert Oracle SQL -> Db2 SQL.
    Uses deterministic rules first; if advanced Oracle constructs remain,
    escalates to Watsonx model to finish conversion.
    """
    partial_sql = apply_fallback_rules(full_query)

    # If advanced Oracle-only constructs remain, escalate to LLM
    if re.search(
        r"\bCONNECT\s+BY\b|\bSTART\s+WITH\b|\bMATCH_RECOGNIZE\b|\bMODEL\b",
        partial_sql,
        flags=re.IGNORECASE,
    ):
        model = getModel()
        if not model:
            return ":warning: Model not available."
        prompt = (
            "You are an SQL migration expert for Oracle→Db2.\n"
            "The SQL provided is already partially converted to Db2 syntax.\n"
            "Convert ONLY remaining unsupported Oracle constructs (CONNECT BY, MATCH_RECOGNIZE, MODEL, etc.).\n"
            "Do NOT modify already converted functions.\n"
            "Return only the Db2 SQL query."
        )
        try:
            result = model.chat(
                [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": partial_sql},
                ]
            )
            try:
                content = result["choices"][0]["message"]["content"]
            except Exception:
                content = result.get("results") or result.get("predictions") or ""
            converted = strip_code_fences(content or "")
        except Exception as e:
            return f":x: Error calling model: {str(e)}"
    else:
        converted = partial_sql

    converted = high_fidelity_postprocess(full_query, converted)
    return converted.strip()


# ---------- CLI ----------
def main():
    logging.basicConfig(level=logging.ERROR, stream=sys.stderr)
    print(":speech_balloon: Oracle → Db2 Query Converter (Deterministic + Watsonx fallback)")
    print(
        "Tip: For best Oracle compatibility in Db2: db2set db2_compatibility_vector=ORA ; restart instance.\n"
    )
    print("Enter Oracle SQL (multi-line). Type 'convert' to run or 'quit' to exit.\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n:wave: Goodbye!")
            break

        if user_input.lower() in {"quit", "exit"}:
            print(":wave: Goodbye!")
            break
        elif user_input.lower() == "convert":
            full_query = "\n".join(conversation_history).strip()
            if not full_query:
                print(":warning: No query entered.")
                continue
            db2_query = call_model(full_query)
            print("\n=== Converted Db2 SQL ===")
            print(db2_query)
            print("=========================\n")
            conversation_history.clear()
        else:
            conversation_history.append(user_input)


if __name__ == "__main__":
    main()