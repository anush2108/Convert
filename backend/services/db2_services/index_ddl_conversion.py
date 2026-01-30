#services/db2_services/index_ddl_conversion.py
import re
import logging
from typing import Optional, List, Dict, Any

logger = logging.getLogger(__name__)


def convert_oracle_index_to_db2(
    oracle_ddl: str,
    index_name: str,
    target_schema: str,
    use_index_tablespace: bool = False,
    index_tablespace_name: str = "MAXINDEX",
) -> str:
    """
    Convert Oracle index DDL to DB2 format.
    - If use_index_tablespace is True, adds: IN "<index_tablespace_name>"
    - Default behavior: do NOT add IN clause (safer across DB2 flavours).
    """
    try:
        logger.info(f"Converting Oracle index {index_name} to DB2")
        logger.debug(f"Oracle DDL: {oracle_ddl[:200]}...")
        
        ddl = oracle_ddl.strip()
        if ddl.endswith(';'):
            ddl = ddl[:-1]
        
        create_pattern = r'CREATE\s+(UNIQUE\s+)?INDEX\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)\s+ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)'
        create_match = re.search(create_pattern, ddl, re.IGNORECASE)
        
        if not create_match:
            logger.error(f"❌ Failed to parse basic CREATE INDEX pattern for {index_name}")
            raise ValueError(f"Could not parse Oracle index definition for {index_name}")
        
        unique_clause = create_match.group(1) or ""
        source_schema = create_match.group(2)
        index_name_parsed = create_match.group(3) or index_name
        table_schema = create_match.group(4)
        table_name = create_match.group(5)
        
        logger.debug(f"Parsed: {unique_clause.strip()} INDEX {index_name_parsed} ON {table_name}")
        
        on_table_pattern = r'ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)\s*\('
        on_table_match = re.search(on_table_pattern, ddl, re.IGNORECASE)
        if not on_table_match:
            raise ValueError("Could not find column list in index definition")
        
        open_paren_pos = on_table_match.end() - 1
        paren_count = 0
        close_paren_pos = -1
        for i, char in enumerate(ddl[open_paren_pos:], open_paren_pos):
            if char == '(':
                paren_count += 1
            elif char == ')':
                paren_count -= 1
                if paren_count == 0:
                    close_paren_pos = i
                    break
        if close_paren_pos == -1:
            raise ValueError("Could not find matching closing parenthesis for column list")
        
        columns_clause = ddl[open_paren_pos + 1:close_paren_pos].strip()
        logger.debug(f"🔍 Extracted columns clause: '{columns_clause}'")
        
        columns = parse_index_columns(columns_clause)
        if not columns:
            raise ValueError("No columns found in index definition")
        logger.debug(f"✅ Parsed {len(columns)} columns: {columns}")
        
        db2_columns = []
        for col in columns:
            try:
                db2_col = convert_oracle_column_expression_to_db2(col, target_schema)
                db2_columns.append(db2_col)
            except Exception as e:
                logger.warning(f"⚠️ Column conversion warning for '{col}': {e}")
                fallback_col = col.strip()
                if not re.search(r'\b(ASC|DESC)\s*$', fallback_col, re.IGNORECASE):
                    fallback_col += " ASC"
                db2_columns.append(fallback_col)
        
        db2_ddl_parts = []
        if unique_clause.strip().upper() == "UNIQUE":
            db2_ddl_parts.append(f"CREATE UNIQUE INDEX {target_schema}.{index_name_parsed.upper()}")
        else:
            db2_ddl_parts.append(f"CREATE INDEX {target_schema}.{index_name_parsed.upper()}")
        
        db2_ddl_parts.append(f"    ON {target_schema}.{table_name.upper()}")
        
        if len(db2_columns) == 1:
            db2_ddl_parts.append(f"    ({db2_columns[0]})")
        else:
            columns_str = ",\n        ".join(db2_columns)
            db2_ddl_parts.append(f"    ({columns_str})")
        
        # Append index tablespace clause only if explicitly requested (safe default = False)
        if use_index_tablespace and index_tablespace_name:
            # Quote the name to preserve case/spaces if provided with spaces by user
            db2_ddl_parts.append(f'    IN "{index_tablespace_name}"')
            logger.debug(f"✅ Added index tablespace clause: IN \"{index_tablespace_name}\"")
        else:
            logger.debug("ℹ️ Skipping index tablespace clause (use_index_tablespace=False)")
        
        # Parse & append additional converted options (comments/COMPRESS/PARALLEL mapping etc.)
        db2_options = parse_oracle_index_options(ddl, target_schema)
        if db2_options:
            db2_ddl_parts.extend(db2_options)
        
        final_ddl = "\n".join(db2_ddl_parts)
        logger.info(f"✅ Successfully converted Oracle index {index_name} to DB2")
        logger.debug(f"Generated DB2 DDL: {final_ddl}")
        return final_ddl

    except Exception as e:
        logger.error(f"❌ Error converting Oracle index {index_name}: {e}")
        logger.error(f"Problematic DDL: {oracle_ddl}")
        raise


def convert_mssql_index_to_db2(
    mssql_ddl: str,
    index_name: str,
    target_schema: str,
    use_index_tablespace: bool = False,
    index_tablespace_name: str = "MAXINDEX",
) -> str:
    """
    Convert MSSQL index DDL to DB2 format.
    - If use_index_tablespace is True, adds: IN "<index_tablespace_name>"
    """
    try:
        logger.info(f"Converting MSSQL index {index_name} to DB2")
        logger.debug(f"MSSQL DDL: {mssql_ddl[:200]}...")
        
        ddl = mssql_ddl.strip()
        if ddl.endswith(';'):
            ddl = ddl[:-1]
        
        create_pattern = r'CREATE\s+(UNIQUE\s+)?(?:(CLUSTERED|NONCLUSTERED)\s+)?INDEX\s+\[?(\w+)\]?\s+ON\s+(?:\[?(\w+)\]?\.)?\[?(\w+)\]?\s*\((.*?)\)(?:\s+INCLUDE\s*\((.*?)\))?'
        create_match = re.search(create_pattern, ddl, re.IGNORECASE | re.DOTALL)
        if not create_match:
            logger.error(f"❌ Failed to parse MSSQL index definition for {index_name}")
            logger.error(f"DDL content: {ddl[:500]}")
            raise ValueError(f"Could not parse MSSQL index definition for {index_name}")
        
        unique_clause = create_match.group(1) or ""
        clustered_type = create_match.group(2) or "NONCLUSTERED"
        index_name_parsed = create_match.group(3) or index_name
        table_schema = create_match.group(4)
        table_name = create_match.group(5)
        key_columns = create_match.group(6)
        include_columns = create_match.group(7)
        
        logger.debug(f"Parsed: {unique_clause.strip()} {clustered_type} INDEX {index_name_parsed} ON {table_name}")
        
        key_cols = parse_index_columns(key_columns)
        if not key_cols:
            raise ValueError("No key columns found in index definition")
        
        db2_key_columns = []
        for col in key_cols:
            try:
                db2_col = convert_mssql_column_expression_to_db2(col, target_schema)
                db2_key_columns.append(db2_col)
            except Exception as e:
                logger.warning(f"⚠️ Key column conversion warning for '{col}': {e}")
                fallback_col = col.strip()
                if not re.search(r'\b(ASC|DESC)\s*$', fallback_col, re.IGNORECASE):
                    fallback_col += " ASC"
                db2_key_columns.append(fallback_col)
        
        if include_columns:
            try:
                include_cols = parse_index_columns(include_columns)
                logger.info(f"🔄 Converting INCLUDE columns to key columns: {include_cols}")
                for col in include_cols:
                    try:
                        base_col = convert_mssql_column_expression_to_db2(col, target_schema)
                        base_col_clean = re.sub(r'\s+(ASC|DESC)\s*$', '', base_col, flags=re.IGNORECASE).strip()
                        db2_col = base_col_clean + " ASC -- Originally INCLUDE column"
                        db2_key_columns.append(db2_col)
                    except Exception as e:
                        logger.warning(f"⚠️ Include column conversion warning for '{col}': {e}")
                        db2_key_columns.append(col.strip() + " ASC -- Originally INCLUDE column")
            except Exception as e:
                logger.warning(f"⚠️ Could not parse INCLUDE columns: {e}")
        
        db2_ddl_parts = []
        if unique_clause.strip().upper() == "UNIQUE":
            db2_ddl_parts.append(f"CREATE UNIQUE INDEX {target_schema}.{index_name_parsed.upper()}")
        else:
            db2_ddl_parts.append(f"CREATE INDEX {target_schema}.{index_name_parsed.upper()}")
        
        db2_ddl_parts.append(f"    ON {target_schema}.{table_name.upper()}")
        
        if len(db2_key_columns) == 1:
            db2_ddl_parts.append(f"    ({db2_key_columns[0]})")
        else:
            columns_str = ",\n        ".join(db2_key_columns)
            db2_ddl_parts.append(f"    ({columns_str})")
        
        if use_index_tablespace and index_tablespace_name:
            db2_ddl_parts.append(f'    IN "{index_tablespace_name}"')
            logger.debug(f"✅ Added index tablespace clause: IN \"{index_tablespace_name}\"")
        else:
            logger.debug("ℹ️ Skipping index tablespace clause (use_index_tablespace=False)")
        
        db2_options = parse_mssql_index_options(ddl, clustered_type)
        if db2_options:
            db2_ddl_parts.extend(db2_options)
        
        final_ddl = "\n".join(db2_ddl_parts)
        logger.info(f"✅ Successfully converted MSSQL index {index_name} to DB2")
        logger.debug(f"Generated DB2 DDL: {final_ddl}")
        return final_ddl

    except Exception as e:
        logger.error(f"❌ Error converting MSSQL index {index_name}: {e}")
        raise


def parse_index_columns(columns_clause: str) -> List[str]:
    """
    Enhanced column parsing: respects nested parentheses and quoted identifiers.
    """
    if not columns_clause or not columns_clause.strip():
        return []
    
    logger.debug(f"🔍 Parsing columns clause: '{columns_clause}'")
    clause = columns_clause.strip()
    columns: List[str] = []
    current_column = ""
    paren_level = 0
    in_quotes = False
    quote_char = None
    i = 0
    while i < len(clause):
        char = clause[i]
        if char in ('"', "'", '[') and not in_quotes:
            in_quotes = True
            quote_char = ']' if char == '[' else char
            current_column += char
        elif char == quote_char and in_quotes:
            in_quotes = False
            quote_char = None
            current_column += char
        elif char == '(' and not in_quotes:
            paren_level += 1
            current_column += char
        elif char == ')' and not in_quotes:
            paren_level -= 1
            current_column += char
        elif char == ',' and paren_level == 0 and not in_quotes:
            col = current_column.strip()
            if col:
                columns.append(col)
                logger.debug(f"✅ Found column: '{col}'")
            current_column = ""
        else:
            current_column += char
        i += 1
    last_col = current_column.strip()
    if last_col:
        columns.append(last_col)
        logger.debug(f"✅ Found last column: '{last_col}'")
    logger.debug(f"🎯 Total columns parsed: {len(columns)}")
    return columns


def convert_oracle_column_expression_to_db2(column_expr: str, target_schema: str) -> str:
    """
    Convert Oracle column expression for index (handles ASC/DESC and common functions).
    """
    if not column_expr or not column_expr.strip():
        raise ValueError("Empty column expression")
    logger.debug(f"🔍 Converting Oracle column: '{column_expr}'")
    original_expr = column_expr.strip()
    expr = original_expr.replace('"', '').replace("'", "")
    sort_order = " ASC"
    asc_desc_match = re.search(r'\s+(ASC|DESC)\s*$', expr, re.IGNORECASE)
    if asc_desc_match:
        sort_order = " " + asc_desc_match.group(1).upper()
        expr = expr[:asc_desc_match.start()].strip()
    conversions = [
        (r'\bUPPER\s*\(\s*([^)]+)\s*\)', r'UPPER(\1)', re.IGNORECASE),
        (r'\bLOWER\s*\(\s*([^)]+)\s*\)', r'LOWER(\1)', re.IGNORECASE),
        (r'\bSUBSTR\s*\(\s*([^)]+)\s*\)', r'SUBSTR(\1)', re.IGNORECASE),
        (r'\bTRIM\s*\(\s*([^)]+)\s*\)', r'TRIM(\1)', re.IGNORECASE),
        (r'\bTO_CHAR\s*\(\s*([^)]+)\s*\)', r'CHAR(\1)', re.IGNORECASE),
        (r'\bNVL\s*\(\s*([^,]+)\s*,\s*([^)]+)\s*\)', r'COALESCE(\1, \2)', re.IGNORECASE),
    ]
    for pattern, replacement, flags in conversions:
        try:
            old_expr = expr
            expr = re.sub(pattern, replacement, expr, flags=flags)
            if expr != old_expr:
                logger.debug(f"🔄 Applied conversion: '{old_expr}' -> '{expr}'")
        except Exception as e:
            logger.warning(f"⚠️ Function conversion failed for '{pattern}': {e}")
    expr = re.sub(r'\s+', ' ', expr).strip()
    if not expr:
        logger.warning("⚠️ Expression became empty, using original")
        result = original_expr + " ASC"
    else:
        result = expr + sort_order
    logger.debug(f"✅ Final Oracle conversion result: '{result}'")
    return result


def convert_mssql_column_expression_to_db2(column_expr: str, target_schema: str) -> str:
    """
    Convert MSSQL column expression for index (handles ASC/DESC and common functions).
    """
    if not column_expr or not column_expr.strip():
        raise ValueError("Empty column expression")
    logger.debug(f"🔍 Converting MSSQL column: '{column_expr}'")
    original_expr = column_expr.strip()
    expr = original_expr.replace('[', '').replace(']', '')
    sort_order = " ASC"
    asc_desc_match = re.search(r'\s+(ASC|DESC)\s*$', expr, re.IGNORECASE)
    if asc_desc_match:
        sort_order = " " + asc_desc_match.group(1).upper()
        expr = expr[:asc_desc_match.start()].strip()
    conversions = [
        (r'\bUPPER\s*\(\s*([^)]+)\s*\)', r'UPPER(\1)', re.IGNORECASE),
        (r'\bLOWER\s*\(\s*([^)]+)\s*\)', r'LOWER(\1)', re.IGNORECASE),
        (r'\bLEN\s*\(\s*([^)]+)\s*\)', r'LENGTH(\1)', re.IGNORECASE),
        (r'\bLTRIM\s*\(\s*([^)]+)\s*\)', r'LTRIM(\1)', re.IGNORECASE),
        (r'\bRTRIM\s*\(\s*([^)]+)\s*\)', r'RTRIM(\1)', re.IGNORECASE),
        (r'\bISNULL\s*\(\s*([^,]+)\s*,\s*([^)]+)\s*\)', r'COALESCE(\1, \2)', re.IGNORECASE),
        (r'\bSUBSTRING\s*\(\s*([^)]+)\s*\)', r'SUBSTR(\1)', re.IGNORECASE),
    ]
    for pattern, replacement, flags in conversions:
        try:
            old_expr = expr
            expr = re.sub(pattern, replacement, expr, flags=flags)
            if expr != old_expr:
                logger.debug(f"🔄 Applied conversion: '{old_expr}' -> '{expr}'")
        except Exception as e:
            logger.warning(f"⚠️ Function conversion failed for '{pattern}': {e}")
    expr = re.sub(r'\s+', ' ', expr).strip()
    if not expr:
        logger.warning("⚠️ Expression became empty, using original")
        result = original_expr + " ASC"
    else:
        result = expr + sort_order
    logger.debug(f"✅ Final MSSQL conversion result: '{result}'")
    return result


def parse_oracle_index_options(ddl: str, target_schema: str) -> List[str]:
    """
    Parse Oracle-specific index options and convert to DB2-friendly comments/options.
    """
    options: List[str] = []
    tablespace_match = re.search(r'TABLESPACE\s+([A-Z0-9_"]+)', ddl, re.IGNORECASE)
    if tablespace_match:
        tablespace = tablespace_match.group(1).strip('"')
        logger.debug(f"🔄 Oracle TABLESPACE detected: {tablespace}")
        options.append(f"    -- Originally used TABLESPACE {tablespace}")
    if re.search(r'\bPARALLEL\b', ddl, re.IGNORECASE):
        logger.debug("🔄 Oracle PARALLEL detected")
        options.append("    -- Originally built with PARALLEL")
    if re.search(r'\bCOMPRESS\b', ddl, re.IGNORECASE):
        logger.debug("🔄 Oracle COMPRESS detected")
        options.append("    COMPRESS YES")
    if re.search(r'\bREVERSE\b', ddl, re.IGNORECASE):
        logger.debug("🔄 Oracle REVERSE detected")
        options.append("    -- Originally a REVERSE index")
    return options


def parse_mssql_index_options(ddl: str, clustered_type: str) -> List[str]:
    """
    Parse MSSQL-specific index options and convert to DB2-friendly comments/options.
    """
    options: List[str] = []
    if clustered_type.upper() == "CLUSTERED":
        logger.debug("🔄 MSSQL CLUSTERED index detected")
        options.append("    -- Originally a CLUSTERED index in MSSQL")
    else:
        logger.debug("🔄 MSSQL NONCLUSTERED index detected")
    fillfactor_match = re.search(r'FILLFACTOR\s*=\s*(\d+)', ddl, re.IGNORECASE)
    if fillfactor_match:
        fillfactor = int(fillfactor_match.group(1))
        pctfree = 100 - fillfactor
        logger.debug(f"🔄 MSSQL FILLFACTOR {fillfactor} -> DB2 PCTFREE {pctfree}")
        if 0 <= pctfree <= 99:
            options.append(f"    PCTFREE {pctfree}")
        else:
            options.append(f"    -- Original FILLFACTOR was {fillfactor}")
    if re.search(r'\bONLINE\s*=\s*ON\b', ddl, re.IGNORECASE):
        logger.debug("🔄 MSSQL ONLINE detected")
        options.append("    -- Originally built ONLINE")
    if re.search(r'\bPAD_INDEX\s*=\s*ON\b', ddl, re.IGNORECASE):
        logger.debug("🔄 MSSQL PAD_INDEX detected")
        options.append("    -- Originally used PAD_INDEX")
    return options


def convert_index_ddl(
    source_ddl: str,
    index_name: str,
    source_type: str,
    target_schema: str,
    use_index_tablespace: bool = False,
    index_tablespace_name: str = "MAXINDEX",
) -> str:
    """
    Main conversion function that routes to appropriate converter.
    - use_index_tablespace controls whether to include IN "<name>".
    """
    try:
        if not source_ddl or not source_ddl.strip():
            raise ValueError(f"Empty DDL provided for index {index_name}")
        if not target_schema or not target_schema.strip():
            raise ValueError(f"Target schema is required for index {index_name}")
        logger.info(f"Converting {source_type.upper()} index {index_name} to DB2")
        if source_type.lower() == "oracle":
            return convert_oracle_index_to_db2(
                source_ddl,
                index_name,
                target_schema,
                use_index_tablespace=use_index_tablespace,
                index_tablespace_name=index_tablespace_name,
            )
        elif source_type.lower() in ["mssql", "sqlserver"]:
            return convert_mssql_index_to_db2(
                source_ddl,
                index_name,
                target_schema,
                use_index_tablespace=use_index_tablespace,
                index_tablespace_name=index_tablespace_name,
            )
        else:
            raise ValueError(f"Unsupported source type for indexes: {source_type}")
    except Exception as e:
        logger.error(f"❌ Failed to convert {source_type} index {index_name}: {e}")
        raise


# Debug helper (unchanged)
def debug_index_parsing(ddl: str, index_name: str):
    print(f"\n🔍 DEBUGGING INDEX: {index_name}")
    print(f"DDL: {ddl}")
    if "DESCRIPTION" in ddl and "(" in ddl.split("DESCRIPTION")[-1]:
        print("⚠️  ISSUE DETECTED: Complex column expressions with nested parentheses")
        print("💡 SOLUTION: Using enhanced parenthesis matching parser")
    try:
        result = convert_index_ddl(ddl, index_name, "oracle", "TEST_SCHEMA")
        print("✅ PARSING SUCCESSFUL")
        print("Result:", result)
    except Exception as e:
        print("❌ PARSING FAILED:", e)
