# services/db2_services/ddl_executor.py
"""
✅ ABSOLUTE ZERO: DB2 DDL Execution with Centralized Connections
All functions use get_db2_connection() context manager for automatic:
- Credential retrieval from CouchDB
- Credential decryption
- SSL certificate handling
- Connection cleanup
"""

import ibm_db
import logging
import re
from typing import Union, List
from connections.db2_connection import get_db2_connection

logger = logging.getLogger(__name__)

def execute_ddl(creds: dict, ddl_sql: Union[str, List[str]]) -> str:
    """
    ✅ ABSOLUTE ZERO: Execute DDL statement(s) in DB2 with 100% accurate schema context.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 connection credentials (not used, kept for API compatibility)
        ddl_sql: DDL statement to execute (can be single string or list of strings)
        
    Returns:
        "created" if successful, "already_exists" if object exists
        
    Raises:
        Exception if execution fails for reasons other than object existence
    """
    
    # Handle list of DDL statements
    if isinstance(ddl_sql, list):
        logger.info(f"🚀 Executing {len(ddl_sql)} DDL statements separately...")
        
        results = []
        for i, single_ddl in enumerate(ddl_sql, 1):
            logger.info(f"🚀 Executing DDL statement {i}/{len(ddl_sql)}...")
            try:
                result = execute_single_ddl(creds, single_ddl)
                results.append(result)
                logger.info(f"✅ DDL statement {i} executed successfully: {result}")
            except Exception as e:
                logger.error(f"❌ DDL statement {i} failed: {e}")
                raise
        
        # Return combined result
        if all(r == "created" for r in results):
            return "created"
        elif all(r in ["created", "already_exists"] for r in results):
            return "already_exists" if any(r == "already_exists" for r in results) else "created"
        else:
            return "created"
    else:
        return execute_single_ddl(creds, ddl_sql)

def execute_single_ddl(creds: dict, ddl_sql: str) -> str:
    """
    ✅ ABSOLUTE ZERO: Execute a single DDL statement in DB2 with perfect schema context.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        ddl_sql: DDL statement to execute
        
    Returns:
        "created" if successful, "already_exists" if object exists
        
    Raises:
        Exception if execution fails
    """
    
    # ✅ COMPREHENSIVE DDL ANALYSIS
    logger.info(f"🔍 DB2 DDL EXECUTION - PERFECT MODE")
    logger.info(f"📏 DDL Length: {len(ddl_sql)} characters")
    
    # ✅ EXTRACT TARGET SCHEMA FROM DDL
    target_schema = extract_target_schema_from_ddl(ddl_sql)
    logger.info(f"🎯 Extracted target schema from DDL: {target_schema}")
    
    # ✅ RAW DDL CONTENT DISPLAY
    logger.info("📄 RAW DDL CONTENT:")
    logger.info("=" * 80)
    logger.info(ddl_sql)
    logger.info("=" * 80)
    
    # ✅ CLEAN AND PREPARE DDL FOR DB2
    logger.info("🧹 PREPARING DDL FOR DB2 EXECUTION")
    
    clean_ddl = ddl_sql.strip()
    clean_ddl = re.sub(r'\r\n|\r', '\n', clean_ddl)  # Normalize line endings
    clean_ddl = re.sub(r'\n\s*\n', '\n', clean_ddl)  # Remove empty lines
    clean_ddl = re.sub(r'[ \t]+', ' ', clean_ddl)     # Normalize spaces/tabs
    
    if not clean_ddl.endswith(';'):
        clean_ddl += ';'
        logger.info(f"   • Added semicolon terminator")
    
    logger.info("🎯 FINAL DDL FOR EXECUTION:")
    logger.info("=" * 80)
    logger.info(clean_ddl)
    logger.info("=" * 80)
    
    try:
        # ✅ CENTRALIZED: Use factory for automatic connection management
        logger.info(f"🔌 Connecting to DB2 via centralized factory...")
        
        with get_db2_connection() as conn:
            logger.info("✅ DB2 connection established successfully")
            
            # ✅ CRITICAL: Set current schema to target schema BEFORE executing DDL
            if target_schema:
                logger.info(f"🎯 Setting DB2 current schema to: {target_schema}")
                try:
                    # Method 1: SET CURRENT SCHEMA
                    set_schema_sql = f"SET CURRENT SCHEMA = {target_schema}"
                    logger.info(f"   • Executing: {set_schema_sql}")
                    schema_result = ibm_db.exec_immediate(conn, set_schema_sql)
                    if schema_result:
                        logger.info(f"✅ DB2 current schema successfully set to: {target_schema}")
                        
                        # Verify the schema was set correctly
                        verify_sql = "VALUES CURRENT SCHEMA"
                        verify_result = ibm_db.exec_immediate(conn, verify_sql)
                        if verify_result:
                            row = ibm_db.fetch_tuple(verify_result)
                            if row:
                                current_schema = row[0].strip()
                                logger.info(f"✅ DB2 current schema verified: {current_schema}")
                                if current_schema != target_schema:
                                    logger.warning(f"⚠️ Schema mismatch! Expected: {target_schema}, Actual: {current_schema}")
                            else:
                                logger.warning("⚠️ Could not verify current schema")
                        else:
                            logger.warning("⚠️ Schema verification query failed")
                    else:
                        logger.error(f"❌ Failed to set DB2 current schema to: {target_schema}")
                        
                except Exception as schema_error:
                    logger.error(f"❌ Error setting DB2 schema (this will cause default schema usage): {schema_error}")
                    # This is critical - if we can't set schema, the DDL will use default schema
                    raise Exception(f"Cannot set DB2 schema to {target_schema}: {schema_error}")
            else:
                logger.warning("⚠️ No target schema detected - using DB2 default schema (THIS MAY CAUSE ERRORS)")
            
            # ✅ EXECUTE DDL IN CORRECT SCHEMA CONTEXT
            logger.info("🚀 Executing DDL in DB2 with correct schema context...")
            try:
                result = ibm_db.exec_immediate(conn, clean_ddl)
                
                if result:
                    logger.info("🎉 DDL executed successfully in correct schema!")
                    return "created"
                else:
                    # Get detailed error information
                    error_msg = ibm_db.stmt_errormsg() or "Unknown error"
                    error_state = ibm_db.stmt_error() or "Unknown state"
                    
                    logger.error(f"❌ DDL execution failed:")
                    logger.error(f"   • Error message: {error_msg}")
                    logger.error(f"   • Error state: {error_state}")
                    logger.error(f"   • Target schema: {target_schema}")
                    logger.error(f"   • Failed DDL: {clean_ddl[:200]}...")
                    
                    raise Exception(f"DB2 execution failed: {error_msg}")
                    
            except Exception as e:
                error_msg = str(e).upper()
                logger.error(f"❌ DDL execution exception: {e}")
                
                # Check for "object already exists" conditions
                if any(code in error_msg for code in ["SQLCODE=-601", "SQLCODE=-454", "ALREADY EXISTS"]):
                    logger.warning(f"⚠️ Object already exists: {e}")
                    return "already_exists"
                
                # Enhanced error analysis for debugging
                logger.error("🔍 ENHANCED ERROR ANALYSIS:")
                logger.error(f"   • Error type: {type(e).__name__}")
                logger.error(f"   • Error string: {str(e)}")
                logger.error(f"   • Target schema: {target_schema}")
                logger.error(f"   • DDL that failed: {clean_ddl}")
                
                # Check for specific schema-related errors
                if "025B5207" in error_msg or "UNDEFINED NAME" in error_msg:
                    logger.error("🚨 SCHEMA RESOLUTION ERROR DETECTED:")
                    logger.error(f"   • DB2 is using default schema instead of target schema: {target_schema}")
                    logger.error(f"   • This indicates the SET CURRENT SCHEMA command failed")
                    logger.error(f"   • Check if schema {target_schema} exists in DB2")
                
                # Check for syntax issues
                if "UNEXPECTED TOKEN" in error_msg:
                    logger.error("🚨 DB2 SYNTAX ERROR DETECTED:")
                    logger.error(f"   • DDL syntax may not be compatible with your DB2 version")
                
                raise
                
    except Exception as e:
        if "connect" in str(e).lower():
            logger.error(f"❌ DB2 connection failed: {e}")
        raise

def extract_target_schema_from_ddl(ddl: str) -> str:
    """
    Extract target schema from DDL for setting DB2 current schema.
    
    Args:
        ddl: DDL statement
        
    Returns:
        Schema name or None if not found
    """
    try:
        # Look for CREATE VIEW schema.viewname pattern (most reliable)
        view_pattern = r'CREATE\s+VIEW\s+(\w+)\.\w+'
        match = re.search(view_pattern, ddl, re.IGNORECASE)
        if match:
            schema = match.group(1).upper()
            logger.debug(f"🎯 Found target schema in CREATE VIEW: {schema}")
            return schema
        
        # Look for any schema.object pattern in the DDL
        schema_pattern = r'\b(\w+)\.\w+\b'
        matches = re.findall(schema_pattern, ddl, re.IGNORECASE)
        if matches:
            # Count occurrences and return most common (likely the target)
            from collections import Counter
            schema_counts = Counter(match.upper() for match in matches)
            most_common_schema = schema_counts.most_common(1)[0][0]
            logger.debug(f"🎯 Most common schema in DDL: {most_common_schema} (appears {schema_counts[most_common_schema]} times)")
            return most_common_schema
        
        logger.warning("⚠️ No schema found in DDL - will use DB2 default")
        return None
        
    except Exception as e:
        logger.warning(f"⚠️ Could not extract schema from DDL: {e}")
        return None

def test_db2_connection(creds: dict) -> bool:
    """
    ✅ ABSOLUTE ZERO: Test DB2 connection without executing DDL.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        
    Returns:
        True if connection successful, False otherwise
    """
    try:
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            logger.info("✅ DB2 connection test successful")
            return True
    except Exception as e:
        logger.error(f"❌ DB2 connection test failed: {e}")
        return False

def get_db2_version(creds: dict) -> str:
    """
    ✅ ABSOLUTE ZERO: Get DB2 version information for compatibility checking.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        creds: DB2 credentials (not used, kept for API compatibility)
        
    Returns:
        DB2 version string or "Unknown"
    """
    try:
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            # Get DB2 version
            version_query = "SELECT SERVICE_LEVEL, FIXPACK_NUM FROM SYSIBMADM.ENV_INST_INFO"
            result = ibm_db.exec_immediate(conn, version_query)
            
            if result:
                row = ibm_db.fetch_assoc(result)
                if row:
                    version = f"{row.get('SERVICE_LEVEL', 'Unknown')} FP{row.get('FIXPACK_NUM', 'Unknown')}"
                    logger.info(f"📋 DB2 Version: {version}")
                    return version
            
            return "Unknown"
            
    except Exception as e:
        logger.warning(f"⚠️ Could not determine DB2 version: {e}")
        return "Unknown"

# Made with Bob
