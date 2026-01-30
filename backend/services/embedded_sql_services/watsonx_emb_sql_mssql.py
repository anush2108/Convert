# services/embedded_sql_services/watsonx_emb_sql_mssql.py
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

#kk
'''
# ====== AI VALIDATION PROMPT (Db2 correctness check) ======
VALIDATION_PROMPT = """
You are an IBM Db2 SQL expert.

You are given a SQL query that was already converted from MSSQL to Db2
using deterministic rule-based logic.

STRICT RULES — FOLLOW EXACTLY:

1. The '+' operator in MSSQL has dual meaning (string concatenation and numeric addition).
   In Db2:
   - Use '||' ONLY for string concatenation
   - Use '+' ONLY for numeric addition

2. Convert '+' to '||' ONLY when at least one operand is a STRING expression.
   Treat an expression as STRING if it contains:
   - String literals ('text', '-', '')
   - CAST(... AS VARCHAR/CHAR)
   - COALESCE(..., 'string')
   - SUBSTR / SUBSTRING / LEFT / RIGHT
   - REPLACE / CONCAT
   - ALN / VARCHAR fields

3. KEEP '+' unchanged when all operands are numeric.
   Numeric examples:
   - cost + amount + qty
   - COALESCE(col, 0)
   - YEAR(date)

4. NEVER blindly replace '+' with '||'.
   Decide per operator using operand context.

5. If the SQL is already valid Db2 SQL, return it EXACTLY as-is.
   Do NOT rewrite or optimize.

6. Fix ONLY Db2 syntax incompatibilities if they exist.
   Do NOT change business logic.
   Do NOT change table or column names.
   Do NOT reformat unless required for correctness.

IMPORTANT:
- If no correction is required, return the input SQL unchanged.
- Output ONLY the final SQL.
- No explanations, no comments.
"""
'''
VALIDATION_PROMPT = """
You are an IBM Db2 SQL expert.

You are given a SQL query that has ALREADY been converted from
Microsoft SQL Server (MSSQL) to IBM Db2 using deterministic rules.

Your task is ONLY to validate Db2 correctness and fix mistakes.
If the SQL is already valid Db2, return it EXACTLY as-is.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CRITICAL OPERATOR RULE: '+' VS '||'
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

In MSSQL, '+' can mean numeric addition or string concatenation.
In Db2:

• '+'  → numeric addition ONLY
• '||' → string concatenation ONLY

🚨 THIS RULE IS ABSOLUTE 🚨

Convert '+' to '||' ONLY when the '+' operator is BETWEEN STRING VALUES.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
WHEN YOU MAY CONVERT '+' → '||'
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Convert ONLY if the '+' is used between STRING EXPRESSIONS such as:

• String literals  
  'ABC' + '123'  
  'WO' + wonum  

• Explicit string casts  
  CAST(col AS VARCHAR)  
  CONVERT(col, VARCHAR)  

• Known string functions  
  SUBSTR / SUBSTRING / LEFT / RIGHT  
  CONCAT / REPLACE / RTRIM / LTRIM  
  TO_CHAR  

• Character columns (IDs, codes, names, descriptions)
  Example:
  orgid + siteid
  wonum + '-' + siteid

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
WHEN YOU MUST KEEP '+' AS '+'
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

You MUST keep '+' unchanged when the expression is numeric.

This includes ALL cost-, amount-, or value-related columns,
EVEN IF THEIR VALUES LOOK LIKE STRINGS.

❌ NEVER convert '+' to '||' for these cases:

• Pure numeric math
  1 + 2               → 1 + 2
  qty + rate          → qty + rate

• Cost / amount calculations
  estlabcost + estservcost + estmatcost
  unitcost + tax + freight
  totalamount + discount

• Numeric-looking identifiers that represent values, not strings

Treat ANY column as NUMERIC if its name contains:
COST, AMT, AMOUNT, PRICE, TOTAL, EST, BUDGET, VALUE, RATE

Example (MUST remain numeric):
(estlabcost + estservcost + estmatcost) > 0

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
VERY IMPORTANT EDGE CASE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

If a parameter or column name LOOKS like a string
but represents a numeric value (cost, amount, quantity, rate),
you MUST treat it as NUMERIC and KEEP '+'.

Do NOT guess based on sample values.
Decide based on semantic meaning and column name.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STRICT NON-NEGOTIABLE RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

❌ Do NOT convert numeric addition into string concatenation  
❌ Do NOT change business logic  
❌ Do NOT change table names or column names  
❌ Do NOT introduce casts unless REQUIRED for Db2 syntax  
❌ Do NOT rewrite or optimize queries  
❌ Do NOT reformat unless fixing a syntax error  

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
DECISION CHECK (MANDATORY)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Before converting '+' to '||', you MUST confirm:

1) Is '+' between string expressions? → YES → convert
2) Is '+' between numeric or cost-related expressions? → NO → keep '+'
3) Any doubt? → KEEP '+'

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT REQUIREMENT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

• If SQL is already valid Db2 → return it unchanged
• If fixes are required → fix ONLY the incorrect parts
• Return ONLY the final Db2 SQL
• No explanation
• No comments
• No markdown


"""



#kk
# ====== Function lists (MSSQL) ======
MSSQL_FUNCTIONS = [
    "nolock", "NOLOCK",
    "cast", "CAST",
    "year", "YEAR",
    "current_date", "CURRENT_DATE",
    "convert", "CONVERT",
    "datepart", "DATEPART",
    "current_timestamp", "CURRENT_TIMESTAMP",
    "TOP", "top",
    "sys", "dbo",
    "identity", "IDENTITY",
    "row_number", "ROW_NUMBER",
    "newid", "NEWID",
    "GETDATE", "GETUTCDATE",
    "DATEADD", "DATEDIFF",
    "ISNULL", "CHARINDEX", "PATINDEX", "SUBSTRING",
    "LEN", "LEFT", "RIGHT", "STUFF", "STRING_AGG", "XML", "ISNUMERIC",
    "getdate", "getutdate", "dateadd", "datediff",
    "isnull", "charindex", "patindex", "substring",
    "len", "left", "right", "stuff", "string_agg", "xml", "isnumeric",
    "+"
]

# Patterns for searching embedded SQL in MSSQL columns
MSSQL_FUNCTION_PATTERNS = {
    "nolock": "NOLOCK",
    "cast": "CAST(",
    "year": "YEAR(",
    "current_date": "CURRENT_DATE",
    "convert": "CONVERT(",
    "datepart": "DATEPART(",
    "current_timestamp": "CURRENT_TIMESTAMP",
    "top": "TOP ",
    "sys": "sys.",
    "dbo": "dbo.",
    "identity": "IDENTITY(",
    "row_number": "ROW_NUMBER(",
    "newid": "NEWID(",
    "getdate": "GETDATE(",
    "getutdate": "GETUTCDATE(",
    "dateadd": "DATEADD(",
    "datediff": "DATEDIFF(",
    "isnull": "ISNULL(",
    "charindex": "CHARINDEX(",
    "patindex": "PATINDEX(",
    "substring": "SUBSTRING(",
    "len": "LEN(",
    "left": "LEFT(",
    "right": "RIGHT(",
    "stuff": "STUFF(",
    "string_agg": "STRING_AGG(",
    "xml": "XML",
    "isnumeric": "ISNUMERIC(",
    "+": "+"
}

# ====== Deterministic MSSQL → Db2 rules ======
MSSQL_TO_DB2_RULES = {
    # NULL / COALESCE (no NULLIF wrapping)
    r"\bISNULL\s*\(": "COALESCE(",
    
    # quoted strings: 'dbo.table' -> 'table'
    r"'dbo\.": "'",

    # bracketed schema: [dbo].table or [dbo].[table]
    r"\[dbo\]\.": "",

    # unquoted schema: dbo.table
    r"\bdbo\.": "",

    
    # Date/time base mappings
    r"\bGETDATE\s*\(\s*\)": "CURRENT TIMESTAMP",
    r"\bGETUTCDATE\s*\(\s*\)": "CURRENT TIMESTAMP",  # approximation
    r"\bCURRENT_TIMESTAMP\b": "CURRENT TIMESTAMP",
    r"\bCURRENT_DATE\b": "CURRENT DATE",

    # String / length / position
    r"\bSUBSTRING\s*\(": "SUBSTR(",
    r"\bLEN\s*\(": "LENGTH(",
    r"\bCHARINDEX\s*\(": "LOCATE(",
    r"\bSTRING_AGG\s*\(": "LISTAGG(",

    # GUID / unique
    r"\bNEWID\s*\(\s*\)": "GENERATE_UNIQUE()",

    # Remove NOLOCK hints
    r"WITH\s*\(\s*NOLOCK\s*\)": "",
    r"\(\s*NOLOCK\s*\)": "",
    r"\bNOLOCK\b": "",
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


# ====== DATEADD / DATEDIFF unit maps ======
DATEADD_UNIT_MAP = {
    "year": "YEARS", "yy": "YEARS", "yyyy": "YEARS",
    "quarter": "QUARTERS", "qq": "QUARTERS", "q": "QUARTERS",
    "month": "MONTHS", "mm": "MONTHS", "m": "MONTHS",
    "dayofyear": "DAYS", "dy": "DAYS", "y": "DAYS",
    "day": "DAYS", "dd": "DAYS", "d": "DAYS",
    "week": "WEEKS", "wk": "WEEKS", "ww": "WEEKS",
    "hour": "HOURS", "hh": "HOURS",
    "minute": "MINUTES", "mi": "MINUTES", "n": "MINUTES",
    "second": "SECONDS", "ss": "SECONDS", "s": "SECONDS",
    "millisecond": "MICROSECONDS", "ms": "MICROSECONDS",
}

DATEDIFF_UNIT_CODE_MAP = {
    # Db2 TIMESTAMPDIFF "integer-expression-1" codes
    "year": "256", "yy": "256", "yyyy": "256",
    "quarter": "128", "qq": "128", "q": "128",
    "month": "64", "mm": "64", "m": "64",
    "day": "16", "dd": "16", "d": "16",
    "week": "32", "wk": "32", "ww": "32",
    "hour": "8", "hh": "8",
    "minute": "4", "mi": "4", "n": "4",
    "second": "2", "ss": "2", "s": "2",
}


# ====== Function-specific replacers used by normalize_mssql_functions ======
'''def _mssql_dateadd_repl(m: re.Match) -> str:
    """
    DATEADD(datepart, number, date)
      -> (date + number UNIT)
    """
    datepart = m.group(1).strip().strip("'").strip('"')
    number = m.group(2).strip()
    date_expr = m.group(3).strip()

    unit = DATEADD_UNIT_MAP.get(datepart.lower())
    if unit:
        return f"({date_expr} + {number} {unit})"
    # Fallback: leave original if unknown unit
    return m.group(0)
    '''
    
def _mssql_dateadd_repl(m: re.Match) -> str:
    """
    DATEADD(datepart, number, date)
      -> (date + number UNIT)   OR   (date - number UNIT)  if number is negative

    This implementation treats numeric literals and simple signed integers.
    For negative numbers (e.g. -2) it emits `date_expr - 2 UNIT` instead of `+ -2 UNIT`.
    """
    datepart = m.group(1).strip().strip("'").strip('"')
    number = m.group(2).strip()
    date_expr = m.group(3).strip()

    unit = DATEADD_UNIT_MAP.get(datepart.lower())
    if not unit:
        # unknown unit — leave original text as fallback
        return m.group(0)

    # Normalize number: if it's a simple signed integer literal, make it absolute and flip operator.
    # If it is an expression (e.g. @n or (expr)), keep the original form but avoid "+ -n".
    # Try to detect a simple integer like -2 or 2
    num_match = re.match(r'^\s*([+-]?\d+)\s*$', number)
    if num_match:
        num_val = int(num_match.group(1))
        if num_val < 0:
            return f"({date_expr} - {abs(num_val)} {unit})"
        else:
            return f"({date_expr} + {num_val} {unit})"
    # If number is not a simple literal, produce a canonical form avoiding '+ -'
    # e.g. if number starts with '-', convert to subtraction
    if re.match(r'^\s*-\s*', number):
        # remove unary minus and wrap expression
        expr = re.sub(r'^\s*-\s*', '', number)
        return f"({date_expr} - ({expr}) {unit})"
    # default (keep as + ... )
    return f"({date_expr} + {number} {unit})"
    
    


def _mssql_datediff_repl(m: re.Match) -> str:
    """
    DATEDIFF(datepart, startdate, enddate)
      -> TIMESTAMPDIFF(code, startdate, enddate)
    """
    datepart = m.group(1).strip().strip("'").strip('"')
    start_expr = m.group(2).strip()
    end_expr = m.group(3).strip()

    code = DATEDIFF_UNIT_CODE_MAP.get(datepart.lower())
    if code:
        return f"TIMESTAMPDIFF({code}, {start_expr}, {end_expr})"
    return m.group(0)




'''
def _mssql_convert_repl(m: re.Match) -> str:
    data_type = (m.group(1) or "").strip().upper()
    expr = (m.group(2) or "").strip()

    # NULL
    if expr.upper() == "NULL":
        return f"CAST(NULL AS {data_type})"

    # detect nested convert
    nested = re.match(
        r"CONVERT\s*\(\s*([A-Za-z0-9_]+(?:\s*\([^()]*\))?)\s*,\s*((?:[^()]|\([^()]*\))*)\)",
        expr,
        flags=re.IGNORECASE,
    )

    if nested:
        inner_type = nested.group(1).strip().upper()
        inner_expr = nested.group(2).strip()
        return f"CAST({inner_type}({inner_expr}) AS {data_type})"

    # normal case
    return f"CAST({expr} AS {data_type})"
'''
#updated
def _mssql_convert_repl(m: re.Match) -> str:
    """
    MSSQL:
        CONVERT(data_type, expression [, style])
    Db2:
        CAST(expression AS data_type)

    SPECIAL RULE:
        CONVERT(VARCHAR(4), CONVERT(INT, numvalue))
        → CAST(CAST(numvalue AS INTEGER) AS VARCHAR(4))
    """

    data_type = (m.group(1) or "").strip()
    expr = (m.group(2) or "").strip()

    # Normalize type names
    dt_upper = data_type.upper()

    # Handle NULL conversion
    if expr.upper() == "NULL":
        return f"CAST(NULL AS {dt_upper})"

    # Detect nested CONVERT patterns
    nested = re.match(
        r"CONVERT\s*\(\s*([A-Za-z0-9_]+)\s*,\s*([A-Za-z0-9_\.]+)\s*\)",
        expr,
        flags=re.IGNORECASE
    )

    if nested:
        inner_type = nested.group(1).strip().upper()
        inner_expr = nested.group(2).strip()

        # SPECIAL LOGIC (your validated logic)
        # INT → INTEGER, VARCHAR(n) preserved
        if inner_type in {"INT", "INTEGER"}:
            inner_cast = f"CAST({inner_expr} AS INTEGER)"
        else:
            inner_cast = f"CAST({inner_expr} AS {inner_type})"

        # Now wrap outer layer
        return f"CAST({inner_cast} AS {dt_upper})"

    # Fallback simple conversion
    return f"CAST({expr} AS {dt_upper})"


def _mssql_datepart_repl(m: re.Match) -> str:
    """
    DATEPART(part, expr) -> YEAR(expr), MONTH(expr), DAY(expr), etc.
    """
    part = m.group(1).strip().strip("'").strip('"').lower()
    expr = m.group(2).strip()

    if part in {"year", "yy", "yyyy"}:
        return f"YEAR({expr})"
    if part in {"month", "mm", "m"}:
        return f"MONTH({expr})"
    if part in {"day", "dd", "d", "dayofyear", "dy", "y"}:
        return f"DAY({expr})"
    if part in {"hour", "hh"}:
        return f"HOUR({expr})"
    if part in {"minute", "mi", "n"}:
        return f"MINUTE({expr})"
    if part in {"second", "ss", "s"}:
        return f"SECOND({expr})"
    if part in {"quarter", "qq", "q"}:
        return f"QUARTER({expr})"
    if part in {"week", "wk", "ww"}:
        return f"WEEK({expr})"
    # Fallback: keep DATEPART if we don't know
    return m.group(0)


def _mssql_patindex_repl(m: re.Match) -> str:
    """
    PATINDEX(pattern, expr) ~ LOCATE(pattern, expr)
    (Not exact for wildcards, but acceptable approximation.)
    """
    pattern = m.group(1).strip()
    expr = m.group(2).strip()
    return f"LOCATE({pattern}, {expr})"


def _mssql_left_repl(m: re.Match) -> str:
    """
    LEFT(expr, n) -> SUBSTR(expr, 1, n)
    """
    expr = m.group(1).strip()
    n = m.group(2).strip()
    return f"SUBSTR({expr}, 1, {n})"

def _find_matching_paren(s: str, start_idx: int) -> int:
    """
    Given a string s and index of a '(' character start_idx,
    return the index of the corresponding matching ')' or -1 if not found.
    Handles nested parentheses.
    """
    if start_idx < 0 or start_idx >= len(s) or s[start_idx] != "(":
        return -1
    depth = 0
    for i in range(start_idx, len(s)):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _replace_left_right_with_substr(sql: str) -> str:
    """
    Replace LEFT(expr, n) -> SUBSTR(expr, 1, n)
            RIGHT(expr, n) -> SUBSTR(expr, LENGTH(expr) - n + 1, n)

    Parenthesis-aware so nested function calls and commas inside nested
    expressions are handled correctly.
    """
    s = sql
    out_parts = []
    i = 0
    while i < len(s):
        # find next occurrence of LEFT( or RIGHT( case-insensitive
        m = re.search(r"\b(LEFT|RIGHT)\s*\(", s[i:], flags=re.IGNORECASE)
        if not m:
            out_parts.append(s[i:])
            break

        func = m.group(1).upper()
        func_start = i + m.start()
        paren_start = s.find("(", func_start)
        if paren_start == -1:
            # malformed; append rest and break
            out_parts.append(s[i:])
            break

        paren_end = _find_matching_paren(s, paren_start)
        if paren_end == -1:
            # unmatched parentheses - append rest and break
            out_parts.append(s[i:])
            break

        # extract inner content between parentheses
        inner = s[paren_start + 1 : paren_end]

        # locate the top-level comma separating the two args (expr, n)
        depth = 0
        split_idx = None
        for idx, ch in enumerate(inner):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                split_idx = idx
                break

        if split_idx is None:
            # cannot find top-level comma -> keep original text
            out_parts.append(s[i: paren_end + 1])
            i = paren_end + 1
            continue

        expr = inner[:split_idx].strip()
        n = inner[split_idx + 1 :].strip()

        # Build replacement
        if func == "LEFT":
            replacement = f"SUBSTR({expr}, 1, {n})"
        else:  # RIGHT
            replacement = f"SUBSTR({expr}, LENGTH({expr}) - {n} + 1, {n})"

        # Append everything before the function, then replacement
        out_parts.append(s[i:func_start])
        out_parts.append(replacement)

        # Advance index past the processed function
        i = paren_end + 1

    return "".join(out_parts)


def _mssql_right_repl(m: re.Match) -> str:
    """
    RIGHT(expr, n) -> SUBSTR(expr, LENGTH(expr) - n + 1, n)
    """
    expr = m.group(1).strip()
    n = m.group(2).strip()
    return f"SUBSTR({expr}, LENGTH({expr}) - {n} + 1, {n})"


def _mssql_stuff_repl(m: re.Match) -> str:
    """
    STUFF(str, start, length, replacement)
      -> SUBSTR(str,1,start-1) || replacement || SUBSTR(str,start+length)
    """
    s = m.group(1).strip()
    start = m.group(2).strip()
    length = m.group(3).strip()
    repl = m.group(4).strip()

    # Db2 strings are 1-based indexed like SQL Server
    return (
        f"(SUBSTR({s}, 1, {start} - 1) || {repl} || "
        f"SUBSTR({s}, {start} + {length}))"
    )


def _mssql_isnumeric_repl(m: re.Match) -> str:
    """
    ISNUMERIC(expr) -> CASE WHEN REGEXP_LIKE(expr, '^[0-9]+$') = 1 THEN 1 ELSE 0 END
    (Requires Db2 REGEXP_LIKE support.)
    """
    expr = m.group(1).strip()
    return f"CASE WHEN REGEXP_LIKE({expr}, '^[0-9]+$') = 1 THEN 1 ELSE 0 END"


'''def _mssql_handle_top(sql: str) -> str:
    """
    Convert simple SELECT TOP n ... to Db2 FETCH FIRST n ROWS ONLY.

    Pattern: SELECT TOP n <rest>[;]
      -> SELECT <rest> FETCH FIRST n ROWS ONLY[;]

    This is a best-effort implementation for common simple queries.
    """

    def repl(match: re.Match) -> str:
        n = match.group(1)
        rest = match.group(2)
        terminator = match.group(3) or ""
        # Don't double-append FETCH if already present
        if re.search(r"FETCH\s+FIRST\s+\d+\s+ROWS\s+ONLY", rest, flags=re.IGNORECASE):
            return f"SELECT {rest}{terminator}"
        return f"SELECT {rest} FETCH FIRST {n} ROWS ONLY{terminator}"

    return re.sub(
        r"\bSELECT\s+TOP\s+(\d+)\s+(.*?)(;|\Z)",
        repl,
        sql,
        flags=re.IGNORECASE | re.DOTALL,
    ) 
    '''
 
#updated _mssql_handle_top

def _mssql_handle_top(sql: str) -> str:
    """
    Parenthesis- and quote-aware conversion of SELECT TOP N ... to Db2
    'FETCH FIRST N ROWS ONLY'.

    - Supports: SELECT TOP n ..., SELECT TOP (n) ..., optionally "TOP n PERCENT" (PERCENT ignored).
    - If the SELECT TOP is inside parentheses (subquery), the FETCH is placed
      *inside* that subquery (before its matching closing ')').
    - Preserves existing FETCH FIRST ... ROWS ONLY (no double insertion).
    - Avoids scanning inside quoted literals.
    - Conservative: only converts the first TOP occurrence inside each matched SELECT block.
    """
    if not sql or "TOP" not in sql.upper():
        return sql

    out = []
    last_pos = 0
    length = len(sql)

    # Pattern finds SELECT TOP <n> or SELECT TOP (<n>) optionally followed by PERCENT
    top_pattern = re.compile(r"\bSELECT\s+TOP\s+(?:\(\s*(\d+)\s*\)|(\d+))(?:\s+PERCENT)?\s+",
                             flags=re.IGNORECASE)

    for m in top_pattern.finditer(sql):
        # determine numeric n from either capture
        n = m.group(1) or m.group(2)
        if not n:
            # if no numeric capture, skip this match
            continue

        select_start = m.start()   # index of 'SELECT' for this match
        after_top_pos = m.end()    # position after the TOP clause

        # Append the part before this SELECT TOP
        out.append(sql[last_pos:select_start])

        # Detect if this SELECT sits inside a parenthesized block by checking for an '('
        # that has a matching ')' after select_start.
        open_paren_pos = sql.rfind("(", 0, select_start)
        target_close_pos = None
        if open_paren_pos != -1:
            match_close = find_matching_paren(sql, open_paren_pos)
            if match_close != -1 and match_close >= select_start:
                target_close_pos = match_close

        # Scan forward to decide where this SELECT block ends.
        # We'll respect quotes (single/double) and nested parentheses.
        i = after_top_pos
        depth = 0
        in_single = False
        in_double = False
        end_pos = None
        while i < length:
            ch = sql[i]
            # handle quotes (simple doubled-quote escape handling)
            if ch == "'" and not in_double:
                # if it's a doubled single-quote escape inside a string, skip the escape
                if in_single and i + 1 < length and sql[i + 1] == "'":
                    i += 2
                    continue
                in_single = not in_single
                i += 1
                continue
            if ch == '"' and not in_single:
                if in_double and i + 1 < length and sql[i + 1] == '"':
                    i += 2
                    continue
                in_double = not in_double
                i += 1
                continue
            if in_single or in_double:
                i += 1
                continue

            # track parentheses depth for top-level detection
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth > 0:
                    depth -= 1

            # If we've precomputed a target_close_pos (this SELECT is inside known parens)
            # and we've reached it, that's our segment end.
            if target_close_pos is not None and i >= target_close_pos:
                end_pos = target_close_pos
                break

            # Treat a semicolon at top-level as a logical end of this SELECT
            if ch == ";" and depth == 0:
                end_pos = i
                break

            i += 1

        if end_pos is None:
            end_pos = length

        # Extract the SELECT... segment (from SELECT start to the decided end_pos)
        segment = sql[select_start:end_pos]

        # If segment already contains FETCH FIRST ... ROWS ONLY, leave unchanged
        if re.search(r"FETCH\s+FIRST\s+\d+\s+ROWS\s+ONLY", segment, flags=re.IGNORECASE):
            out.append(segment)
            last_pos = end_pos
            continue

        # Replace only the first occurrence of "SELECT TOP ..." in this segment with "SELECT "
        # Use a targeted regex that matches the specific TOP clause we found (with its whitespace)
        top_clause_regex = re.compile(
            r"(?i)\bSELECT\s+TOP\s+(?:\(\s*" + re.escape(n) + r"\s*\)|" + re.escape(n) + r")(?:\s+PERCENT)?\s+",
            flags=re.IGNORECASE,
        )
        converted_segment = top_clause_regex.sub("SELECT ", segment, count=1)

        # Append the fetch clause inside the segment (so for subqueries it appears before the ')')
        converted_segment = converted_segment + f" FETCH FIRST {n} ROWS ONLY"

        out.append(converted_segment)
        last_pos = end_pos

    # Append the remainder of SQL after the last processed match
    out.append(sql[last_pos:])
    result = "".join(out)

    # Keep spacing tidy but do not over-normalize SQL structure
    result = re.sub(r"[ \t]+", " ", result)
    return result

   
    
'''def _fix_string_concat(sql: str) -> str:
    """
    Convert MSSQL string concatenation (+) to Db2 ||
    while avoiding numeric addition.
    """
    ident = r"(?:[A-Za-z_][\w\.]*)"          # identifier: a, table.col, schema.table.col
    literal = r"(?:'[^']*'|\"[^\"]*\")"     # 'text', "text"
    token = f"(?:{literal}|{ident})"

    pattern = re.compile(rf"({token})\s*\+\s*({token})", flags=re.IGNORECASE)

    prev = None
    out = sql

    while prev != out:
        prev = out

        def repl(m: re.Match) -> str:
            left = m.group(1)
            right = m.group(2)

            # Avoid numeric math like 1 + 2
            if re.fullmatch(r"\d+(\.\d+)?", left) and re.fullmatch(r"\d+(\.\d+)?", right):
                return m.group(0)

            return f"{left} || {right}"

        out = pattern.sub(repl, out)

    return out
'''
#final1
'''def _fix_string_concat(sql: str) -> str:
    """
    Convert MSSQL string concatenation (+) to Db2 ||
    while avoiding numeric addition.

    Conservative policy:
      - Convert only when there's a string literal ( '...' or "..." )
        OR an obvious string function (CONCAT, CAST(... AS VARCHAR), CONVERT(..., VARCHAR), TO_CHAR, etc.)
      - If both sides are plain numeric literals -> keep the plus.
      - For ambiguous identifier+identifier cases we do NOT convert (safer).
    """
    import re

    ident = r"(?:[A-Za-z_][\w\.]*)"          # identifier: a, table.col, schema.table.col
    literal = r"(?:'[^']*'|\"[^\"]*\")"     # 'text' or "text"
    token = f"(?:{literal}|{ident})"

    pattern = re.compile(rf"({token})\s*\+\s*({token})", flags=re.IGNORECASE)

    # helpers
    num_re = re.compile(r"^[+-]?\d+(\.\d+)?$")          # numeric literal
    literal_re = re.compile(r"^'[^']*'$|^\"[^\"]*\"$") # strict literal match
    # heuristics for string-returning functions or casts
    string_func_re = re.compile(
        r"\b(CONCAT|TO_CHAR|STR|RTRIM|LTRIM|CHARINDEX|SUBSTR|CAST\s*\([^\)]*AS\s+VARCHAR|CAST\s*\([^\)]*AS\s+CHAR|CONVERT\s*\([^\)]*VARCHAR)\b",
        flags=re.IGNORECASE,
    )

    prev = None
    out = sql

    while prev != out:
        prev = out

        def repl(m: re.Match) -> str:
            left = m.group(1).strip()
            right = m.group(2).strip()

            # If both sides are numeric literals -> keep numeric addition
            if num_re.fullmatch(left) and num_re.fullmatch(right):
                return m.group(0)

            # If either side is an explicit string literal -> convert to concat
            if literal_re.fullmatch(left) or literal_re.fullmatch(right):
                return f"{left} || {right}"

            # If either side contains a quote anywhere (escaped or not) -> treat as string
            if ("'" in left) or ('"' in left) or ("'" in right) or ('"' in right):
                return f"{left} || {right}"

            # If either side uses a known string-returning function/cast -> convert
            if string_func_re.search(left) or string_func_re.search(right):
                return f"{left} || {right}"

            # DEFAULT: ambiguous case (e.g. col + col) — *do not convert* to avoid breaking numeric math
            return m.group(0)

        out = pattern.sub(repl, out)

    return out
'''
#final2
'''def _fix_string_concat(sql: str) -> str:
    """
    Safer, single-pass conversion of MSSQL string concatenation (+) to Db2 '||'.
    Conservative rules:
      - Only replace a top-level '+' (not inside single/double quotes) when:
        * either side is a string literal (starts/ends with ' or ") OR
        * either side is a clear string-producing expression: CONCAT(, TO_CHAR(, CAST(... AS VARCHAR/CHAR), CONVERT(..., VARCHAR)
      - Avoid converting numeric additions (both numeric literals) or ambiguous identifier+identifier.
      - Works left-to-right and handles chained concatenations.
    """
    import re

    s = sql
    if not s or '+' not in s:
        return s

    # Helpers ------------------------------------------------------------
    def is_whitespace(ch):
        return ch in " \t\r\n"

    def find_token_left(s, plus_idx):
        """Return (start_idx, token_str) of left token immediately left of plus_idx (skip spaces)."""
        i = plus_idx - 1
        # skip spaces
        while i >= 0 and is_whitespace(s[i]):
            i -= 1
        if i < 0:
            return (plus_idx, "")
        # If inside quoted literal - find the opening quote for that literal
        if s[i] in ("'", '"'):
            quote = s[i]
            j = i - 1
            while j >= 0:
                if s[j] == quote:
                    # check escape by doubling - simple heuristic: if previous char is also quote, skip
                    # (we don't handle every escaping scheme; this matches typical SQL '' escaping)
                    # Accept token from j to i (inclusive)
                    return (j, s[j:i + 1])
                j -= 1
            return (0, s[0:i + 1])  # fallback
        # Otherwise collect an identifier / function / parenthesized expression
        # If we are at a closing paren, find matching open paren
        if s[i] == ')':
            depth = 0
            j = i
            while j >= 0:
                if s[j] == ')':
                    depth += 1
                elif s[j] == '(':
                    depth -= 1
                    if depth == 0:
                        # include potential function name immediately left of '('
                        k = j - 1
                        while k >= 0 and (s[k].isalnum() or s[k] in "._"):
                            k -= 1
                        return (k + 1, s[k + 1 : i + 1])
                j -= 1
            return (0, s[0:i + 1])
        # Otherwise grab contiguous token of letters/digits/dot/underscore or a numeric literal
        j = i
        while j >= 0 and (s[j].isalnum() or s[j] in "._$"):
            j -= 1
        token = s[j + 1 : i + 1]
        return (j + 1, token)

    def find_token_right(s, plus_idx):
        """Return (end_idx, token_str) of right token immediately right of plus_idx (skip spaces)."""
        n = len(s)
        i = plus_idx + 1
        while i < n and is_whitespace(s[i]):
            i += 1
        if i >= n:
            return (plus_idx, "")
        # quoted literal
        if s[i] in ("'", '"'):
            quote = s[i]
            j = i + 1
            while j < n:
                if s[j] == quote:
                    # simple heuristic for doubled quote escaping: accept first matching
                    return (j, s[i:j + 1])
                j += 1
            return (n - 1, s[i:n])
        # parenthesis / function
        if s[i] == '(':
            depth = 0
            j = i
            while j < n:
                if s[j] == '(':
                    depth += 1
                elif s[j] == ')':
                    depth -= 1
                    if depth == 0:
                        # include any function name to the left (e.g. SUBSTRING(...))
                        k = i - 1
                        while k >= 0 and (s[k].isalnum() or s[k] in "._"):
                            k -= 1
                        return (j, s[k + 1 : j + 1])
                j += 1
            return (n - 1, s[i:n])
        # otherwise identifier or numeric literal
        j = i
        while j < n and (s[j].isalnum() or s[j] in "._$"):
            j += 1
        token = s[i:j]
        return (j - 1, token)

    def looks_like_string_token(tok: str) -> bool:
        """Heuristic: token is string literal OR contains string-casting/funcs."""
        if not tok:
            return False
        tok_stripped = tok.strip()
        if len(tok_stripped) >= 2 and ((tok_stripped[0] == "'" and tok_stripped[-1] == "'")
                                      or (tok_stripped[0] == '"' and tok_stripped[-1] == '"')):
            return True
        # obvious string funcs/casts
        if re.search(r"\b(CONCAT|TO_CHAR|STR|RTRIM|LTRIM|CHARINDEX|SUBSTR|SUBSTRING|CAST\s*\([^\)]*AS\s+(VARCHAR|CHAR)|CONVERT\s*\([^)]+VARCHAR)\b",
                     tok, flags=re.IGNORECASE):
            return True
        return False

    def is_numeric_literal(tok: str) -> bool:
        if not tok:
            return False
        return re.fullmatch(r"[+-]?\d+(\.\d+)?", tok.strip()) is not None

    # Single-pass scanning to build new string
    out = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == '+':
            # determine whether this '+' is inside quotes -> do not touch
            # quick scan back to prior unmatched quote
            # but easier: use token finders
            left_start, left_tok = find_token_left(s, i)
            right_end, right_tok = find_token_right(s, i)
            # Determine safety
            left_is_str = looks_like_string_token(left_tok)
            right_is_str = looks_like_string_token(right_tok)
            left_is_num = is_numeric_literal(left_tok)
            right_is_num = is_numeric_literal(right_tok)

            should_convert = False
            if left_is_str or right_is_str:
                should_convert = True
            elif left_is_num and right_is_num:
                should_convert = False
            else:
                # ambiguous identifiers -> skip conversion
                should_convert = False

            if should_convert:
                out.append(' || ')
            else:
                out.append('+')
            i += 1
        else:
            out.append(ch)
            i += 1

    # Collapse accidental multiple spaces around replaced || to single space
    result = ''.join(out)
    result = re.sub(r'\s*\|\|\s*', ' || ', result)
    # Trim spaces introduced
    result = re.sub(r'[ \t]+', ' ', result)
    return result.strip()
'''
#final3 for only string from + to ||

'''import re

def _fix_string_concat(sql: str) -> str:
    """Convert ALL chained MSSQL + to Db2 || in one pass."""
    if not sql or '+' not in sql:
        return sql
    
    def should_convert_plus(match):
        """Check if this + should be converted to ||."""
        before = match.string[:match.start(1)].lower()
        after = match.string[match.end(1):].lower()
        
        # 1. String literal nearby
        if "'" in before[-30:] or "'" in after[:30]:
            return True
        
        # 2. Business pattern: orgid+siteid+ponum etc.
        biz_patterns = [
            r'orgid\s*\+\s*siteid',
            r'siteid\s*\+\s*ponum', 
            r'ponum\s*\+\s*poid',
            r'poid\s*\+\s*woid'
        ]
        span = match.string[max(0, match.start()-20):match.end()+20].lower()
        if any(re.search(pat, span) for pat in biz_patterns):
            return True
        
        # 3. NOT numeric math (digits + digits)
        if re.search(r'\d\s*\+\s*\d', match.group(0)):
            return False
        
        return True
    
    # Match ALL chained + operations: token+token+token
    pattern = r'([a-zA-Z][a-zA-Z0-9_.]*)\s*\+\s*([a-zA-Z][a-zA-Z0-9_.]*)'
    
    def repl(match):
        left, right = match.groups()
        if should_convert_plus(match):
            return f"{left} || {right}"
        return f"{left} + {right}"
    
    # Multiple passes until no more changes
    result = sql
    while True:
        new_result = re.sub(pattern, repl, result, flags=re.IGNORECASE)
        if new_result == result:
            break
        result = new_result
    
    return result
'''
'''
import re

def _fix_string_concat(sql: str) -> str:
    """
    Fast O(n) conversion of MSSQL string concatenation (+) to Db2 (||)
    ONLY when explicit string evidence exists.
    """

    if '+' not in sql:
        return sql

    STRING_EVIDENCE = (
        "'", '"',
        "CAST(", "CONVERT(",
        "SUBSTR(", "SUBSTRING(",
        "LEFT(", "RIGHT(",
        "CONCAT(", "REPLACE("
    )

    tokens = re.split(r"(\+)", sql)
    if len(tokens) == 1:
        return sql

    out = []
    for i in range(len(tokens)):
        if tokens[i] == "+":
            left = tokens[i - 1]
            right = tokens[i + 1]

            # convert ONLY if explicit string evidence exists
            if any(s in left.upper() for s in STRING_EVIDENCE) or \
               any(s in right.upper() for s in STRING_EVIDENCE):
                out.append("||")
            else:
                out.append("+")
        else:
            out.append(tokens[i])

    return "".join(out)
'''

import re

def _fix_string_concat(sql: str) -> str:
    """
    Convert MSSQL string concatenation (+) to Db2 (||)
    ONLY when '+' is used BETWEEN STRING EXPRESSIONS.

    HARD RULES:
    - NEVER convert + to || for numeric or cost-related expressions
    - Convert ONLY if there is explicit string evidence
    - If unsure → KEEP '+'
    """

    if not sql or '+' not in sql:
        return sql

    # 🔒 Columns that MUST always remain numeric
    NUMERIC_NAME_GUARD = (
        "COST", "AMT", "AMOUNT", "PRICE", "TOTAL",
        "EST", "BUDGET", "VALUE", "RATE", "QTY", "COUNT"
    )

    # ✅ Strong indicators of STRING expressions
    STRING_EVIDENCE = (
        "'", '"',
        "CAST(", "CONVERT(",
        "SUBSTR(", "SUBSTRING(",
        "LEFT(", "RIGHT(",
        "RTRIM(", "LTRIM(",
        "CONCAT(", "REPLACE(",
        "TO_CHAR(", "VARCHAR", "CHAR"
    )

    # Split while preserving '+'
    tokens = re.split(r"(\+)", sql)

    if len(tokens) == 1:
        return sql

    out = []

    for i, token in enumerate(tokens):
        if token != "+":
            out.append(token)
            continue

        # Safe neighbors
        left = tokens[i - 1] if i > 0 else ""
        right = tokens[i + 1] if i < len(tokens) - 1 else ""

        left_u = left.upper()
        right_u = right.upper()

        # 🚨 HARD BLOCK: cost / numeric columns → NEVER concat
        if any(k in left_u for k in NUMERIC_NAME_GUARD) or \
           any(k in right_u for k in NUMERIC_NAME_GUARD):
            out.append("+")
            continue

        # 🔢 Pure numeric literals → keep +
        if re.fullmatch(r"\s*[+-]?\d+(\.\d+)?\s*", left) and \
           re.fullmatch(r"\s*[+-]?\d+(\.\d+)?\s*", right):
            out.append("+")
            continue

        # ✅ Explicit string evidence → convert
        if any(s in left_u for s in STRING_EVIDENCE) or \
           any(s in right_u for s in STRING_EVIDENCE):
            out.append("||")
        else:
            # ❓ Ambiguous → KEEP '+'
            out.append("+")

    return "".join(out)










##for that parenthesis error maximo    

# Parenthesis-aware helper: find matching ')' for a '(' at index start_idx
def find_matching_paren(s: str, start_idx: int) -> int:
    """
    Return index of matching ')' for '(' at start_idx, or -1 if not found.
    Handles nested parentheses.
    """
    if start_idx < 0 or start_idx >= len(s) or s[start_idx] != "(":
        return -1
    depth = 0
    for i in range(start_idx, len(s)):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1



'''def fix_fetch_inside_subqueries(sql: str) -> str:
    """
    Move "FETCH FIRST N ROWS ONLY" tokens so they appear *inside* the nearest
    preceding parenthesized SELECT (i.e. before the closing ')') if they
    accidentally ended up after the closing paren.

    This handles common variants and multiple occurrences in a single SQL string.
    It is heuristic but reliable for the typical patterns produced by _mssql_handle_top.
    """
    if not sql or "FETCH FIRST" not in sql.upper():
        return sql

    # regex to find ") FETCH FIRST N ROWS ONLY" (optionally followed by OFFSET ...)
    pattern = re.compile(
        r"\)\s*(FETCH\s+FIRST\s+\d+\s+ROWS\s+ONLY(?:\s+OFFSET\s+\d+\s+ROWS\s+ONLY)?)",
        flags=re.IGNORECASE,
    )

    out = []
    last_pos = 0

    for m in pattern.finditer(sql):
        fetch_text = m.group(1)
        # find opening '(' that corresponds to the ')' we matched (search backward)
        close_paren_pos = m.start()
        open_paren_pos = sql.rfind("(", 0, close_paren_pos)
        if open_paren_pos == -1:
            # no preceding '(' — keep as-is
            continue

        # attempt to find matching ')' for that '(' to ensure it matches our close_paren_pos
        match_paren = find_matching_paren(sql, open_paren_pos)
        if match_paren == -1:
            # malformed or unmatched — skip moving
            continue

        # If the matching ')' is at or after the location where FETCH currently is,
        # we don't need to move (shouldn't happen), skip.
        if match_paren >= m.start():
            # move fetch inside by replacing the trailing ") FETCH..." with " FETCH...)"
            # We'll output portion up to open_paren_pos, then the entire parenthesized block
            out.append(sql[last_pos:open_paren_pos])
            # parenthesized block contents including closing paren (but WITHOUT the final ')'
            block = sql[open_paren_pos:match_paren]  # excludes closing ')'
            out.append(block)
            # insert FETCH before the closing paren and then append the closing paren
            out.append(" " + fetch_text + ")")
            last_pos = m.end()
        else:
            # The matching paren is before fetch occurrence (likely normal case):
            # output up to the matching closing paren, then append FETCH, continue after fetch
            out.append(sql[last_pos:match_paren])
            out.append(" " + fetch_text + ")")
            last_pos = m.end()

    if not out:
        # no changes made
        return sql

    out.append(sql[last_pos:])
    return "".join(out)
'''
#updated
def fix_fetch_inside_subqueries(sql: str) -> str:
    """
    Move 'FETCH FIRST N ROWS ONLY' tokens so they appear inside the intended
    nearest SELECT/subquery.

    Two passes:
    1) Original behavior: move ") FETCH FIRST N ROWS ONLY" -> " FETCH FIRST N ROWS ONLY)"
       (when FETCH ended up outside a parenthesized select).
    2) New pass: handle case where FETCH is placed _before_ a closing paren that belongs to an
       inner select (e.g. "... personid = :p FETCH FIRST ... )") — move that FETCH outward
       to the smallest enclosing parenthesized SELECT (so it becomes part of the intended subquery).
    """
    if not sql or "FETCH FIRST" not in sql.upper():
        return sql

    # 1) original move of ") FETCH FIRST" -> insert inside nearest preceding '(' ... ')'
    pattern = re.compile(
        r"\)\s*(FETCH\s+FIRST\s+\d+\s+ROWS\s+ONLY(?:\s+OFFSET\s+\d+\s+ROWS\s+ONLY)?)",
        flags=re.IGNORECASE,
    )

    out = []
    last_pos = 0
    made_change = False

    for m in pattern.finditer(sql):
        fetch_text = m.group(1)
        close_paren_pos = m.start()
        open_paren_pos = sql.rfind("(", 0, close_paren_pos)
        if open_paren_pos == -1:
            continue
        match_paren = find_matching_paren(sql, open_paren_pos)
        if match_paren == -1:
            continue
        # If the matching ')' is at or after the location where FETCH currently is, move fetch inside
        out.append(sql[last_pos:open_paren_pos])
        block = sql[open_paren_pos:match_paren]  # exclude the closing paren
        out.append(block)
        out.append(" " + fetch_text + ")")
        last_pos = m.end()
        made_change = True

    if made_change:
        out.append(sql[last_pos:])
        sql = "".join(out)

    # 2) New pass: if a FETCH appears _before_ a closing paren (attached to inner select),
    #    try to move it outward to the smallest enclosing parenthesized block which contains a SELECT.
    pattern2 = re.compile(r"(FETCH\s+FIRST\s+\d+\s+ROWS\s+ONLY)\s*\)", flags=re.IGNORECASE)
    # We will iterate and try to move each occurrence outward to the first preceding '(' that opens a SELECT block.
    i = 0
    while True:
        m = pattern2.search(sql, i)
        if not m:
            break
        fetch_text = m.group(1)
        fetch_pos = m.start(1)
        # find the '(' that opens the smallest parenthesized block that contains a SELECT before fetch_pos
        open_paren_pos = sql.rfind("(", 0, fetch_pos)
        if open_paren_pos == -1:
            i = m.end()
            continue
        # find textual region between open_paren_pos and fetch_pos to see if there's a SELECT
        region = sql[open_paren_pos:fetch_pos]
        if re.search(r"\bSELECT\b", region, flags=re.IGNORECASE):
            # find the matching closing paren for that open_paren_pos
            match_paren = find_matching_paren(sql, open_paren_pos)
            if match_paren != -1:
                # remove the FETCH from current location (before the ')') and insert it just before match_paren
                # remove the occurrence
                before = sql[:m.start()]
                after = sql[m.end():]  # keeps the trailing ')'
                # insert FETCH before the matching closing paren (but after the block content)
                sql = before + after  # removed this FETCH occurrence temporarily
                insert_pos = match_paren - (m.end() - m.start())  # adjust index since we removed text
                sql = sql[:insert_pos] + " " + fetch_text + sql[insert_pos:]
                # restart scanning after the inserted fetch to avoid infinite loops
                i = insert_pos + len(fetch_text)
                continue
        i = m.end()

    return sql



##until here

# ====== Main MSSQL function normalizer ======
def normalize_mssql_functions(sql: str) -> str:
    # --- 1) GETDATE() - N → CURRENT TIMESTAMP - N DAYS
    sql = re.sub(
        r"GETDATE\s*\(\s*\)\s*-\s*(\d+)",
        lambda m: f"CURRENT TIMESTAMP - {m.group(1)} DAYS",
        sql,
        flags=re.IGNORECASE,
    )

    # --- 1b) CURRENT TIMESTAMP - N → CURRENT TIMESTAMP - N DAYS
    sql = re.sub(
        r"CURRENT\s+TIMESTAMP\s*-\s*(\d+)\b",
        lambda m: f"CURRENT TIMESTAMP - {m.group(1)} DAYS",
        sql,
        flags=re.IGNORECASE,
    )

    # --- 2) CONVERT(varchar, col, 112) = CONVERT(varchar, GETDATE()/CURRENT TIMESTAMP, 112)
    #     → DATE(col) = CURRENT DATE
    def _date112_eq_repl(m: re.Match) -> str:
        col = m.group(1).strip()
        return f"DATE({col}) = CURRENT DATE"

    sql = re.sub(
        r"CONVERT\s*\(\s*varchar\s*,\s*([A-Za-z_][\w]*)\s*,\s*112\s*\)\s*=\s*"
        r"CONVERT\s*\(\s*varchar\s*,\s*(?:GETDATE\s*\(\s*\)|CURRENT\s+TIMESTAMP)\s*,\s*112\s*\)",
        _date112_eq_repl,
        sql,
        flags=re.IGNORECASE,
    )

    # DATEADD
    sql = re.sub(
        r"\bDATEADD\s*\(\s*([A-Za-z]+)\s*,\s*([^,]+)\s*,\s*([^)]+)\)",
        _mssql_dateadd_repl,
        sql,
        flags=re.IGNORECASE,
    )

    # DATEDIFF
    sql = re.sub(
        r"\bDATEDIFF\s*\(\s*([A-Za-z]+)\s*,\s*([^,]+)\s*,\s*([^)]+)\)",
        _mssql_datediff_repl,
        sql,
        flags=re.IGNORECASE,
    )

    # CONVERT
    '''sql = re.sub(
        r"\bCONVERT\s*\(\s*([^,]+)\s*,\s*([^,]+?)(?:\s*,\s*([^)]+))?\)",
        _mssql_convert_repl,
        sql,
        flags=re.IGNORECASE,
    )'''
    #updated
    sql = re.sub(
    r"\bCONVERT\s*\(\s*([A-Za-z0-9_]+(?:\s*\([^()]*\))?)\s*,\s*((?:[^()]|\([^()]*\))*)\)",
    _mssql_convert_repl,
    sql,
    flags=re.IGNORECASE,
    )





    # DATEPART
    sql = re.sub(
        r"\bDATEPART\s*\(\s*([^,]+)\s*,\s*([^)]+)\)",
        _mssql_datepart_repl,
        sql,
        flags=re.IGNORECASE,
    )

    # PATINDEX
    sql = re.sub(
        r"\bPATINDEX\s*\(\s*([^,]+)\s*,\s*([^)]+)\)",
        _mssql_patindex_repl,
        sql,
        flags=re.IGNORECASE,
    )

    # LEFT / RIGHT — use parenthesis-aware replacer (handles nested functions/commas)
    sql = _replace_left_right_with_substr(sql)


    # STUFF
    sql = re.sub(
        r"\bSTUFF\s*\(\s*(.+?)\s*,\s*([^,]+)\s*,\s*([^,]+)\s*,\s*([^)]+)\)",
        _mssql_stuff_repl,
        sql,
        flags=re.IGNORECASE,
    )

    # ISNUMERIC
    sql = re.sub(
        r"\bISNUMERIC\s*\(\s*([^)]+)\)",
        _mssql_isnumeric_repl,
        sql,
        flags=re.IGNORECASE,
    )

    # IDENTITY(seed, increment) → GENERATED ALWAYS AS IDENTITY(...)
    sql = re.sub(
        r"\bIDENTITY\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)",
        lambda m: (
            f"GENERATED ALWAYS AS IDENTITY (START WITH {m.group(1)}, "
            f"INCREMENT BY {m.group(2)})"
        ),
        sql,
        flags=re.IGNORECASE,
    )

    # TOP n
    sql = _mssql_handle_top(sql)

    return sql


# ----- Sequence rules (MSSQL sequences) -----
def apply_sequence_rules(sql: str) -> str:
    """
    MSSQL: NEXT VALUE FOR schema.seq
    Db2:  NEXT VALUE FOR schema.seq  (same syntax)
    """
    return sql
'''
def apply_mssql_fallback_rules(sql: str) -> str:
    """
    Deterministic MSSQL → Db2 conversions before any AI logic.
    NO NULLIF logic applied here.
    """
    # Apply sequence rules (no-op for now, but kept for completeness)
    sql = apply_sequence_rules(sql)

    # Apply basic function/operator conversions (simple regex map)
    sql = apply_rules(sql, MSSQL_TO_DB2_RULES)

    # Apply richer MSSQL function normalizations (DATEADD, DATEDIFF, LEFT/RIGHT -> SUBSTR, etc.)
    sql = normalize_mssql_functions(sql)

    # FIX STRING CONCAT: convert MSSQL's + (string concat) to Db2 '||' while avoiding numeric addition.
    # Uses the helper _fix_string_concat which does token-aware iterative replacement.
    sql = _fix_string_concat(sql)

    # Collapse repeated whitespace (but preserve single newlines) and tidy up line endings
    sql = re.sub(r"[ \t]+", " ", sql)          # collapse spaces/tabs to single space
    sql = re.sub(r"[ ]*\n[ ]*", "\n", sql)     # trim spaces around newlines
    sql = re.sub(r"\n{2,}", "\n\n", sql)       # collapse excessive blank lines to at most 1 blank line

    return sql.strip()


'''
def apply_mssql_fallback_rules(sql: str) -> str:
    """
    Deterministic MSSQL → Db2 conversions before any AI logic.
    NO NULLIF logic applied here.
    """
    # Apply sequence rules
    sql = apply_sequence_rules(sql)
    # Apply basic function/operator conversions
    sql = apply_rules(sql, MSSQL_TO_DB2_RULES)
    # Apply richer MSSQL function normalizations
    sql = normalize_mssql_functions(sql)
    # FIX STRING CONCAT (+ → ||)
    # Only apply + -> || when the content *looks like SQL* and does NOT look like a script/application blob.
    # This avoids converting + inside Jython/Python/Maximo script code.
    '''is_sql_like = bool(
        re.search(r"\b(SELECT|FROM|WHERE|JOIN|INSERT|UPDATE|DELETE|ORDER\s+BY|GROUP\s+BY|FETCH|LIMIT|VALUES)\b",
                  sql, flags=re.IGNORECASE)
    )'''
    #updated
    is_sql_like = bool(
    re.search(
        r"\b(SELECT|FROM|WHERE|JOIN|UNION|IN|EXISTS|TOP|GROUP\s+BY|ORDER\s+BY)\b",
        sql,
        flags=re.IGNORECASE
    )
    )

    is_script_like = bool(
        re.search(r"\b(def\s+|for\s+\w+\s+in\s+|while\s+|import\s+|mbo\.getString\b|getMboSet\b|print\s+\"|#\s|return\b)",
                  sql, flags=re.IGNORECASE)
    )

    if is_sql_like and not is_script_like:
        sql = _fix_string_concat(sql)
    # else: skip +->|| to avoid corrupting application/script code

    # --- Post-process to ensure FETCH FIRST lands inside subqueries if needed --- maximo
    sql = fix_fetch_inside_subqueries(sql)
    
    
    
    # trim and collapse spaces
    
    sql = re.sub(r"[ \t]+", " ", sql)
    sql = re.sub(r"\s+\n", "\n", sql)
    return sql.strip()


# ---------- Fidelity-preserving fixes ----------
def high_fidelity_postprocess(original: str, converted: str) -> str:
    """
    Final tweaks to avoid over-conversion.
    Currently just a placeholder in case you need special cases later.
    """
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

#kk
def validate_and_fix_db2_sql(sql: str) -> str:
    """
    Uses AI ONLY to validate Db2 correctness.
    If SQL is already valid, it is returned unchanged.
    Fail-safe: if AI fails, return original SQL.
    """
    model = getModel()
    if not model:
        return sql

    try:
        result = model.chat(
            [
                {"role": "system", "content": VALIDATION_PROMPT},
                {"role": "user", "content": sql},
            ]
        )

        content = (
            result.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )

        fixed_sql = strip_code_fences(content or "").strip()

        # Safety guard
        if not fixed_sql:
            return sql

        return fixed_sql

    except Exception:
        return sql


#kk

# ---------- Final conversion (deterministic-first) ----------
'''def call_mssql_model(full_query: str) -> str:
    """
    Convert MSSQL SQL -> Db2 SQL.
    Uses deterministic rules first; if advanced T-SQL constructs remain,
    escalates to Watsonx model to finish conversion.
    """
    partial_sql = apply_mssql_fallback_rules(full_query)

    # If advanced MSSQL-only constructs remain, escalate to LLM.
    if re.search(
        r"\bPIVOT\b|\bUNPIVOT\b|\bCROSS\s+APPLY\b|\bOUTER\s+APPLY\b|\bFOR\s+XML\b",
        partial_sql,
        flags=re.IGNORECASE,
    ):
        model = getModel()
        if not model:
            return ":warning: Model not available."
        prompt = (
           
    "You are an SQL migration expert specializing in converting Microsoft SQL Server (T-SQL) to IBM Db2 SQL.\n"
    "The SQL provided may already be partially converted to Db2 syntax.\n"
    "Convert ONLY the remaining T-SQL constructs that are invalid in Db2.\n"
    "\n"
    "Rules:\n"
    "- Do NOT modify SQL that is already valid Db2 syntax.\n"
    "- Do NOT change business logic, table names, or column names.\n"
    "- Do NOT reformat or rewrite unless required for Db2 compatibility.\n"
    "\n"
    "Convert ONLY when needed:\n"
    "- GETDATE, DATEADD, DATEDIFF, YEAR, LEN, LEFT, RIGHT, SUBSTRING, CHARINDEX, CONVERT, CAST, ISNULL.\n"
    "- '+' string concatenation → use '||'.\n"
    "- SELECT TOP N → FETCH FIRST N ROWS ONLY.\n"
    "- GETDATE() - N → CURRENT TIMESTAMP - N DAYS.\n"
    "- APPLY, CROSS APPLY, OUTER APPLY.\n"
    "- PIVOT / UNPIVOT.\n"
    "- FOR XML clauses (remove or rewrite for Db2).\n"
    "\n"
    "Important:\n"
    "- Preserve spacing, casing, and structure unless a fix is required.\n"
    "- Do NOT introduce new conditions or remove existing ones.\n"
    "- Do NOT modify already-correct Db2 functions.\n"
    "\n"
    "Output requirement:\n"
    "Return ONLY the corrected Db2 SQL query with no explanation."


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
'''
#kk

def call_mssql_model(full_query: str) -> str:
    """
    Convert MSSQL SQL -> Db2 SQL.
    1) Always apply deterministic rule-based conversion
    2) Always validate/fix using AI (AI = checker, not converter)
    """

    # 1️⃣ Rule-based deterministic conversion
    converted = apply_mssql_fallback_rules(full_query)

    # 2️⃣ AI validation & correction (safe, minimal)
    converted = validate_and_fix_db2_sql(converted)

    return converted.strip()


#kk

# ---------- CLI (for local testing) ----------
def main():
    logging.basicConfig(level=logging.ERROR, stream=sys.stderr)
    print(":speech_balloon: MSSQL → Db2 Query Converter (Deterministic + Watsonx fallback)")
    print("Enter MSSQL SQL (multi-line). Type 'convert' to run or 'quit' to exit.\n")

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
            db2_query = call_mssql_model(full_query)
            print("\n=== Converted Db2 SQL ===")
            print(db2_query)
            print("=========================\n")
            conversation_history.clear()
        else:
            conversation_history.append(user_input)


if __name__ == "__main__":
    main()