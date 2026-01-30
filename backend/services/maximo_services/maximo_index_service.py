"""
Maximo Index Service - STRICT MODE

Handles index conversion for Maximo migrations WITHOUT MAXATTRIBUTE dependencies.
Index uniqueness is driven 100% by system catalogs (MAXSYSINDEX).

CRITICAL: This service does NOT check MAXATTRIBUTE for PK columns.
All index properties (UNIQUE/NON-UNIQUE) come directly from source system catalog.
"""
import logging
from typing import List, Dict

logger = logging.getLogger(__name__)


class MaximoIndexService:
    """
    Service for converting indexes - STRICT SYSTEM CATALOG MODE
    
    Key behaviors:
    - Converts indexes based ONLY on source system catalog metadata
    - If source says UNIQUE → creates UNIQUE
    - If source says NON-UNIQUE → creates NON-UNIQUE
    - NO MAXATTRIBUTE dependencies
    - NO PK column checking
    - NO uniqueness "upgrades"
    """
    
    def __init__(self):
        """
        Initialize Maximo Index Service in STRICT mode
        
        NO maxattribute_service parameter - completely decoupled
        """
        logger.info("🔒 MaximoIndexService initialized in STRICT mode (no MAXATTRIBUTE)")
    
    def convert_indexes_to_db2_strict(
        self,
        source_indexes: List[Dict],
        target_schema: str
    ) -> List[str]:
        """
        Convert source indexes to DB2 DDL - STRICT SYSTEM CATALOG MODE
        
        For each index:
        1. Read is_unique flag from source system catalog
        2. If is_unique=True → CREATE UNIQUE INDEX
        3. If is_unique=False → CREATE INDEX (non-unique)
        
        NO MAXATTRIBUTE CHECKS - Index properties come 100% from source catalog
        
        Args:
            source_indexes: List of index dictionaries from source database
                Each dict must have: table_name, index_name, columns, is_unique
            target_schema: Target DB2 schema name
            
        Returns:
            List of CREATE INDEX DDL statements
        """
        ddl_statements = []
        unique_indexes_created = 0
        regular_indexes_created = 0
        
        logger.info(f"🔨 Converting {len(source_indexes)} indexes in STRICT mode (system catalog only)")
        
        for index in source_indexes:
            table_name = index.get('table_name', '').upper()
            index_name = index.get('index_name', '').upper()
            columns = [col.upper() for col in index.get('columns', [])]
            is_unique = index.get('is_unique', False)  # ← ONLY source from system catalog
            
            if not table_name or not index_name or not columns:
                logger.warning(f"⚠️ Skipping invalid index: {index}")
                continue
            
            # STRICT MODE: Use is_unique flag from source catalog ONLY
            if is_unique:
                # Source catalog says UNIQUE → create UNIQUE
                logger.debug(f"🔒 Creating UNIQUE index: {table_name}.{index_name}")
                ddl = self._create_unique_index_ddl(target_schema, table_name, index_name, columns)
                ddl_statements.append(ddl)
                unique_indexes_created += 1
            else:
                # Source catalog says NON-UNIQUE → create NON-UNIQUE
                logger.debug(f"📑 Creating regular index: {table_name}.{index_name}")
                ddl = self._create_regular_index_ddl(target_schema, table_name, index_name, columns)
                ddl_statements.append(ddl)
                regular_indexes_created += 1
        
        logger.info(f"✅ Generated {len(ddl_statements)} index DDL statements (STRICT mode):")
        logger.info(f"   - {unique_indexes_created} UNIQUE indexes (from source catalog)")
        logger.info(f"   - {regular_indexes_created} regular indexes (from source catalog)")
        logger.info(f"   - 0 MAXATTRIBUTE checks performed")
        
        return ddl_statements
    
    def _create_unique_index_ddl(
        self,
        schema: str,
        table: str,
        index_name: str,
        columns: List[str]
    ) -> str:
        """
        Create UNIQUE INDEX DDL statement
        
        Args:
            schema: Target schema name
            table: Table name
            index_name: Index name
            columns: List of column names
            
        Returns:
            CREATE UNIQUE INDEX DDL statement
        """
        columns_str = ', '.join(columns)
        ddl = f"CREATE UNIQUE INDEX {schema}.{index_name} ON {schema}.{table} ({columns_str})"
        return ddl
    
    def _create_regular_index_ddl(
        self,
        schema: str,
        table: str,
        index_name: str,
        columns: List[str]
    ) -> str:
        """
        Create regular (non-UNIQUE) INDEX DDL statement
        
        Args:
            schema: Target schema name
            table: Table name
            index_name: Index name
            columns: List of column names
            
        Returns:
            CREATE INDEX DDL statement
        """
        columns_str = ', '.join(columns)
        ddl = f"CREATE INDEX {schema}.{index_name} ON {schema}.{table} ({columns_str})"
        return ddl

# Made with Bob - STRICT MODE (No MAXATTRIBUTE)
