"""
Maximo Migration Validation Service

Ensures 100% accuracy and safety for Maximo migrations by validating:
1. NO PRIMARY KEY constraints exist (Maximo requirement)
2. UNIQUE indexes exist on all primary key columns
3. NO FOREIGN KEY constraints exist (Maximo requirement)

Based on ray_DbConvert's proven validation approach.
"""
import logging
from typing import List, Dict, Tuple, Optional
from services.maximo_services.maxattribute_service import MaxAttributeService

logger = logging.getLogger(__name__)


class MaximoValidationService:
    """
    Validates Maximo migration correctness
    
    Ensures the migrated database matches Maximo's architecture:
    - No PRIMARY KEY constraints (Maximo uses UNIQUE indexes instead)
    - No FOREIGN KEY constraints (Maximo uses application-level integrity)
    - UNIQUE indexes exist on all primary key columns
    """
    
    def __init__(self, connection, schema: str):
        """
        Initialize validation service
        
        Args:
            connection: DB2 target database connection
            schema: Target schema name
        """
        self.connection = connection
        self.schema = schema.upper()
    
    def validate_no_pk_constraints(self) -> Tuple[bool, str]:
        """
        Verify NO PRIMARY KEY constraints exist (Maximo requirement)
        
        Maximo does not use PRIMARY KEY constraints in the database.
        This validation ensures no PK constraints were accidentally created.
        
        Returns:
            Tuple of (success: bool, message: str)
        """
        logger.info(f"🔍 Validating: No PRIMARY KEY constraints in schema {self.schema}")
        
        try:
            query = """
                SELECT TABNAME, CONSTNAME
                FROM SYSCAT.TABCONST 
                WHERE TABSCHEMA = ? AND TYPE = 'P'
            """
            
            cursor = self.connection.cursor()
            cursor.execute(query, (self.schema,))
            pk_constraints = cursor.fetchall()
            cursor.close()
            
            if pk_constraints:
                tables = [row[0] for row in pk_constraints]
                message = f"❌ VALIDATION FAILED: Found {len(pk_constraints)} PRIMARY KEY constraints on tables: {', '.join(tables)}"
                logger.error(message)
                return False, message
            
            message = f"✅ Validation passed: No PRIMARY KEY constraints found"
            logger.info(message)
            return True, message
            
        except Exception as e:
            message = f"❌ Validation error: {e}"
            logger.error(message)
            return False, message
    
    def validate_no_fk_constraints(self) -> Tuple[bool, str]:
        """
        Verify NO FOREIGN KEY constraints exist (Maximo requirement)
        
        Maximo does not use FOREIGN KEY constraints in the database.
        This validation ensures no FK constraints were accidentally created.
        
        Returns:
            Tuple of (success: bool, message: str)
        """
        logger.info(f"🔍 Validating: No FOREIGN KEY constraints in schema {self.schema}")
        
        try:
            query = """
                SELECT TABNAME, CONSTNAME
                FROM SYSCAT.TABCONST 
                WHERE TABSCHEMA = ? AND TYPE = 'F'
            """
            
            cursor = self.connection.cursor()
            cursor.execute(query, (self.schema,))
            fk_constraints = cursor.fetchall()
            cursor.close()
            
            if fk_constraints:
                tables = [row[0] for row in fk_constraints]
                message = f"❌ VALIDATION FAILED: Found {len(fk_constraints)} FOREIGN KEY constraints on tables: {', '.join(tables)}"
                logger.error(message)
                return False, message
            
            message = f"✅ Validation passed: No FOREIGN KEY constraints found"
            logger.info(message)
            return True, message
            
        except Exception as e:
            message = f"❌ Validation error: {e}"
            logger.error(message)
            return False, message
    
    def validate_unique_indexes_on_pk_columns(
        self,
        maxattribute_service: MaxAttributeService
    ) -> Tuple[bool, str]:
        """
        Verify UNIQUE indexes exist on all Maximo primary key columns
        
        For each table with primary key columns (PRIMARYKEYCOLSEQ > 0),
        verifies that a UNIQUE index exists on those columns.
        
        Args:
            maxattribute_service: Service with loaded MAXATTRIBUTE metadata
            
        Returns:
            Tuple of (success: bool, message: str)
        """
        logger.info(f"🔍 Validating: UNIQUE indexes on primary key columns")
        
        if not maxattribute_service.is_loaded():
            message = "❌ MAXATTRIBUTE metadata not loaded"
            logger.error(message)
            return False, message
        
        try:
            # Get all tables with PK columns from MAXATTRIBUTE
            tables_with_pk = maxattribute_service.get_tables_with_primary_keys()
            
            if not tables_with_pk:
                message = "⚠️ No tables with primary key columns found in MAXATTRIBUTE"
                logger.warning(message)
                return True, message
            
            missing_indexes = []
            
            for table in tables_with_pk:
                pk_columns = maxattribute_service.get_primary_key_columns(table)
                
                if not pk_columns:
                    continue
                
                # Check if UNIQUE index exists on these columns
                if not self._has_unique_index_on_columns(table, pk_columns):
                    missing_indexes.append(f"{table}({', '.join(pk_columns)})")
            
            if missing_indexes:
                message = f"❌ VALIDATION FAILED: Missing UNIQUE indexes on PK columns for {len(missing_indexes)} tables: {', '.join(missing_indexes[:5])}"
                if len(missing_indexes) > 5:
                    message += f" ... and {len(missing_indexes) - 5} more"
                logger.error(message)
                return False, message
            
            message = f"✅ Validation passed: All {len(tables_with_pk)} tables with PK columns have UNIQUE indexes"
            logger.info(message)
            return True, message
            
        except Exception as e:
            message = f"❌ Validation error: {e}"
            logger.error(message)
            return False, message
    
    def _has_unique_index_on_columns(
        self,
        table: str,
        columns: List[str]
    ) -> bool:
        """
        Check if UNIQUE index exists on specified columns in exact order
        
        Args:
            table: Table name
            columns: List of column names in order
            
        Returns:
            True if UNIQUE index exists on these columns, False otherwise
        """
        try:
            # Query to find UNIQUE indexes on this table with matching columns
            query = """
                SELECT i.INDNAME, ic.COLNAME, ic.COLSEQ
                FROM SYSCAT.INDEXES i
                JOIN SYSCAT.INDEXCOLUSE ic 
                    ON i.INDSCHEMA = ic.INDSCHEMA 
                    AND i.INDNAME = ic.INDNAME
                WHERE i.TABSCHEMA = ? 
                    AND i.TABNAME = ?
                    AND i.UNIQUERULE IN ('U', 'P')
                ORDER BY i.INDNAME, ic.COLSEQ
            """
            
            cursor = self.connection.cursor()
            cursor.execute(query, (self.schema, table.upper()))
            rows = cursor.fetchall()
            cursor.close()
            
            if not rows:
                return False
            
            # Group by index name
            indexes = {}
            for row in rows:
                index_name = row[0]
                col_name = row[1]
                col_seq = row[2]
                
                if index_name not in indexes:
                    indexes[index_name] = []
                indexes[index_name].append((col_seq, col_name))
            
            # Check if any index matches our PK columns
            columns_upper = [col.upper() for col in columns]
            
            for index_name, index_cols in indexes.items():
                # Sort by sequence and extract column names
                index_cols.sort(key=lambda x: x[0])
                index_col_names = [col[1] for col in index_cols]
                
                # Check if columns match exactly
                if index_col_names == columns_upper:
                    logger.debug(f"✅ Found UNIQUE index {index_name} on {table}({', '.join(columns)})")
                    return True
            
            return False
            
        except Exception as e:
            logger.error(f"Error checking UNIQUE index on {table}: {e}")
            return False
    
    def validate_all(
        self,
        maxattribute_service: MaxAttributeService
    ) -> Tuple[bool, Dict[str, Tuple[bool, str]]]:
        """
        Run all Maximo validations
        
        Args:
            maxattribute_service: Service with loaded MAXATTRIBUTE metadata
            
        Returns:
            Tuple of (all_passed: bool, results: Dict[validation_name: (success, message)])
        """
        logger.info("🔍 Running all Maximo migration validations")
        
        results = {}
        
        # Validation 1: No PRIMARY KEY constraints
        success1, msg1 = self.validate_no_pk_constraints()
        results["no_pk_constraints"] = (success1, msg1)
        
        # Validation 2: No FOREIGN KEY constraints
        success2, msg2 = self.validate_no_fk_constraints()
        results["no_fk_constraints"] = (success2, msg2)
        
        # Validation 3: UNIQUE indexes on PK columns
        success3, msg3 = self.validate_unique_indexes_on_pk_columns(maxattribute_service)
        results["unique_indexes_on_pk"] = (success3, msg3)
        
        all_passed = success1 and success2 and success3
        
        if all_passed:
            logger.info("✅ All Maximo validations passed")
        else:
            logger.error("❌ Some Maximo validations failed")
        
        return all_passed, results

# Made with Bob
