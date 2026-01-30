"""
Maximo DDL Constraint Stripper

Removes PRIMARY KEY and FOREIGN KEY constraints from table DDL for Maximo migrations.
Maximo uses UNIQUE indexes instead of PK constraints and application-level referential integrity.

Based on ray_DbConvert's proven approach.
"""
import re
import logging
from typing import Tuple

logger = logging.getLogger(__name__)


class MaximoDDLStripper:
    """
    Service for stripping PK/FK constraints from table DDL for Maximo migrations
    
    Key behaviors:
    - Removes PRIMARY KEY constraints (inline and table-level)
    - Removes FOREIGN KEY constraints (all types)
    - Preserves column definitions, data types, NOT NULL, DEFAULT, etc.
    - Preserves CHECK constraints (Maximo uses these)
    """
    
    @staticmethod
    def strip_constraints_for_maximo(ddl: str, table_name: str) -> str:
        """
        Strip PRIMARY KEY and FOREIGN KEY constraints from table DDL
        
        This is the main entry point for Maximo DDL processing.
        
        Args:
            ddl: Original table DDL statement
            table_name: Table name (for logging)
            
        Returns:
            Modified DDL with PK/FK constraints removed
        """
        logger.info(f"🔧 MAXIMO MODE: Stripping PK/FK constraints from {table_name}")
        
        original_ddl = ddl
        
        # Step 1: Remove inline PRIMARY KEY constraints
        ddl = MaximoDDLStripper._strip_inline_primary_key(ddl)
        
        # Step 2: Remove table-level PRIMARY KEY constraints
        ddl = MaximoDDLStripper._strip_table_level_primary_key(ddl)
        
        # Step 3: Remove all FOREIGN KEY constraints
        ddl = MaximoDDLStripper._strip_foreign_key_constraints(ddl)
        
        # Step 4: Clean up any resulting syntax issues
        ddl = MaximoDDLStripper._cleanup_syntax(ddl)
        
        # Log what was removed
        if ddl != original_ddl:
            logger.info(f"✅ Successfully stripped constraints from {table_name}")
            logger.debug(f"Original length: {len(original_ddl)}, New length: {len(ddl)}")
        else:
            logger.debug(f"ℹ️ No constraints found to strip in {table_name}")
        
        return ddl
    
    @staticmethod
    def _strip_inline_primary_key(ddl: str) -> str:
        """
        Remove inline PRIMARY KEY constraints from column definitions
        
        Examples:
        - ASSETID VARCHAR(12) NOT NULL PRIMARY KEY
        - ASSETID VARCHAR(12) PRIMARY KEY NOT NULL
        - ASSETID VARCHAR(12) CONSTRAINT PK_ASSET PRIMARY KEY
        """
        # Pattern 1: Simple PRIMARY KEY
        ddl = re.sub(
            r'\s+PRIMARY\s+KEY\s*',
            ' ',
            ddl,
            flags=re.IGNORECASE
        )
        
        # Pattern 2: CONSTRAINT name PRIMARY KEY
        ddl = re.sub(
            r'\s+CONSTRAINT\s+\w+\s+PRIMARY\s+KEY\s*',
            ' ',
            ddl,
            flags=re.IGNORECASE
        )
        
        logger.debug("Stripped inline PRIMARY KEY constraints")
        return ddl
    
    @staticmethod
    def _strip_table_level_primary_key(ddl: str) -> str:
        """
        Remove table-level PRIMARY KEY constraints
        
        Examples:
        - PRIMARY KEY (ASSETID)
        - CONSTRAINT PK_ASSET PRIMARY KEY (ASSETID)
        - CONSTRAINT PK_WORKORDER PRIMARY KEY (WONUM, SITEID)
        """
        # Pattern 1: CONSTRAINT name PRIMARY KEY (columns)
        # This handles multi-line and single-line formats
        ddl = re.sub(
            r',?\s*CONSTRAINT\s+\w+\s+PRIMARY\s+KEY\s*\([^)]+\)\s*',
            '',
            ddl,
            flags=re.IGNORECASE | re.DOTALL
        )
        
        # Pattern 2: PRIMARY KEY (columns) without CONSTRAINT name
        ddl = re.sub(
            r',?\s*PRIMARY\s+KEY\s*\([^)]+\)\s*',
            '',
            ddl,
            flags=re.IGNORECASE | re.DOTALL
        )
        
        logger.debug("Stripped table-level PRIMARY KEY constraints")
        return ddl
    
    @staticmethod
    def _strip_foreign_key_constraints(ddl: str) -> str:
        """
        Remove all FOREIGN KEY constraints
        
        Maximo uses application-level referential integrity, not database FK constraints.
        
        Examples:
        - FOREIGN KEY (ASSETID) REFERENCES ASSET(ASSETID)
        - CONSTRAINT FK_WORKORDER_ASSET FOREIGN KEY (ASSETID) REFERENCES ASSET(ASSETID)
        - CONSTRAINT FK_WO_ASSET FOREIGN KEY (ASSETID) REFERENCES ASSET(ASSETID) ON DELETE CASCADE
        """
        # Pattern 1: CONSTRAINT name FOREIGN KEY ... REFERENCES ...
        # This is the most complex pattern, handles ON DELETE/UPDATE clauses
        ddl = re.sub(
            r',?\s*CONSTRAINT\s+\w+\s+FOREIGN\s+KEY\s*\([^)]+\)\s+REFERENCES\s+\w+\s*\([^)]+\)(?:\s+ON\s+(?:DELETE|UPDATE)\s+(?:CASCADE|SET\s+NULL|SET\s+DEFAULT|RESTRICT|NO\s+ACTION))*\s*',
            '',
            ddl,
            flags=re.IGNORECASE | re.DOTALL
        )
        
        # Pattern 2: FOREIGN KEY ... REFERENCES ... without CONSTRAINT name
        ddl = re.sub(
            r',?\s*FOREIGN\s+KEY\s*\([^)]+\)\s+REFERENCES\s+\w+\s*\([^)]+\)(?:\s+ON\s+(?:DELETE|UPDATE)\s+(?:CASCADE|SET\s+NULL|SET\s+DEFAULT|RESTRICT|NO\s+ACTION))*\s*',
            '',
            ddl,
            flags=re.IGNORECASE | re.DOTALL
        )
        
        # Pattern 3: REFERENCES clause in column definition (inline FK)
        ddl = re.sub(
            r'\s+REFERENCES\s+\w+\s*\([^)]+\)(?:\s+ON\s+(?:DELETE|UPDATE)\s+(?:CASCADE|SET\s+NULL|SET\s+DEFAULT|RESTRICT|NO\s+ACTION))*\s*',
            ' ',
            ddl,
            flags=re.IGNORECASE | re.DOTALL
        )
        
        logger.debug("Stripped FOREIGN KEY constraints")
        return ddl
    
    @staticmethod
    def _cleanup_syntax(ddl: str) -> str:
        """
        Clean up syntax issues after constraint removal
        
        Fixes:
        - Multiple consecutive commas: ,, -> ,
        - Comma before closing paren: , ) -> )
        - Extra whitespace
        - Trailing commas in column lists
        """
        # Remove multiple consecutive commas
        ddl = re.sub(r',\s*,+', ',', ddl)
        
        # Remove comma before closing parenthesis
        ddl = re.sub(r',\s*\)', ')', ddl)
        
        # Remove comma after opening parenthesis
        ddl = re.sub(r'\(\s*,', '(', ddl)
        
        # Clean up multiple spaces
        ddl = re.sub(r'\s+', ' ', ddl)
        
        # Clean up spaces around parentheses
        ddl = re.sub(r'\s*\(\s*', ' (', ddl)
        ddl = re.sub(r'\s*\)\s*', ') ', ddl)
        
        # Clean up spaces around commas
        ddl = re.sub(r'\s*,\s*', ', ', ddl)
        
        logger.debug("Cleaned up DDL syntax")
        return ddl.strip()
    
    @staticmethod
    def validate_no_constraints_remain(ddl: str, table_name: str) -> Tuple[bool, str]:
        """
        Validate that no PK/FK constraints remain in DDL
        
        Args:
            ddl: DDL statement to validate
            table_name: Table name (for error messages)
            
        Returns:
            Tuple of (is_valid: bool, error_message: str)
        """
        errors = []
        
        # Check for PRIMARY KEY
        if re.search(r'\bPRIMARY\s+KEY\b', ddl, re.IGNORECASE):
            errors.append("PRIMARY KEY constraint found")
        
        # Check for FOREIGN KEY
        if re.search(r'\bFOREIGN\s+KEY\b', ddl, re.IGNORECASE):
            errors.append("FOREIGN KEY constraint found")
        
        # Check for REFERENCES (inline FK)
        if re.search(r'\bREFERENCES\b', ddl, re.IGNORECASE):
            errors.append("REFERENCES clause found (inline FK)")
        
        if errors:
            error_msg = f"Validation failed for {table_name}: {', '.join(errors)}"
            logger.error(f"❌ {error_msg}")
            return False, error_msg
        
        logger.debug(f"✅ Validation passed for {table_name}: No PK/FK constraints found")
        return True, ""
    
    @staticmethod
    def get_stripped_constraint_info(original_ddl: str, stripped_ddl: str) -> dict:
        """
        Get information about what constraints were stripped
        
        Args:
            original_ddl: Original DDL before stripping
            stripped_ddl: DDL after stripping
            
        Returns:
            Dictionary with constraint removal statistics
        """
        info = {
            "had_primary_key": bool(re.search(r'\bPRIMARY\s+KEY\b', original_ddl, re.IGNORECASE)),
            "had_foreign_key": bool(re.search(r'\bFOREIGN\s+KEY\b', original_ddl, re.IGNORECASE)),
            "had_references": bool(re.search(r'\bREFERENCES\b', original_ddl, re.IGNORECASE)),
            "original_length": len(original_ddl),
            "stripped_length": len(stripped_ddl),
            "bytes_removed": len(original_ddl) - len(stripped_ddl)
        }
        
        return info


# Convenience function for direct use
def strip_maximo_constraints(ddl: str, table_name: str) -> str:
    """
    Convenience function to strip Maximo constraints from table DDL
    
    Args:
        ddl: Original table DDL
        table_name: Table name (for logging)
        
    Returns:
        DDL with PK/FK constraints removed
    """
    return MaximoDDLStripper.strip_constraints_for_maximo(ddl, table_name)

# Made with Bob
