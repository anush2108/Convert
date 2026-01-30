# services/db2_services/maxsequence_helper.py
"""
✅ ABSOLUTE ZERO: DB2 MAXSEQUENCE Helper with Centralized Connections
All functions use get_db2_connection() context manager for automatic:
- Credential retrieval from CouchDB
- Credential decryption
- SSL certificate handling
- Connection cleanup
"""

import ibm_db
import logging
from typing import Optional, Dict, Any, List
from connections.db2_connection import get_db2_connection

logger = logging.getLogger(__name__)

def db2_maxsequence_exists(db2_creds: dict, target_schema: str) -> bool:
    """
    ✅ ABSOLUTE ZERO: Check if <TARGET_SCHEMA>.MAXSEQUENCE table exists in DB2.
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        db2_creds: DB2 credentials (not used, kept for API compatibility)
        target_schema: Target schema name
        
    Returns:
        True if MAXSEQUENCE table exists, False otherwise
    """
    try:
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            sql = """
                SELECT COUNT(*)
                FROM SYSCAT.TABLES
                WHERE TABSCHEMA = ? AND TABNAME = 'MAXSEQUENCE'
            """
            stmt = ibm_db.prepare(conn, sql)
            ibm_db.bind_param(stmt, 1, target_schema.upper())
            ibm_db.execute(stmt)
            row = ibm_db.fetch_tuple(stmt)
            exists = bool(row and row[0] > 0)
            logger.info(f"DB2.{target_schema}.MAXSEQUENCE exists: {exists}")
            return exists
    except Exception as e:
        logger.error(f"DB2 MAXSEQUENCE existence check failed for schema {target_schema}: {e}")
        return False

def db2_get_maxsequence_row(db2_creds: dict, target_schema: str, sequencename: str) -> Optional[Dict[str, Any]]:
    """
    ✅ ABSOLUTE ZERO: Fetch a single MAXSEQUENCE row (Legacy/Fallback mode).
    Uses centralized connection factory for automatic credential handling.
    
    Args:
        db2_creds: DB2 credentials (not used, kept for API compatibility)
        target_schema: Target schema name
        sequencename: Sequence name to fetch
        
    Returns:
        Dictionary with MAXSEQUENCE row data or None if not found
    """
    try:
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            # ✅ Unquoted Uppercase for DB2 compatibility
            sql = f"""
                SELECT TBNAME, NAME, MAXRESERVED, MAXVALUE, RANGE, SEQUENCENAME, MAXSEQUENCEID
                FROM {target_schema.upper()}.MAXSEQUENCE
                WHERE SEQUENCENAME = ?
            """

            stmt = ibm_db.prepare(conn, sql)
            ibm_db.bind_param(stmt, 1, sequencename)
            
            if not ibm_db.execute(stmt):
                return None

            row = ibm_db.fetch_tuple(stmt)
            if not row:
                return None
                
            return {
                "tbname": row[0],
                "name": row[1],
                "maxreserved": int(row[2]),
                "maxvalue": int(row[3]) if row[3] is not None else None,
                "range": int(row[4]) if row[4] is not None else None,
                "sequencename": row[5],
                "maxsequenceid": int(row[6]),
            }
    except Exception as e:
        logger.error(f"Failed to read MAXSEQUENCE row: {e}")
        return None

def db2_get_maxsequence_batch(db2_creds: dict, target_schema: str, sequence_names: List[str]) -> Dict[str, Dict[str, Any]]:
    """
    ✅ ABSOLUTE ZERO: Fetch metadata for MULTIPLE sequences in ONE query.
    Uses centralized connection factory for automatic credential handling.
    
    Performance: Single query for multiple sequences instead of N queries.
    
    Args:
        db2_creds: DB2 credentials (not used, kept for API compatibility)
        target_schema: Target schema name
        sequence_names: List of sequence names to fetch
        
    Returns:
        Dictionary mapping sequence names to their metadata
        Format: { 'SEQ_NAME': {metadata_dict}, ... }
    """
    if not sequence_names:
        return {}

    results = {}
    
    try:
        # ✅ CENTRALIZED: Use factory for automatic connection management
        with get_db2_connection() as conn:
            # Dynamically build placeholders: (?, ?, ?)
            placeholders = ','.join(['?'] * len(sequence_names))
            
            # ✅ Unquoted Uppercase schema
            sql = f"""
                SELECT TBNAME, NAME, MAXRESERVED, MAXVALUE, RANGE, SEQUENCENAME, MAXSEQUENCEID
                FROM {target_schema.upper()}.MAXSEQUENCE
                WHERE SEQUENCENAME IN ({placeholders})
            """

            stmt = ibm_db.prepare(conn, sql)
            
            # Bind all sequence names
            for i, name in enumerate(sequence_names):
                ibm_db.bind_param(stmt, i + 1, name)
                
            if ibm_db.execute(stmt):
                while True:
                    row = ibm_db.fetch_tuple(stmt)
                    if not row:
                        break
                    
                    # Map to dictionary
                    seq_data = {
                        "tbname": row[0],
                        "name": row[1],
                        "maxreserved": int(row[2]),
                        "maxvalue": int(row[3]) if row[3] is not None else None,
                        "range": int(row[4]) if row[4] is not None else None,
                        "sequencename": row[5],
                        "maxsequenceid": int(row[6]),
                    }
                    # Key by UPPERCASE sequence name for easy lookup
                    results[row[5].upper()] = seq_data
                    
            logger.info(f"✅ Batch fetch: Retrieved {len(results)}/{len(sequence_names)} sequences from DB2 MAXSEQUENCE")
            return results

    except Exception as e:
        logger.error(f"❌ Batch MAXSEQUENCE fetch failed: {e}")
        return {}

# Made with Bob
