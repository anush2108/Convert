"""
Maximo MAXATTRIBUTE Metadata Service

This service reads primary key information from Maximo's MAXATTRIBUTE table.
Maximo uses MAXATTRIBUTE.PRIMARYKEYCOLSEQ to identify primary key columns
instead of database-level PRIMARY KEY constraints.

Based on ray_DbConvert's proven Maximo migration logic.
"""
import logging
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class MaxAttribute:
    """
    Represents a column from MAXATTRIBUTE table
    
    Attributes:
        entity_name: Table name (ENTITYNAME in MAXATTRIBUTE)
        column_name: Column name (COLUMNNAME in MAXATTRIBUTE)
        max_type: Maximo data type (MAXTYPE in MAXATTRIBUTE)
        primarykey_colseq: Primary key sequence (PRIMARYKEYCOLSEQ)
                          0 = not a primary key column
                          1, 2, 3... = primary key column position
        length: Column length
        scale: Column scale (for numeric types)
    """
    entity_name: str
    column_name: str
    max_type: str
    primarykey_colseq: int
    length: int
    scale: int
    
    def get_key(self) -> str:
        """Returns unique key: TABLE.COLUMN"""
        return f"{self.entity_name}.{self.column_name}"


class MaxAttributeService:
    """
    Service to read and process MAXATTRIBUTE metadata
    
    This service provides Maximo-specific primary key information by reading
    the MAXATTRIBUTE table, which is Maximo's source of truth for schema metadata.
    """
    
    def __init__(self, connection):
        """
        Initialize MaxAttributeService
        
        Args:
            connection: Database connection object (Oracle, MSSQL, or DB2)
        """
        self.connection = connection
        self.maxattributes: Dict[str, MaxAttribute] = {}  # Key: "TABLE.COLUMN"
        self._loaded = False
    
    def load_maxattribute_metadata(self, schema: str) -> Dict[str, MaxAttribute]:
        """
        Load MAXATTRIBUTE table to identify primary key columns
        
        This reads Maximo's MAXATTRIBUTE table which contains:
        - ENTITYNAME: Table name
        - COLUMNNAME: Column name
        - PRIMARYKEYCOLSEQ: Primary key sequence (0 = not PK, 1+ = PK position)
        
        Args:
            schema: Source schema name containing MAXATTRIBUTE table
            
        Returns:
            Dictionary with key "TABLE.COLUMN" -> MaxAttribute object
            
        Raises:
            Exception: If MAXATTRIBUTE table doesn't exist or query fails
        """
        logger.info(f"📖 Reading MAXATTRIBUTE metadata from schema: {schema}")
        
        # Validate schema name
        if not schema or not schema.strip():
            raise ValueError("Schema name cannot be empty")
        
        schema_upper = schema.strip().upper()
        
        # Query MAXATTRIBUTE table (Maximo's metadata)
        query = f"""
            SELECT 
                UPPER(m.ENTITYNAME) as ENTITY_NAME,
                UPPER(m.COLUMNNAME) as COLUMN_NAME,
                UPPER(m.MAXTYPE) as MAX_TYPE,
                m.PRIMARYKEYCOLSEQ as PK_SEQ,
                m.LENGTH as LENGTH,
                m.SCALE as SCALE
            FROM {schema_upper}.MAXATTRIBUTE m
            ORDER BY UPPER(m.ENTITYNAME), UPPER(m.COLUMNNAME)
        """
        
        try:
            cursor = self.connection.cursor()
            cursor.execute(query)
            
            count = 0
            pk_count = 0
            
            for row in cursor.fetchall():
                ma = MaxAttribute(
                    entity_name=row[0],
                    column_name=row[1],
                    max_type=row[2],
                    primarykey_colseq=row[3] if row[3] is not None else 0,
                    length=row[4] if row[4] is not None else 0,
                    scale=row[5] if row[5] is not None else 0
                )
                
                key = ma.get_key()
                self.maxattributes[key] = ma
                count += 1
                
                if ma.primarykey_colseq > 0:
                    pk_count += 1
            
            cursor.close()
            self._loaded = True
            
            logger.info(f"✅ Loaded {count} MAXATTRIBUTE entries ({pk_count} primary key columns)")
            return self.maxattributes
            
        except Exception as e:
            logger.error(f"❌ Failed to load MAXATTRIBUTE metadata: {e}")
            raise Exception(f"Failed to read MAXATTRIBUTE table from schema {schema_upper}: {e}")
    
    def get_primary_key_columns(self, table_name: str) -> List[str]:
        """
        Get primary key columns for a table in sequence order
        
        Args:
            table_name: Table name to get PK columns for
            
        Returns:
            List of column names ordered by PRIMARYKEYCOLSEQ
            Empty list if table has no primary key columns
        """
        if not self._loaded:
            logger.warning("⚠️ MAXATTRIBUTE metadata not loaded yet")
            return []
        
        table_upper = table_name.upper()
        pk_cols = []
        
        # Find all columns with PRIMARYKEYCOLSEQ > 0
        for key, ma in self.maxattributes.items():
            if ma.entity_name == table_upper and ma.primarykey_colseq > 0:
                pk_cols.append((ma.primarykey_colseq, ma.column_name))
        
        # Sort by sequence and return column names
        pk_cols.sort(key=lambda x: x[0])
        result = [col[1] for col in pk_cols]
        
        if result:
            logger.debug(f"🔑 Primary key columns for {table_name}: {result}")
        
        return result
    
    def is_primary_key_column(self, table_name: str, column_name: str) -> bool:
        """
        Check if a column is part of primary key
        
        Args:
            table_name: Table name
            column_name: Column name
            
        Returns:
            True if column is part of primary key, False otherwise
        """
        if not self._loaded:
            return False
        
        key = f"{table_name.upper()}.{column_name.upper()}"
        ma = self.maxattributes.get(key)
        return ma is not None and ma.primarykey_colseq > 0
    
    def get_tables_with_primary_keys(self) -> List[str]:
        """
        Get list of all tables that have primary key columns
        
        Returns:
            List of table names that have PRIMARYKEYCOLSEQ > 0
        """
        if not self._loaded:
            return []
        
        tables = set()
        for key, ma in self.maxattributes.items():
            if ma.primarykey_colseq > 0:
                tables.add(ma.entity_name)
        
        return sorted(list(tables))
    
    def get_maxattribute(self, table_name: str, column_name: str) -> Optional[MaxAttribute]:
        """
        Get MaxAttribute object for a specific column
        
        Args:
            table_name: Table name
            column_name: Column name
            
        Returns:
            MaxAttribute object if found, None otherwise
        """
        if not self._loaded:
            return None
        
        key = f"{table_name.upper()}.{column_name.upper()}"
        return self.maxattributes.get(key)
    
    def is_loaded(self) -> bool:
        """Check if MAXATTRIBUTE metadata has been loaded"""
        return self._loaded
    
    def get_statistics(self) -> Dict[str, int]:
        """
        Get statistics about loaded MAXATTRIBUTE data
        
        Returns:
            Dictionary with counts of tables, columns, and PK columns
        """
        if not self._loaded:
            return {
                "total_columns": 0,
                "pk_columns": 0,
                "tables_with_pk": 0
            }
        
        pk_count = sum(1 for ma in self.maxattributes.values() if ma.primarykey_colseq > 0)
        tables_with_pk = len(self.get_tables_with_primary_keys())
        
        return {
            "total_columns": len(self.maxattributes),
            "pk_columns": pk_count,
            "tables_with_pk": tables_with_pk
        }

# Made with Bob
