# services/migration_services/table_size_analyzer.py
"""
Service for analyzing table sizes to identify candidates for DB2 LOAD extraction.
Supports Oracle and MSSQL source databases.
"""

import logging
from typing import List, Dict, Any, Optional
import oracledb
import pyodbc
import yaml
from pathlib import Path
from connections.sql_connection import build_mssql_connection_string
from connections.oracle_connection import get_oracle_connection

logger = logging.getLogger(__name__)

# Load default threshold from config at module level
def _load_default_threshold() -> int:
    """Load default WORKORDER threshold from config file"""
    try:
        config_path = Path(__file__).parent.parent.parent / "config" / "migration_config.yaml"
        if config_path.exists():
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
                return config.get("migration", {}).get("workorder_threshold", 10000000)
    except Exception as e:
        logger.warning(f"Could not load default threshold from config: {e}")
    return 10000000  # Ultimate fallback

DEFAULT_WORKORDER_THRESHOLD = _load_default_threshold()


def get_top_largest_tables_oracle(schema: str, limit: int = 10) -> List[Dict[str, Any]]:
    """
    Fetch top N largest tables from Oracle by size (GB).
    
    Args:
        schema: Schema name to analyze
        limit: Number of top tables to return (default: 10)
        
    Returns:
        List of dicts with keys: table_name, size_gb, row_count, has_lobs
    """
    try:
        with get_oracle_connection() as conn:
            cursor = conn.cursor()
        
            # Query to get top N largest tables with size in GB
            query = """
                SELECT
                    segment_name AS table_name,
                    ROUND(SUM(bytes) / 1024 / 1024 / 1024, 2) AS size_gb,
                    (SELECT COUNT(*)
                     FROM all_tab_columns
                     WHERE owner = :schema
                     AND table_name = segment_name
                     AND data_type IN ('CLOB', 'BLOB', 'NCLOB')) AS lob_column_count
                FROM dba_segments
                WHERE segment_type = 'TABLE'
                  AND owner = :schema
                GROUP BY segment_name
                ORDER BY size_gb DESC
                FETCH FIRST :limit ROWS ONLY
            """
            
            cursor.execute(query, {"schema": schema.upper(), "limit": limit})
            results = []
            
            for row in cursor.fetchall():
                table_name = row[0]
                size_gb = float(row[1]) if row[1] else 0.0
                lob_count = int(row[2]) if row[2] else 0
                
                # Get approximate row count
                try:
                    cursor.execute(
                        f'SELECT num_rows FROM all_tables WHERE owner = :schema AND table_name = :table',
                        {"schema": schema.upper(), "table": table_name}
                    )
                    row_count_result = cursor.fetchone()
                    row_count = int(row_count_result[0]) if row_count_result and row_count_result[0] else 0
                except Exception as e:
                    logger.warning(f"Could not get row count for {table_name}: {e}")
                    row_count = 0
                
                results.append({
                    "table_name": table_name,
                    "size_gb": size_gb,
                    "row_count": row_count,
                    "has_lobs": lob_count > 0,
                    "lob_column_count": lob_count
                })
            
            logger.info(f"✅ Retrieved top {len(results)} largest tables from Oracle schema {schema}")
            return results
        
    except Exception as e:
        logger.error(f"❌ Failed to fetch top largest tables from Oracle: {e}")
        raise


def get_top_largest_tables_mssql(creds: dict, schema: str, limit: int = 10) -> List[Dict[str, Any]]:
    """
    ✅ CENTRALIZED: Fetch top N largest tables from MSSQL by size (GB).
    Uses centralized connection string builder for SSL/TLS compliance.
    
    Args:
        creds: MSSQL connection credentials
        schema: Schema name to analyze
        limit: Number of top tables to return (default: 10)
        
    Returns:
        List of dicts with keys: table_name, size_gb, row_count, has_lobs
    """
    try:
        # ✅ CENTRALIZED: Use centralized connection string builder
        conn_str = build_mssql_connection_string(
            server=creds['server'],
            database=creds['database'],
            user=creds['user'],
            password=creds['password'],
            port=int(creds.get('port', 1433)),
            encrypt=creds.get('encrypt', 'no'),
            trust_server_certificate=creds.get('trust_server_certificate', 'yes'),  # Driver 18 compliance
            ssl_cert_path=creds.get('ssl_cert_path')
        )
        conn = pyodbc.connect(conn_str, timeout=60)
        conn.autocommit = True
        
        cursor = conn.cursor()
        
        # Query to get top N largest tables with size in GB
        query = f"""
            SELECT TOP {limit}
                t.name AS table_name,
                ROUND(SUM(a.total_pages) * 8.0 / 1024 / 1024, 2) AS size_gb,
                SUM(p.rows) AS row_count,
                (SELECT COUNT(*) 
                 FROM sys.columns c 
                 WHERE c.object_id = t.object_id 
                 AND c.system_type_id IN (34, 35, 99, 241)) AS lob_column_count
            FROM sys.tables t
            INNER JOIN sys.indexes i ON t.object_id = i.object_id
            INNER JOIN sys.partitions p ON i.object_id = p.object_id AND i.index_id = p.index_id
            INNER JOIN sys.allocation_units a ON p.partition_id = a.container_id
            INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
            WHERE s.name = '{schema}'
              AND t.is_ms_shipped = 0
            GROUP BY t.name, t.object_id
            ORDER BY size_gb DESC
        """
        
        cursor.execute(query)
        results = []
        
        for row in cursor.fetchall():
            table_name = row[0]
            size_gb = float(row[1]) if row[1] else 0.0
            row_count = int(row[2]) if row[2] else 0
            lob_count = int(row[3]) if row[3] else 0
            
            results.append({
                "table_name": table_name,
                "size_gb": size_gb,
                "row_count": row_count,
                "has_lobs": lob_count > 0,
                "lob_column_count": lob_count
            })
        
        cursor.close()
        conn.close()
        
        logger.info(f"✅ Retrieved top {len(results)} largest tables from MSSQL schema {schema}")
        return results
        
    except Exception as e:
        logger.error(f"❌ Failed to fetch top largest tables from MSSQL: {e}")
        raise


def get_workorder_row_count(source_type: str, creds: dict, schema: str) -> int:
    """
    Get row count for WORKORDER table to determine DB2 LOAD eligibility.
    
    Args:
        source_type: 'oracle' or 'mssql'
        creds: Database connection credentials (only used for MSSQL)
        schema: Schema name
        
    Returns:
        Row count of WORKORDER table, or 0 if table doesn't exist
    """
    try:
        if source_type.lower() == "oracle":
            with get_oracle_connection() as conn:
                cursor = conn.cursor()
                
                # Check if WORKORDER exists
                cursor.execute("""
                    SELECT COUNT(*)
                    FROM all_tables
                    WHERE owner = :schema AND table_name = 'WORKORDER'
                """, {"schema": schema.upper()})
                
                if cursor.fetchone()[0] == 0:
                    logger.info(f"WORKORDER table not found in Oracle schema {schema}")
                    return 0
                
                # Get row count
                cursor.execute(f'SELECT COUNT(*) FROM "{schema.upper()}"."WORKORDER"')
                row_count = cursor.fetchone()[0]
            
        elif source_type.lower() == "mssql":
            # ✅ CENTRALIZED: Use centralized connection string builder
            conn_str = build_mssql_connection_string(
                server=creds['server'],
                database=creds['database'],
                user=creds['user'],
                password=creds['password'],
                port=int(creds.get('port', 1433)),
                encrypt=creds.get('encrypt', 'no'),
                trust_server_certificate=creds.get('trust_server_certificate', 'yes'),  # Driver 18 compliance
                ssl_cert_path=creds.get('ssl_cert_path')
            )
            conn = pyodbc.connect(conn_str, timeout=60)
            conn.autocommit = True
            cursor = conn.cursor()
            
            # Check if WORKORDER exists
            cursor.execute(f"""
                SELECT COUNT(*) 
                FROM INFORMATION_SCHEMA.TABLES 
                WHERE TABLE_SCHEMA = '{schema}' AND TABLE_NAME = 'WORKORDER'
            """)
            
            if cursor.fetchone()[0] == 0:
                logger.info(f"WORKORDER table not found in MSSQL schema {schema}")
                cursor.close()
                conn.close()
                return 0
            
            # Get row count
            cursor.execute(f'SELECT COUNT(*) FROM [{schema}].[WORKORDER]')
            row_count = cursor.fetchone()[0]
            
            cursor.close()
            conn.close()
            
        else:
            raise ValueError(f"Unsupported source type: {source_type}")
        
        logger.info(f"✅ WORKORDER row count in {source_type}.{schema}: {row_count:,}")
        return row_count
        
    except Exception as e:
        logger.error(f"❌ Failed to get WORKORDER row count: {e}")
        return 0


def analyze_db2_load_eligibility(
    source_type: str,
    creds: dict,
    schema: str,
    workorder_threshold: Optional[int] = None
) -> Dict[str, Any]:
    """
    Analyze if DB2 LOAD is eligible and return top largest tables.
    
    Args:
        source_type: 'oracle' or 'mssql'
        creds: Database connection credentials
        schema: Schema name
        workorder_threshold: Minimum WORKORDER rows for DB2 LOAD eligibility
        
    Returns:
        Dict with keys: eligible, workorder_count, top_tables, threshold
    """
    # Use provided threshold or load from config
    if workorder_threshold is None:
        workorder_threshold = DEFAULT_WORKORDER_THRESHOLD
        logger.info(f"Using threshold from config: {workorder_threshold:,}")
    
    try:
        # Get WORKORDER row count
        workorder_count = get_workorder_row_count(source_type, creds, schema)
        
        # Check eligibility
        eligible = workorder_count > workorder_threshold
        
        # Get top 10 largest tables
        if source_type.lower() == "oracle":
            top_tables = get_top_largest_tables_oracle(schema, limit=10)
        elif source_type.lower() == "mssql":
            top_tables = get_top_largest_tables_mssql(creds, schema, limit=10)
        else:
            raise ValueError(f"Unsupported source type: {source_type}")
        
        result = {
            "eligible": eligible,
            "workorder_count": workorder_count,
            "workorder_threshold": workorder_threshold,
            "top_tables": top_tables,
            "total_size_gb": sum(t["size_gb"] for t in top_tables),
            "recommendation": (
                "DB2 LOAD recommended for selected large tables" 
                if eligible 
                else f"WORKORDER count ({workorder_count:,}) below threshold ({workorder_threshold:,}). Standard migration recommended."
            )
        }
        
        logger.info(f"✅ DB2 LOAD eligibility analysis complete: eligible={eligible}, tables={len(top_tables)}")
        return result
        
    except Exception as e:
        logger.error(f"❌ DB2 LOAD eligibility analysis failed: {e}")
        raise

# Made with Bob
