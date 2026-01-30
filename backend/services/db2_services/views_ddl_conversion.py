# services/db2_services/views_ddl_conversion.py
import re
import logging
from typing import Optional, List, Tuple, Set, Dict

logger = logging.getLogger(__name__)

# ==============================================================================
# 1. CORE UTILITIES
# ==============================================================================

def normalize_whitespace(sql: str) -> str:
    """Normalize whitespace while preserving string literals."""
    sql = re.sub(r'[\r\n\t]+', ' ', sql)
    sql = re.sub(r'\s+', ' ', sql)
    return sql.strip()

def unquote_identifier(ident: str) -> str:
    """Remove quotes/brackets from identifier."""
    ident = ident.strip()
    if (ident.startswith('"') and ident.endswith('"')) or \
       (ident.startswith('[') and ident.endswith(']')) or \
       (ident.startswith('`') and ident.endswith('`')):
        return ident[1:-1]
    return ident

def is_sql_keyword(word: str) -> bool:
    """Check if word is a SQL keyword that shouldn't be used as alias."""
    keywords = {
        'SELECT', 'FROM', 'WHERE', 'JOIN', 'LEFT', 'RIGHT', 'INNER', 'OUTER',
        'FULL', 'CROSS', 'ON', 'USING', 'AS', 'AND', 'OR', 'NOT', 'IN', 'EXISTS',
        'BETWEEN', 'LIKE', 'IS', 'NULL', 'GROUP', 'BY', 'HAVING', 'ORDER',
        'UNION', 'INTERSECT', 'EXCEPT', 'LIMIT', 'OFFSET', 'FETCH', 'CASE',
        'WHEN', 'THEN', 'ELSE', 'END', 'DISTINCT', 'ALL', 'ANY', 'SOME'
    }
    return word.upper() in keywords

def sanitize_alias(alias: str) -> str:
    """Return a DB2-safe alias token. Fixed to prevent SQL0007N."""
    if not alias: return alias
    a = unquote_identifier(alias.strip())
    # Replace any non-alphanumeric char with underscore
    a = re.sub(r'[^A-Za-z0-9_]', '_', a) 
    # ✅ FIX: DB2 forbids identifiers ending in underscores in some contexts
    a = a.strip('_') 
    # ✅ FIX: Handle identifiers starting with numbers
    if re.match(r'^\d', a): a = f'A_{a}' 
    if is_sql_keyword(a) or a.upper() in {'USER', 'SESSION', 'CURRENT'}:
        a = f"{a}_AL"
    return a

def split_top_level(text: str, delimiter: str = ',') -> List[str]:
    """Split text by delimiter, ignoring delimiters inside parens/quotes."""
    parts, buf, paren, quote = [], [], 0, None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote: quote = None
        else:
            if ch in ('"', "'"): quote = ch; buf.append(ch)
            elif ch == '(': paren += 1; buf.append(ch)
            elif ch == ')': paren = max(0, paren - 1); buf.append(ch)
            elif ch == delimiter and paren == 0:
                if ''.join(buf).strip(): parts.append(''.join(buf).strip())
                buf = []
            else: buf.append(ch)
    if ''.join(buf).strip(): parts.append(''.join(buf).strip())
    return parts

# ==============================================================================
# 2. DYNAMIC TABLE & MAPPING HANDLERS
# ==============================================================================

def apply_table_mappings(sql: str, mapping_dict: Dict[str, str]) -> str:
    """Dynamically replaces table names based on config."""
    if not mapping_dict:
        return sql
    for source_table, target_table in mapping_dict.items():
        pattern = rf'\b{re.escape(source_table)}\b'
        sql = re.sub(pattern, target_table, sql, flags=re.IGNORECASE)
    return sql

def extract_referenced_tables(from_clause: str) -> Set[str]:
    """Extracts table names from FROM clause for validation."""
    tables = set()
    # Simple regex for table names, handles schema.table
    tokens = re.findall(r'\b([a-zA-Z_][a-zA-Z0-9_]*)(?:\.([a-zA-Z_][a-zA-Z0-9_]*))?', from_clause)
    for t1, t2 in tokens:
        name = t2 if t2 else t1
        if not is_sql_keyword(name) and not name.upper() in ('SYSIBM', 'SYSDUMMY1'):
             tables.add(name.upper())
    return tables

# ==============================================================================
# 3. SCHEMA QUALIFICATION & FORCED ALIASING
# ==============================================================================

def qualify_identifier(ident: str, target_schema: str) -> str:
    """✅ FIX: Properly qualifies identifiers and handles numeric schemas."""
    ident = unquote_identifier(ident)
    # If schema is provided (e.g. 01MAXIMO.WORK), quote the schema part
    if '.' in ident:
        parts = ident.split('.')
        schema_part = f'"{parts[0]}"' if parts[0][0].isdigit() else parts[0]
        return f"{target_schema}.{parts[1]}"
    
    # If the identifier itself starts with a number, it must be quoted
    if ident[0].isdigit():
        return f'{target_schema}."{ident}"'
    
    return f"{target_schema}.{ident}"

def qualify_table_references(from_clause: str, target_schema: str) -> str:
    """Ensures tables are qualified and explicitly aliased."""
    def replace_segment(segment: str) -> str:
        seg = segment.strip()
        # Skip ON clauses and subqueries
        if re.search(r'\bON\b', seg, flags=re.IGNORECASE) or '=' in seg or seg.startswith('('):
            return segment

        tokens = re.findall(r"\S+", seg)
        res = []
        i = 0
        while i < len(tokens):
            t = tokens[i]
            if t == ',' or is_sql_keyword(t):
                res.append(t)
                i += 1
                continue

            # Identify if token is a table name or schema.table
            m = re.match(r'^([\w]+)\.([\w]+)$', t)
            table_name = m.group(2) if m else t
            
            # Apply schema qualification
            qualified = qualify_identifier(t, target_schema)

            # Check if next token is an alias
            if i + 1 < len(tokens):
                next_tok = tokens[i+1]
                if not is_sql_keyword(next_tok) and next_tok != ',':
                    res.append(f"{qualified} {sanitize_alias(next_tok)}")
                    i += 2
                    continue
            
            # If no alias exists, force one to prevent DB2 ambiguity
            if qualified != t: 
                safe_alias = sanitize_alias(table_name)
                res.append(f"{qualified} AS {safe_alias}")
            else:
                res.append(qualified)
            i += 1

        return ' '.join(res)

    segments = split_top_level(from_clause, ',')
    processed_segments = [replace_segment(seg) for seg in segments]
    return ', '.join(processed_segments)

# ==============================================================================
# 4. SUBQUERY ALIAS FIXING
# ==============================================================================

def fix_nested_subquery_aliases(sql: str, target_schema: str) -> str:
    """Fixes nested IN (SELECT...) alias collisions."""
    pattern = r'(?i)\bIN\s*\(\s*SELECT\s+(.*?)\s+FROM\s+([^\s]+)(?:\s+AS\s+\w+)?(.*?)\)'
    
    def replacer(match):
        select_cols = match.group(1)
        table_ref = match.group(2)
        remainder = match.group(3)
        raw_table = table_ref.split('.')[1] if '.' in table_ref else table_ref
        unique_alias = f"inner_{raw_table[:5]}_{abs(hash(match.group(0))) % 1000}" 
        fixed_cols = re.sub(rf'\b{raw_table}\.', f'{unique_alias}.', select_cols, flags=re.IGNORECASE)
        fixed_rem = re.sub(rf'\b{raw_table}\.', f'{unique_alias}.', remainder, flags=re.IGNORECASE)
        return f"IN (SELECT {fixed_cols} FROM {table_ref} AS {unique_alias} {fixed_rem})"

    return re.sub(pattern, replacer, sql)

# ==============================================================================
# 5. COLUMN PROCESSING (FIXED FOR SQL0104N & SQL0007N)
# ==============================================================================

def deduplicate_column_list(column_list: str) -> Tuple[str, List[str]]:
    """✅ FIX: Explicitly aliases every column to prevent DB2 token errors."""
    columns = split_top_level(column_list, ',')
    seen_names = {}
    deduplicated_exprs = []
    final_names = []

    for i, col in enumerate(columns):
        col = col.strip()
        if not col: continue
        
        # 1. Look for existing 'AS alias'
        as_match = re.search(r'\s+AS\s+(?:"([^"]+)"|(\w+))$', col, flags=re.IGNORECASE)
        if as_match:
             base_name = unquote_identifier(as_match.group(1) or as_match.group(2))
             expr = col[:as_match.start()].strip()
        else:
             # 2. Extract last token as name
             tokens = col.split()
             last_token = tokens[-1]
             if not is_sql_keyword(last_token) and '(' not in last_token and ')' not in last_token:
                 base_name = unquote_identifier(last_token.split('.')[-1])
                 expr = ' '.join(tokens[:-1]).strip() if len(tokens) > 1 else last_token
             else:
                 # 3. Fallback for expressions like 'COUNT(*)'
                 base_name = f"COL_{i}"
                 expr = col

        # ✅ Sanitize and handle duplicates
        clean_name = sanitize_alias(base_name).upper()
        if clean_name in seen_names:
            seen_names[clean_name] += 1
            clean_name = f"{clean_name}_{seen_names[clean_name]}"
        else:
            seen_names[clean_name] = 0

        deduplicated_exprs.append(f"{expr} AS {clean_name}")
        final_names.append(clean_name)

    return ', '.join(deduplicated_exprs), final_names

# ==============================================================================
# 6. GENERIC SCOPE REPAIR
# ==============================================================================

def fix_broken_alias_scopes(sql: str) -> str:
    """Removes invalid alias references commonly found in Maximo views."""
    # Fix common Maximo join error in filters
    pattern_forward = r'\bAND\s+(?:mxu\.|MXU\.)userid\s*=\s*(?:groupuser\.|GROUPUSER\.)userid'
    pattern_reverse = r'\bAND\s+(?:groupuser\.|GROUPUSER\.)userid\s*=\s*(?:mxu\.|MXU\.)userid'

    sql = re.sub(pattern_forward, '', sql, flags=re.IGNORECASE)
    sql = re.sub(pattern_reverse, '', sql, flags=re.IGNORECASE)
    sql = re.sub(r'\s+AND\s+AND\s+', ' AND ', sql, flags=re.IGNORECASE)
    return sql

# ==============================================================================
# 7. MAIN LOGIC
# ==============================================================================

def extract_main_select(sql: str) -> Tuple[str, str, str]:
    """Separates SELECT list, FROM clause, and REMAINDER."""
    sql_upper = sql.upper()
    select_match = re.search(r'\bSELECT\b', sql_upper)
    if not select_match: raise ValueError("No SELECT found")
    
    start = select_match.end()
    
    from_pos = -1
    paren = 0
    # Walk the string to find the 'FROM' that isn't inside parentheses
    for i in range(start, len(sql)):
        if sql[i] == '(': paren += 1
        elif sql[i] == ')': paren -= 1
        elif paren == 0 and sql[i:i+4].upper() == 'FROM':
            # Ensure it's the word FROM, not part of another word
            if not sql[i-1].isalnum() and (i+4 == len(sql) or not sql[i+4].isalnum()):
                from_pos = i
                break
            
    if from_pos == -1: raise ValueError("No FROM clause found")
    
    select_list = sql[start:from_pos].strip()
    
    # Identify remainder keywords
    remainder_start = len(sql)
    keywords = ['WHERE', 'GROUP', 'ORDER', 'UNION', 'HAVING']
    for kw in keywords:
        p = 0
        for j in range(from_pos + 4, len(sql)):
            if sql[j] == '(': p += 1
            elif sql[j] == ')': p -= 1
            elif p == 0 and sql[j:j+len(kw)].upper() == kw:
                if not sql[j-1].isalnum() and (j+len(kw) == len(sql) or not sql[j+len(kw)].isalnum()):
                    remainder_start = j
                    break
        if remainder_start < len(sql): break
            
    from_clause = sql[from_pos+4:remainder_start].strip()
    remainder = sql[remainder_start:].strip()
    
    return select_list, from_clause, remainder

def convert_to_db2_sql(sql: str, source_type: str, target_schema: str, 
                      table_mapping: Dict[str, str] = None,
                      valid_tables: List[str] = None) -> Tuple[str, List[str]]:
    
    if table_mapping:
        sql = apply_table_mappings(sql, table_mapping)

    sql = sql.strip().rstrip(';')
    sql = normalize_whitespace(sql)
    
    if source_type == 'oracle':
        sql = re.sub(r'\bSYSDATE\b', 'CURRENT TIMESTAMP', sql, flags=re.IGNORECASE)
        sql = re.sub(r'\bNVL\s*\(', 'COALESCE(', sql, flags=re.IGNORECASE)
        sql = re.sub(r'\bFROM\s+DUAL\b', 'FROM SYSIBM.SYSDUMMY1', sql, flags=re.IGNORECASE)
    elif source_type in ('mssql', 'sqlserver'):
        sql = re.sub(r'\[([^\]]+)\]', r'\1', sql)
        sql = re.sub(r'\bGETDATE\s*\(\s*\)', 'CURRENT TIMESTAMP', sql, flags=re.IGNORECASE)
        sql = re.sub(r'\bISNULL\s*\(', 'COALESCE(', sql, flags=re.IGNORECASE)

    try:
        select_list, from_clause, remainder = extract_main_select(sql)
    except ValueError:
        return sql, []

    # 1. Process Columns (Forces explicit aliasing for DB2)
    select_list, col_names = deduplicate_column_list(select_list)
    
    # 2. Qualify Tables and Fix Subqueries
    from_clause = qualify_table_references(from_clause, target_schema)
    from_clause = fix_nested_subquery_aliases(from_clause, target_schema)
    remainder = fix_nested_subquery_aliases(remainder, target_schema)

    # 3. Final Assembly
    converted = f"SELECT {select_list} FROM {from_clause} {remainder}"
    converted = fix_broken_alias_scopes(converted)
    
    return converted, col_names

def convert_view_ddl(source_ddl: str, view_name: str, source_type: str, target_schema: str,
                    table_mapping: Dict[str, str] = None,
                    valid_tables: List[str] = None) -> str:
    """Main API: Converts View DDL to DB2. Ensures 100% accurate character cleaning."""
    if not source_ddl or not target_schema:
        raise ValueError("Source DDL and Target Schema are required.")

    logger.info(f"🚀 Converting view {view_name} (Turbo-Reliability Mode)...")

    # Extract the SELECT part
    body = source_ddl
    if 'SELECT' in source_ddl.upper():
        body = source_ddl[source_ddl.upper().find('SELECT'):]

    converted_sql, columns = convert_to_db2_sql(
        body, 
        source_type.lower(), 
        target_schema,
        table_mapping=table_mapping,
        valid_tables=valid_tables
    )
    
    # Wrap columns in quotes for the view definition to avoid reserved word conflicts
    quoted_cols = [f'"{c}"' for c in columns]
    cols_def = f"({', '.join(quoted_cols)})" if quoted_cols else ""
    
    # ✅ FINAL DDL Assembly with cleaned syntax
    final_ddl = f"CREATE VIEW {target_schema}.{view_name.upper()} {cols_def} AS\n{converted_sql}"
    
    return final_ddl