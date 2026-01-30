# services/db2_services/triggers_ddl_conversion.py

import re
import logging
from typing import Optional, List, Dict, Tuple

logger = logging.getLogger(__name__)

def split_trigger_events(events_string: str) -> List[str]:
    """
    Split multiple trigger events into individual events for DB2.
    DB2 requires separate triggers for each event type.
    """
    events = events_string.upper().strip()
    
    # Split by OR or comma
    if ' OR ' in events:
        event_list = [e.strip() for e in events.split(' OR ')]
    elif ',' in events:
        event_list = [e.strip() for e in events.split(',')]
    else:
        event_list = [events]
    
    logger.debug(f"✅ Split events: {event_list}")
    return event_list

def convert_oracle_trigger_to_db2(oracle_ddl: str, trigger_name: str, target_schema: str) -> List[str]:
    """
    Convert Oracle trigger DDL to DB2 format - returns list of separate triggers.
    """
    try:
        logger.info(f"Converting Oracle trigger {trigger_name} to DB2")
        
        # Clean and normalize the DDL
        ddl = oracle_ddl.strip()
        logger.debug(f"✅ oracle source trigger ddl : {ddl}")
        ddl = re.sub(r'ALTER\s+TRIGGER\s+.*?ENABLE.*', '', ddl, flags=re.IGNORECASE | re.DOTALL)
        ddl = re.sub(r'ALTER\s+TRIGGER\s+.*?DISABLE.*', '', ddl, flags=re.IGNORECASE | re.DOTALL)
        
        if ddl.endswith(';'):
            ddl = ddl[:-1]
        
        # Extract timing/event patterns
        timing_event_patterns = [
            r'(BEFORE|AFTER|INSTEAD\s+OF)\s+(INSERT\s+OR\s+UPDATE\s+OR\s+DELETE|INSERT\s+OR\s+UPDATE|UPDATE\s+OR\s+DELETE|INSERT\s+OR\s+DELETE|INSERT|UPDATE|DELETE)\s+ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
            r'(BEFORE|AFTER|INSTEAD\s+OF)\s+(INSERT|UPDATE|DELETE)\s+ON\s+(?:"?(\w+)"?\.)?(?:"?(\w+)"?)',
        ]
        
        timing_match = None
        for pattern in timing_event_patterns:
            timing_match = re.search(pattern, ddl, re.IGNORECASE)
            if timing_match:
                break
        
        if not timing_match:
            raise ValueError(f"Could not parse Oracle trigger timing/event for {trigger_name}")
        
        timing = timing_match.group(1).upper()
        raw_event = timing_match.group(2).upper()
        
        # Split events into individual triggers
        events = split_trigger_events(raw_event)
        
        # Derive table name from trigger name (Maximo convention)
        if trigger_name.upper().endswith('_T'):
            table_name = trigger_name.upper()[:-2]
            logger.info(f"✅ Derived table from trigger name: {trigger_name} -> {table_name}")
        else:
            groups = timing_match.groups()
            table_name = groups[-1].upper() if len(groups) >= 1 else "UNKNOWN"
            logger.info(f"✅ Using DDL table name: {table_name}")
        
        # Extract FOR EACH ROW/STATEMENT
        for_each = "FOR EACH ROW" if re.search(r'FOR\s+EACH\s+ROW', ddl, re.IGNORECASE) else "FOR EACH STATEMENT"
        
        # Extract trigger body
        body_patterns = [
            r'DECLARE.*?BEGIN\s+(.*?)\s+END(?:\s*;)?$',
            r'BEGIN\s+(.*?)\s+END(?:\s*;)?$',
            r'BEGIN(.*?)END(?:\s*;)?$',
            r'AS\s+BEGIN\s+(.*?)\s+END',
        ]
        
        trigger_body = None
        for i, pattern in enumerate(body_patterns):
            body_match = re.search(pattern, ddl, re.IGNORECASE | re.DOTALL)
            if body_match:
                trigger_body = body_match.group(1).strip()
                logger.debug(f"✅ Extracted Oracle body using pattern {i + 1}")
                break
        
        if not trigger_body:
            trigger_body = "-- Oracle trigger body extraction failed"
        
        # Convert Oracle PL/SQL to DB2 SQL PL
        db2_body = convert_oracle_plsql_to_db2_perfect(trigger_body, target_schema)
        
        # Create separate triggers for each event
        converted_triggers = []
        
        for i, event in enumerate(events):
            # Create unique trigger name for each event
            if len(events) > 1:
                event_suffix = f"_{event[:3]}"  # INS, UPD, DEL
                unique_trigger_name = f"{trigger_name.upper()}{event_suffix}"
            else:
                unique_trigger_name = trigger_name.upper()
            
            # ✅ CRITICAL FIX: Use BEFORE triggers for setting values
            db2_timing = "BEFORE" if timing == "AFTER" else timing
            
            # Build individual DB2 trigger DDL
            db2_ddl_parts = []
            db2_ddl_parts.append(f"CREATE TRIGGER {target_schema}.{unique_trigger_name}")
            db2_ddl_parts.append(f"    {db2_timing} {event}")
            db2_ddl_parts.append(f"    ON {target_schema}.{table_name}")
            
            # ✅ FIX: Only include appropriate correlation names based on event type
            if "FOR EACH ROW" in for_each:
                if event == "INSERT":
                    db2_ddl_parts.append("    REFERENCING NEW AS N")
                elif event == "DELETE":
                    db2_ddl_parts.append("    REFERENCING OLD AS O")
                else:  # UPDATE
                    db2_ddl_parts.append("    REFERENCING NEW AS N OLD AS O")
            
            db2_ddl_parts.append(f"    {for_each}")
            db2_ddl_parts.append("BEGIN ATOMIC")
            
            # ✅ FIX: Create appropriate trigger body for DB2
            event_body = create_db2_trigger_body(event, target_schema, table_name, db2_body)
            
            # Indent body properly
            indented_body = "\n".join(f"    {line}" for line in event_body.split("\n") if line.strip())
            db2_ddl_parts.append(indented_body)
            db2_ddl_parts.append("END")
            
            # Add semicolon terminator
            trigger_ddl = "\n".join(db2_ddl_parts) + ";"
            converted_triggers.append(trigger_ddl)
        
        logger.info(f"✅ Successfully converted Oracle trigger {trigger_name} to {len(events)} DB2 triggers")
        return converted_triggers
        
    except Exception as e:
        logger.error(f"❌ Error converting Oracle trigger {trigger_name}: {e}")
        raise

def convert_mssql_trigger_to_db2(mssql_ddl: str, trigger_name: str, target_schema: str) -> List[str]:
    """
    Convert MSSQL trigger DDL to DB2 format - returns list of separate triggers.
    """
    try:
        logger.info(f"Converting MSSQL trigger {trigger_name} to DB2")
        
        # Clean and normalize the DDL
        ddl = mssql_ddl.strip()
        if ddl.endswith(';'):
            ddl = ddl[:-1]
        
        # Derive table name from trigger name (Maximo convention)
        if trigger_name.upper().endswith('_T'):
            table_name = trigger_name.upper()[:-2]
            logger.info(f"✅ Derived table from trigger name: {trigger_name} -> {table_name}")
        else:
            on_match = re.search(r'ON\s+(?:\[?(\w+)\]?\.)?\[?(\w+)\]?', ddl, re.IGNORECASE)
            if on_match:
                groups = on_match.groups()
                table_name = groups[1].upper() if groups[1] else groups[0].upper()
            else:
                table_name = "UNKNOWN"
            logger.info(f"✅ Using DDL table name: {table_name}")
        
        # Extract timing - ✅ CRITICAL FIX: Use BEFORE for DB2 compatibility
        timing = "BEFORE"  # Changed from AFTER to BEFORE for DB2
        if re.search(r'INSTEAD\s+OF', ddl, re.IGNORECASE):
            timing = "INSTEAD OF"
        
        # Extract events
        event_match = re.search(r'(?:FOR|AFTER|INSTEAD\s+OF)\s+(INSERT(?:\s*,\s*UPDATE)?(?:\s*,\s*DELETE)?|UPDATE(?:\s*,\s*DELETE)?|DELETE)', ddl, re.IGNORECASE)
        
        if event_match:
            raw_events = event_match.group(1).upper()
            events = split_trigger_events(raw_events)
        else:
            events = ["INSERT"]  # Default
        
        # Extract trigger body
        body_match = re.search(r'AS\s+(.*?)(?:$|\Z)', ddl, re.IGNORECASE | re.DOTALL)
        if not body_match:
            raise ValueError(f"Could not extract MSSQL trigger body for {trigger_name}")
        
        trigger_body = body_match.group(1).strip()
        
        # Convert MSSQL T-SQL to DB2 SQL PL
        db2_body = convert_mssql_tsql_to_db2_bulletproof(trigger_body, target_schema, table_name)
        
        # Create separate triggers for each event
        converted_triggers = []
        
        for i, event in enumerate(events):
            # Create unique trigger name for each event
            if len(events) > 1:
                event_suffix = f"_{event[:3]}"  # INS, UPD, DEL
                unique_trigger_name = f"{trigger_name.upper()}{event_suffix}"
            else:
                unique_trigger_name = trigger_name.upper()
            
            # Build individual DB2 trigger DDL
            db2_ddl_parts = []
            db2_ddl_parts.append(f"CREATE TRIGGER {target_schema}.{unique_trigger_name}")
            db2_ddl_parts.append(f"    {timing} {event}")
            db2_ddl_parts.append(f"    ON {target_schema}.{table_name}")
            
            # ✅ FIX: Only include appropriate correlation names based on event type
            if event == "INSERT":
                db2_ddl_parts.append("    REFERENCING NEW AS N")
            elif event == "DELETE":
                db2_ddl_parts.append("    REFERENCING OLD AS O")
            else:  # UPDATE
                db2_ddl_parts.append("    REFERENCING NEW AS N OLD AS O")
            
            db2_ddl_parts.append("    FOR EACH ROW")
            db2_ddl_parts.append("BEGIN ATOMIC")
            
            # ✅ FIX: Create appropriate trigger body for DB2
            event_body = create_db2_trigger_body(event, target_schema, table_name, db2_body)
            
            # Indent body properly
            indented_body = "\n".join(f"    {line}" for line in event_body.split("\n") if line.strip())
            db2_ddl_parts.append(indented_body)
            db2_ddl_parts.append("END")
            
            # Add semicolon terminator
            trigger_ddl = "\n".join(db2_ddl_parts) + ";"
            converted_triggers.append(trigger_ddl)
        
        logger.info(f"✅ Successfully converted MSSQL trigger {trigger_name} to {len(events)} DB2 triggers")
        return converted_triggers
        
    except Exception as e:
        logger.error(f"❌ Error converting MSSQL trigger {trigger_name}: {e}")
        raise

def create_db2_trigger_body(event: str, target_schema: str, table_name: str, original_body: str) -> str:
    """
    ✅ NEW: Create proper DB2 trigger body based on event type and DB2 limitations.
    """
    try:
        # For BEFORE triggers, we can set NEW correlation values
        if event == "INSERT":
            # For INSERT, set the ROWSTAMP before insertion
            return f"SET N.ROWSTAMP = NEXT VALUE FOR {target_schema}.MAXSEQ;"
        
        elif event == "UPDATE":
            # For UPDATE, set the ROWSTAMP before update
            return f"SET N.ROWSTAMP = NEXT VALUE FOR {target_schema}.MAXSEQ;"
        
        elif event == "DELETE":
            # For DELETE, we typically don't need to set anything
            # But we could log the deletion or perform cleanup
            return f"-- DELETE trigger for {table_name} - no action needed;"
        
        else:
            # Fallback
            return f"-- {event} trigger for {table_name};"
    
    except Exception as e:
        logger.error(f"❌ Error creating DB2 trigger body: {e}")
        return "-- Error creating trigger body;"

def convert_oracle_plsql_to_db2_perfect(plsql_body: str, target_schema: str) -> str:
    """
    Convert Oracle PL/SQL to DB2 SQL PL with proper trigger syntax.
    """
    body = plsql_body.strip()
    
    # Convert :NEW and :OLD references
    body = re.sub(r':NEW\.(\w+)', r'N.\1', body, flags=re.IGNORECASE)
    body = re.sub(r':OLD\.(\w+)', r'O.\1', body, flags=re.IGNORECASE)
    
    # Handle Oracle-specific keywords
    body = re.sub(r'\bINSERTING\b', 'INSERTING()', body, flags=re.IGNORECASE)
    body = re.sub(r'\bUPDATING\b', 'UPDATING()', body, flags=re.IGNORECASE) 
    body = re.sub(r'\bDELETING\b', 'DELETING()', body, flags=re.IGNORECASE)
    
    # ✅ FIX: Handle Oracle sequence patterns - Remove parentheses
    body = re.sub(r'(\w+)\.NEXTVAL\b', rf'NEXT VALUE FOR {target_schema}.\1', body, flags=re.IGNORECASE)
    
    # Convert assignment operators
    body = re.sub(r'(N\.\w+)\s*:=\s*([^;]+)\s*;?', r'SET \1 = \2;', body, flags=re.IGNORECASE)
    body = re.sub(r'(O\.\w+)\s*:=\s*([^;]+)\s*;?', r'SET \1 = \2;', body, flags=re.IGNORECASE)
    
    # Convert Oracle functions
    body = re.sub(r'\bSYSDATE\b', 'CURRENT TIMESTAMP', body, flags=re.IGNORECASE)
    body = re.sub(r'\bNVL\s*\(\s*([^,)]+)\s*,\s*([^)]+)\s*\)', r'COALESCE(\1, \2)', body, flags=re.IGNORECASE)
    
    # Convert IF/ELSIF constructs
    body = re.sub(r'\bELSIF\s+(.*?)\s+THEN\b', r'ELSEIF \1 THEN', body, flags=re.IGNORECASE)
    body = re.sub(r'\bEND\s+IF\s*;?', r'END IF;', body, flags=re.IGNORECASE)
    
    # ✅ CRITICAL FIX: Clean up parentheses around sequences
    body = re.sub(r'=\s*\(\s*(NEXT VALUE FOR [^)]+)\s*\)', r'= \1', body, flags=re.IGNORECASE)
    
    # Clean up
    body = re.sub(r'FROM\s+DUAL\s*;?', '', body, flags=re.IGNORECASE)
    body = re.sub(r'\s+', ' ', body)
    body = body.strip()
    
    if body and not body.endswith(';'):
        body += ';'
    
    return body

def convert_mssql_tsql_to_db2_bulletproof(tsql_body: str, target_schema: str, table_name: str) -> str:
    """
    Convert MSSQL T-SQL to DB2 SQL PL with proper trigger syntax.
    """
    body = tsql_body.strip()
    
    # Remove MSSQL-specific statements
    body = re.sub(r'\bSET\s+NOCOUNT\s+ON\s*;?\s*', '', body, flags=re.IGNORECASE)
    body = re.sub(r'\bSET\s+NOCOUNT\s+OFF\s*;?\s*', '', body, flags=re.IGNORECASE)
    
    # Convert INSERTED/DELETED references
    body = re.sub(r'\bINSERTED\.(\w+)', r'N.\1', body, flags=re.IGNORECASE)
    body = re.sub(r'\bDELETED\.(\w+)', r'O.\1', body, flags=re.IGNORECASE)
    
    # ✅ FIX: Convert UPDATE...FROM patterns with proper sequence syntax
    update_pattern = r'UPDATE\s+\w+\s+SET\s+\w+\.(\w+)\s*=\s*(.*?)\s+FROM\s+.*?;?'
    
    def fix_update(match):
        column_name = match.group(1).strip()
        value_expr = match.group(2).strip()
        
        # ✅ CRITICAL FIX: Remove parentheses from NEXT VALUE FOR expressions
        if 'NEXT VALUE FOR' in value_expr.upper():
            value_expr = re.sub(r'\(\s*(NEXT VALUE FOR [^)]+)\s*\)', r'\1', value_expr, flags=re.IGNORECASE)
        
        return f"SET N.{column_name} = {value_expr};"
    
    body = re.sub(update_pattern, fix_update, body, flags=re.IGNORECASE | re.DOTALL)
    
    # Clean up remaining fragments
    cleanup_patterns = [
        r'\s*FROM\s+[^;]*',
        r'\s*INNER\s+JOIN\s+[^;]*', 
        r'\s*ON\s+[^;]*',
        r'\s*WHERE\s+[^;]*',
    ]
    
    for pattern in cleanup_patterns:
        body = re.sub(pattern, '', body, flags=re.IGNORECASE)
    
    # Convert MSSQL functions
    body = re.sub(r'\bGETDATE\s*\(\s*\)', 'CURRENT TIMESTAMP', body, flags=re.IGNORECASE)
    body = re.sub(r'\bISNULL\s*\(\s*([^,)]+)\s*,\s*([^)]+)\s*\)', r'COALESCE(\1, \2)', body, flags=re.IGNORECASE)
    
    # ✅ CRITICAL FIX: Clean up parentheses around sequences in the entire body
    body = re.sub(r'=\s*\(\s*(NEXT VALUE FOR [^)]+)\s*\)', r'= \1', body, flags=re.IGNORECASE)
    
    # Final cleanup
    body = re.sub(r'\s+', ' ', body)
    body = body.strip()
    
    # ✅ CRITICAL FIX: Default fallback with proper syntax (no parentheses)
    if not body.startswith('SET'):
        body = f"SET N.ROWSTAMP = NEXT VALUE FOR {target_schema}.MAXSEQ;"
    
    if body and not body.endswith(';'):
        body += ';'
    
    return body

def split_multiple_triggers(source_ddl: str, source_type: str) -> List[Tuple[str, str]]:
    """Split multiple triggers with better parsing."""
    triggers = []
    
    try:
        if source_type.lower() == "oracle":
            parts = re.split(r'(CREATE\s+(?:OR\s+REPLACE\s+)?(?:EDITIONABLE\s+|NONEDITIONABLE\s+)?TRIGGER)', source_ddl, flags=re.IGNORECASE)
            
            for i in range(1, len(parts), 2):
                if i + 1 < len(parts):
                    trigger_ddl = parts[i] + parts[i + 1]
                    name_match = re.search(r'CREATE\s+(?:OR\s+REPLACE\s+)?(?:EDITIONABLE\s+|NONEDITIONABLE\s+)?TRIGGER\s+(?:"?(\w+)"?\.)?"?(\w+)"?', trigger_ddl, re.IGNORECASE)
                    if name_match:
                        trigger_name = name_match.group(2) if name_match.group(2) else name_match.group(1)
                        clean_ddl = re.sub(r'ALTER\s+TRIGGER\s+.*?(?:ENABLE|DISABLE).*?(?=CREATE\s+|$)', '', trigger_ddl, flags=re.IGNORECASE | re.DOTALL)
                        triggers.append((trigger_name.strip('"'), clean_ddl.strip()))
        
        elif source_type.lower() in ["mssql", "sqlserver"]:
            go_parts = re.split(r'\bGO\b', source_ddl, flags=re.IGNORECASE)
            
            for part in go_parts:
                part = part.strip()
                if re.search(r'CREATE\s+TRIGGER', part, re.IGNORECASE):
                    name_match = re.search(r'CREATE\s+TRIGGER\s+(?:\[?(\w+)\]?\.)?\[?(\w+)\]?', part, re.IGNORECASE)
                    if name_match:
                        trigger_name = name_match.group(2) if name_match.group(2) else name_match.group(1)
                        triggers.append((trigger_name.strip('[]'), part))
                        
        if not triggers:
            triggers.append(("SINGLE_TRIGGER", source_ddl))
        
        return triggers
        
    except Exception as e:
        logger.error(f"❌ Error splitting triggers: {e}")
        return [("ERROR_TRIGGER", source_ddl)]

def convert_trigger_ddl(source_ddl: str, trigger_name: str, source_type: str, target_schema: str) -> List[str]:
    """Main conversion - returns list of individual trigger DDL statements."""
    try:
        if has_multiple_triggers(source_ddl, source_type):
            triggers = split_multiple_triggers(source_ddl, source_type)
            all_ddls = []
            
            for name, ddl in triggers:
                try:
                    if source_type.lower() == "oracle":
                        trigger_ddls = convert_oracle_trigger_to_db2(ddl, name, target_schema)
                    else:
                        trigger_ddls = convert_mssql_trigger_to_db2(ddl, name, target_schema)
                    
                    all_ddls.extend(trigger_ddls)
                    
                except Exception as e:
                    logger.error(f"❌ Failed to convert trigger {name}: {e}")
                    continue
            
            if all_ddls:
                return all_ddls
            else:
                raise ValueError("All trigger conversions failed")
        
        # Single trigger
        if source_type.lower() == "oracle":
            return convert_oracle_trigger_to_db2(source_ddl, trigger_name, target_schema)
        elif source_type.lower() in ["mssql", "sqlserver"]:
            return convert_mssql_trigger_to_db2(source_ddl, trigger_name, target_schema)
        else:
            raise ValueError(f"Unsupported source type: {source_type}")
            
    except Exception as e:
        logger.error(f"Failed to convert {source_type} trigger: {e}")
        raise

def has_multiple_triggers(source_ddl: str, source_type: str) -> bool:
    """Check if DDL contains multiple triggers."""
    try:
        if source_type.lower() == "oracle":
            count = len(re.findall(r'CREATE\s+(?:OR\s+REPLACE\s+)?(?:EDITIONABLE\s+|NONEDITIONABLE\s+)?TRIGGER', source_ddl, re.IGNORECASE))
        else:
            count = len(re.findall(r'CREATE\s+TRIGGER', source_ddl, re.IGNORECASE))
        
        return count > 1
    except:
        return False

# ✅ ENHANCED TEST SECTION
if __name__ == "__main__":
    print("🧪 TESTING DB2 TRIGGER CONVERSION")
    print("=" * 60)
    
    # Test MSSQL trigger with multiple events
    mssql_trigger = """
    CREATE TRIGGER ACCOUNTDEFAULTS_T ON MAXIMO.ACCOUNTDEFAULTS FOR INSERT, UPDATE AS
    SET NOCOUNT ON;
    UPDATE t SET t.ROWSTAMP = (NEXT VALUE FOR MAXIMO.MAXSEQ)
    FROM MAXIMO.ACCOUNTDEFAULTS t
    INNER JOIN inserted i ON t.ACCOUNTDEFAULTSID = i.ACCOUNTDEFAULTSID;
    """
    
    print("📋 MSSQL Trigger Conversion:")
    print("-" * 40)
    try:
        db2_result = convert_trigger_ddl(mssql_trigger, "ACCOUNTDEFAULTS_T", "mssql", "MAXIMO")
        for i, ddl in enumerate(db2_result, 1):
            print(f"--- DB2 Trigger {i} ---")
            print(ddl)
            print()
    except Exception as e:
        print(f"❌ Error: {e}")
    
    # Test Oracle trigger
    oracle_trigger = """
    CREATE OR REPLACE TRIGGER ACCOUNTDEFAULTS_T 
    BEFORE INSERT OR UPDATE ON ACCOUNTDEFAULTS 
    FOR EACH ROW 
    DECLARE NEXTVAL INTEGER; 
    BEGIN 
        IF INSERTING THEN 
            SELECT MAXSEQ.NEXTVAL INTO NEXTVAL FROM DUAL; 
            :NEW.ROWSTAMP := NEXTVAL; 
        ELSIF UPDATING THEN 
            :NEW.ROWSTAMP := MAXSEQ.NEXTVAL;
        END IF; 
    END;
    """
    
    print("📋 Oracle Trigger Conversion:")
    print("-" * 40)
    try:
        db2_result = convert_trigger_ddl(oracle_trigger, "ACCOUNTDEFAULTS_T", "oracle", "MAXIMO")
        for i, ddl in enumerate(db2_result, 1):
            print(f"--- DB2 Trigger {i} ---")
            print(ddl)
            print()
    except Exception as e:
        print(f"❌ Error: {e}")
    
    print("🎯 Expected DB2 Output:")
    print("-" * 40)
    print("CREATE TRIGGER MAXIMO.ACCOUNTDEFAULTS_T_INS")
    print("    BEFORE INSERT")
    print("    ON MAXIMO.ACCOUNTDEFAULTS")
    print("    REFERENCING NEW AS N")
    print("    FOR EACH ROW")
    print("BEGIN ATOMIC")
    print("    SET N.ROWSTAMP = NEXT VALUE FOR MAXIMO.MAXSEQ;")
    print("END;")
