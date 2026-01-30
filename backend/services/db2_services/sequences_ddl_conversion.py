import re
import logging
from typing import Optional, Dict, Any, Tuple, List
from dataclasses import dataclass
from decimal import Decimal


logger = logging.getLogger(__name__)


@dataclass
class SequenceParameters:
    """Data class to hold sequence parameters"""
    name: str
    schema: Optional[str] = None
    start_with: int = 1
    increment_by: int = 1
    minvalue: Optional[int] = None
    maxvalue: Optional[int] = None
    cache_size: int = 1000
    cycle: bool = False
    order: bool = False
    data_type: str = 'BIGINT'
    
    def to_db2_ddl(self) -> str:
        """Generate DB2 DDL from parameters"""
        # Build fully qualified name (UPPERCASE for DB2 compatibility)
        if self.schema:
            qualified_name = f"{self.schema.upper()}.{self.name.upper()}"
        else:
            qualified_name = self.name.upper()
        
        # Build DDL components
        ddl_parts = [f"CREATE SEQUENCE {qualified_name}"]
        
        # Data type (DB2 supports INTEGER, BIGINT, SMALLINT, DECIMAL)
        if self.data_type.upper() in ['INTEGER', 'INT']:
            ddl_parts.append("    AS INTEGER")
        elif self.data_type.upper() == 'SMALLINT':
            ddl_parts.append("    AS SMALLINT")
        elif self.data_type.upper().startswith('DECIMAL'):
            ddl_parts.append(f"    AS {self.data_type.upper()}")
        else:
            ddl_parts.append("    AS BIGINT")
        
        ddl_parts.append(f"    START WITH {self.start_with}")
        ddl_parts.append(f"    INCREMENT BY {self.increment_by}")
        
        # Handle MINVALUE
        if self.minvalue is not None:
            ddl_parts.append(f"    MINVALUE {self.minvalue}")
        else:
            ddl_parts.append("    NO MINVALUE")
        
        # Handle MAXVALUE
        if self.maxvalue is not None:
            ddl_parts.append(f"    MAXVALUE {self.maxvalue}")
        else:
            ddl_parts.append("    NO MAXVALUE")
        
        # Cache
        if self.cache_size > 0:
            ddl_parts.append(f"    CACHE {self.cache_size}")
        else:
            ddl_parts.append("    NO CACHE")
        
        # Cycle
        ddl_parts.append("    CYCLE" if self.cycle else "    NO CYCLE")
        
        # Order
        ddl_parts.append("    ORDER" if self.order else "    NO ORDER")
        
        return "\n".join(ddl_parts)



class SequenceDDLConverter:
    """Enhanced converter class for sequence DDL conversion"""
    
    # DB2 limits
    DB2_BIGINT_MAX = 9223372036854775807
    DB2_BIGINT_MIN = -9223372036854775808
    DB2_INTEGER_MAX = 2147483647
    DB2_INTEGER_MIN = -2147483648
    DB2_SMALLINT_MAX = 32767
    DB2_SMALLINT_MIN = -32768
    
    @staticmethod
    def extract_schema_and_name(full_name: str) -> Tuple[Optional[str], str]:
        """Extract schema and sequence name from a fully qualified name"""
        full_name = full_name.strip()
        parts = []
        current_part = ""
        in_quotes = False
        quote_char = None
        
        for char in full_name:
            if char in ['"', '`', '['] and not in_quotes:
                in_quotes = True
                quote_char = ']' if char == '[' else char
                current_part += char
            elif char == quote_char and in_quotes:
                in_quotes = False
                quote_char = None
                current_part += char
            elif char == '.' and not in_quotes:
                if current_part:
                    parts.append(current_part)
                    current_part = ""
            else:
                current_part += char
        
        if current_part:
            parts.append(current_part)
        
        if len(parts) >= 2:
            return parts[-2].strip('"').strip('`').strip('[').strip(']'), parts[-1].strip('"').strip('`').strip('[').strip(']')
        else:
            return None, parts[0].strip('"').strip('`').strip('[').strip(']')
    
    @classmethod
    def parse_oracle_sequence(cls, oracle_ddl: str, sequence_name: str, 
                            target_schema: Optional[str] = None) -> SequenceParameters:
        """Parse Oracle CREATE SEQUENCE DDL with enhanced accuracy"""
        logger.info(f"Parsing Oracle sequence: {sequence_name}")
        
        params = SequenceParameters(name=sequence_name, schema=target_schema)
        
        try:
            # Normalize the DDL
            normalized_ddl = ' '.join(oracle_ddl.split())
            
            # Extract sequence name from DDL if provided
            create_pattern = r'CREATE\s+(?:OR\s+REPLACE\s+)?SEQUENCE\s+(?:IF\s+NOT\s+EXISTS\s+)?([^\s]+)'
            create_match = re.search(create_pattern, normalized_ddl, re.IGNORECASE)
            if create_match:
                schema, name = cls.extract_schema_and_name(create_match.group(1))
                params.name = name
                if not target_schema and schema:
                    params.schema = schema
            
            # START WITH
            start_match = re.search(r'START\s+WITH\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
            if start_match:
                params.start_with = int(start_match.group(1))
            
            # INCREMENT BY
            increment_match = re.search(r'INCREMENT\s+BY\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
            if increment_match:
                params.increment_by = int(increment_match.group(1))
            
            # MINVALUE / NOMINVALUE
            if re.search(r'\bNOMINVALUE\b', normalized_ddl, re.IGNORECASE):
                params.minvalue = None
            else:
                minvalue_match = re.search(r'MINVALUE\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
                if minvalue_match:
                    params.minvalue = int(minvalue_match.group(1))
                else:
                    if params.increment_by > 0:
                        params.minvalue = 1
                    else:
                        params.minvalue = -999999999999999999999999999
            
            # MAXVALUE / NOMAXVALUE
            if re.search(r'\bNOMAXVALUE\b', normalized_ddl, re.IGNORECASE):
                params.maxvalue = None
            else:
                maxvalue_match = re.search(r'MAXVALUE\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
                if maxvalue_match:
                    params.maxvalue = int(maxvalue_match.group(1))
                else:
                    if params.increment_by > 0:
                        params.maxvalue = 999999999999999999999999999
                    else:
                        params.maxvalue = -1
            
            # CACHE / NOCACHE (will be overridden later to 1000)
            if re.search(r'\bNOCACHE\b', normalized_ddl, re.IGNORECASE):
                params.cache_size = 0
            else:
                cache_match = re.search(r'CACHE\s+(\d+)', normalized_ddl, re.IGNORECASE)
                if cache_match:
                    params.cache_size = int(cache_match.group(1))
            
            # CYCLE / NOCYCLE
            if re.search(r'(?<!NO)\bCYCLE\b', normalized_ddl, re.IGNORECASE):
                cycle_match = re.search(r'(?<!NO)\bCYCLE\b', normalized_ddl, re.IGNORECASE)
                nocycle_match = re.search(r'\bNOCYCLE\b', normalized_ddl, re.IGNORECASE)
                if cycle_match and not nocycle_match:
                    params.cycle = True
                elif nocycle_match:
                    params.cycle = False
            elif re.search(r'\bNOCYCLE\b', normalized_ddl, re.IGNORECASE):
                params.cycle = False
            
            # ORDER / NOORDER
            if re.search(r'(?<!NO)\bORDER\b', normalized_ddl, re.IGNORECASE):
                order_match = re.search(r'(?<!NO)\bORDER\b', normalized_ddl, re.IGNORECASE)
                noorder_match = re.search(r'\bNOORDER\b', normalized_ddl, re.IGNORECASE)
                if order_match and not noorder_match:
                    params.order = True
                elif noorder_match:
                    params.order = False
            elif re.search(r'\bNOORDER\b', normalized_ddl, re.IGNORECASE):
                params.order = False
            
            return params
            
        except Exception as e:
            logger.error(f"Error parsing Oracle sequence {sequence_name}: {e}")
            raise ValueError(f"Failed to parse Oracle sequence: {e}")
    
    @classmethod
    def parse_mssql_sequence(cls, mssql_ddl: str, sequence_name: str, 
                            target_schema: Optional[str] = None) -> SequenceParameters:
        """Parse MSSQL CREATE SEQUENCE DDL with enhanced accuracy"""
        logger.info(f"Parsing MSSQL sequence: {sequence_name}")
        
        params = SequenceParameters(name=sequence_name, schema=target_schema)
        
        try:
            # Normalize the DDL
            normalized_ddl = ' '.join(mssql_ddl.split())
            
            # Extract sequence name from DDL
            create_pattern = r'CREATE\s+SEQUENCE\s+(?:IF\s+NOT\s+EXISTS\s+)?([^\s]+)'
            create_match = re.search(create_pattern, normalized_ddl, re.IGNORECASE)
            if create_match:
                schema, name = cls.extract_schema_and_name(create_match.group(1))
                params.name = name
                if not target_schema and schema:
                    params.schema = schema
            
            # Data type (MSSQL specific)
            type_patterns = [
                r'AS\s+(TINYINT|SMALLINT|INT|INTEGER|BIGINT)\b',
                r'AS\s+(DECIMAL\s*\(\s*\d+\s*(?:,\s*\d+)?\s*\))',
                r'AS\s+(NUMERIC\s*\(\s*\d+\s*(?:,\s*\d+)?\s*\))'
            ]
            
            for pattern in type_patterns:
                type_match = re.search(pattern, normalized_ddl, re.IGNORECASE)
                if type_match:
                    data_type = type_match.group(1).upper()
                    if data_type == 'TINYINT':
                        params.data_type = 'SMALLINT'
                    elif data_type in ['INT', 'INTEGER']:
                        params.data_type = 'INTEGER'
                    elif data_type == 'BIGINT':
                        params.data_type = 'BIGINT'
                    elif data_type.startswith('DECIMAL') or data_type.startswith('NUMERIC'):
                        params.data_type = data_type.replace('NUMERIC', 'DECIMAL')
                    else:
                        params.data_type = data_type
                    break
            
            # START WITH
            start_match = re.search(r'START\s+WITH\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
            if start_match:
                params.start_with = int(start_match.group(1))
            
            # INCREMENT BY
            increment_match = re.search(r'INCREMENT\s+BY\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
            if increment_match:
                params.increment_by = int(increment_match.group(1))
            
            # MINVALUE / NO MINVALUE
            if re.search(r'NO\s+MINVALUE', normalized_ddl, re.IGNORECASE):
                params.minvalue = None
            else:
                minvalue_match = re.search(r'MINVALUE\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
                if minvalue_match:
                    params.minvalue = int(minvalue_match.group(1))
                else:
                    if params.data_type == 'TINYINT':
                        params.minvalue = 0
                    elif params.data_type == 'SMALLINT':
                        params.minvalue = cls.DB2_SMALLINT_MIN
                    elif params.data_type in ['INT', 'INTEGER']:
                        params.minvalue = cls.DB2_INTEGER_MIN
                    else:
                        params.minvalue = cls.DB2_BIGINT_MIN
            
            # MAXVALUE / NO MAXVALUE
            if re.search(r'NO\s+MAXVALUE', normalized_ddl, re.IGNORECASE):
                params.maxvalue = None
            else:
                maxvalue_match = re.search(r'MAXVALUE\s+(-?\d+)', normalized_ddl, re.IGNORECASE)
                if maxvalue_match:
                    params.maxvalue = int(maxvalue_match.group(1))
                else:
                    if params.data_type == 'TINYINT':
                        params.maxvalue = 255
                    elif params.data_type == 'SMALLINT':
                        params.maxvalue = cls.DB2_SMALLINT_MAX
                    elif params.data_type in ['INT', 'INTEGER']:
                        params.maxvalue = cls.DB2_INTEGER_MAX
                    else:
                        params.maxvalue = cls.DB2_BIGINT_MAX
            
            # CACHE / NO CACHE (will be overridden later to 1000)
            if re.search(r'NO\s+CACHE', normalized_ddl, re.IGNORECASE):
                params.cache_size = 0
            else:
                cache_match = re.search(r'CACHE\s+(\d+)', normalized_ddl, re.IGNORECASE)
                if cache_match:
                    params.cache_size = int(cache_match.group(1))
                elif not re.search(r'NO\s+CACHE', normalized_ddl, re.IGNORECASE):
                    params.cache_size = 50
            
            # CYCLE / NO CYCLE
            if re.search(r'(?<!NO\s)\bCYCLE\b', normalized_ddl, re.IGNORECASE):
                cycle_match = re.search(r'(?<!NO\s)\bCYCLE\b', normalized_ddl, re.IGNORECASE)
                nocycle_match = re.search(r'NO\s+CYCLE', normalized_ddl, re.IGNORECASE)
                if cycle_match and not nocycle_match:
                    params.cycle = True
                elif nocycle_match:
                    params.cycle = False
            elif re.search(r'NO\s+CYCLE', normalized_ddl, re.IGNORECASE):
                params.cycle = False
            
            return params
            
        except Exception as e:
            logger.error(f"Error parsing MSSQL sequence {sequence_name}: {e}")
            raise ValueError(f"Failed to parse MSSQL sequence: {e}")
    

    @classmethod
    def from_maxsequence_row(
        cls,
        row: Dict[str, Any],
        target_schema: str
    ) -> SequenceParameters:
        """
        Build SequenceParameters from a MAXSEQUENCE row (tbname, name, maxreserved, maxvalue, range, sequencename,...)
        using the agreed rules:
          - AS BIGINT
          - START WITH maxreserved + 1000
          - MAXVALUE <maxvalue> or NO MAXVALUE
          - INCREMENT BY 1
          - NO CYCLE
          - CACHE 1000
        """
        maxreserved = int(row["maxreserved"])
        maxvalue = row.get("maxvalue")
        sequencename = row["sequencename"]

        params = SequenceParameters(
            name=sequencename,
            schema=target_schema,
            start_with=maxreserved + 1000,
            increment_by=1,
            minvalue=None,              # NO MINVALUE
            maxvalue=int(maxvalue) if maxvalue is not None else None,
            cache_size=1000,            # already 1000 here
            cycle=False,
            order=False,
            data_type="BIGINT",
        )
        logger.debug(
            f"Built DB2 sequence params from MAXSEQUENCE for {target_schema}.{sequencename}: "
            f"start_with={params.start_with}, maxvalue={params.maxvalue}, cache={params.cache_size}"
        )
        return params


    @classmethod
    def validate_db2_limits(cls, params: SequenceParameters) -> None:
        """Validate and adjust parameters to DB2 limits"""
        # Determine limits based on data type
        if params.data_type.upper() == 'SMALLINT':
            max_limit = cls.DB2_SMALLINT_MAX
            min_limit = cls.DB2_SMALLINT_MIN
        elif params.data_type.upper() in ['INTEGER', 'INT']:
            max_limit = cls.DB2_INTEGER_MAX
            min_limit = cls.DB2_INTEGER_MIN
        else:  # BIGINT or default
            max_limit = cls.DB2_BIGINT_MAX
            min_limit = cls.DB2_BIGINT_MIN
        
        # Validate START WITH
        if params.start_with > max_limit:
            logger.warning(f"START WITH value {params.start_with} exceeds DB2 {params.data_type} maximum, adjusting to {max_limit}")
            params.start_with = max_limit
        elif params.start_with < min_limit:
            logger.warning(f"START WITH value {params.start_with} below DB2 {params.data_type} minimum, adjusting to {min_limit}")
            params.start_with = min_limit
        
        # Validate MINVALUE
        if params.minvalue is not None:
            if params.minvalue < min_limit:
                logger.warning(f"MINVALUE {params.minvalue} below DB2 {params.data_type} minimum, adjusting to {min_limit}")
                params.minvalue = min_limit
            elif params.minvalue > max_limit:
                logger.warning(f"MINVALUE {params.minvalue} above DB2 {params.data_type} maximum, adjusting to {max_limit}")
                params.minvalue = max_limit
        
        # Validate MAXVALUE
        if params.maxvalue is not None:
            if params.maxvalue > max_limit:
                logger.warning(f"MAXVALUE {params.maxvalue} exceeds DB2 {params.data_type} maximum, adjusting to {max_limit}")
                params.maxvalue = max_limit
            elif params.maxvalue < min_limit:
                logger.warning(f"MAXVALUE {params.maxvalue} below DB2 {params.data_type} minimum, adjusting to {min_limit}")
                params.maxvalue = min_limit
        
        # Validate logical constraints
        if params.minvalue is not None and params.maxvalue is not None:
            if params.minvalue > params.maxvalue:
                logger.warning(f"MINVALUE {params.minvalue} greater than MAXVALUE {params.maxvalue}, swapping values")
                params.minvalue, params.maxvalue = params.maxvalue, params.minvalue
        
        # Validate START WITH against MINVALUE/MAXVALUE
        if params.minvalue is not None and params.start_with < params.minvalue:
            logger.warning(f"START WITH {params.start_with} below MINVALUE {params.minvalue}, adjusting to MINVALUE")
            params.start_with = params.minvalue
        
        if params.maxvalue is not None and params.start_with > params.maxvalue:
            logger.warning(f"START WITH {params.start_with} above MAXVALUE {params.maxvalue}, adjusting to MAXVALUE")
            params.start_with = params.maxvalue
        
        # Validate cache size (we keep 1000 unless out of bounds)
        if params.cache_size < 0:
            params.cache_size = 0
        elif params.cache_size > 999999:
            logger.warning(f"Cache size {params.cache_size} exceeds practical DB2 limit, setting to 999999")
            params.cache_size = 999999



# Main conversion functions
def convert_oracle_sequence_to_db2(oracle_ddl: str, sequence_name: str, 
                                  target_schema: Optional[str] = None) -> str:
    """Convert Oracle CREATE SEQUENCE to DB2 format."""
    converter = SequenceDDLConverter()
    params = converter.parse_oracle_sequence(oracle_ddl, sequence_name, target_schema)
    # ✅ Force cache_size to 1000 regardless of Oracle definition
    params.cache_size = 1000
    converter.validate_db2_limits(params)
    
    db2_ddl = params.to_db2_ddl()
    logger.info(f"Successfully converted Oracle sequence {sequence_name} to DB2 with CACHE 1000")
    
    return db2_ddl


def convert_mssql_sequence_to_db2(
    mssql_ddl: Optional[str],
    sequence_name: str,
    target_schema: Optional[str],
    *,
    mssql_creds: dict,
    source_schema: str,
    db2_creds: dict,
    prefetched_metadata: Optional[Dict[str, Any]] = None  # ✅ NEW: Support Batch Optimization
) -> str:
    """
    Convert MSSQL sequence to DB2 with optimized dual path:
    1) Batch Optimization: Use prefetched metadata if available (SKIP DB CALLS).
    2) True Migration: Use sys.sequences properties if DDL exists.
    3) Fallback: Query MAXSEQUENCE (DB2 or MSSQL).
    """
    converter = SequenceDDLConverter()
    tschema = target_schema or source_schema

    # --- 1. OPTIMIZED PATH: Use Pre-fetched Metadata (Batch Mode) ---
    if prefetched_metadata:
        logger.debug(f"[MSSQL] Using PRE-FETCHED metadata for {sequence_name} (Batch Optimization)")
        params = converter.from_maxsequence_row(prefetched_metadata, tschema)
        # cache_size from MAXSEQUENCE row is already 1000 in from_maxsequence_row
        converter.validate_db2_limits(params)
        return params.to_db2_ddl()

    # --- 2. Check sys.sequences via metadata helper ---
    from services.sql_services.sql_ddl import get_mssql_sequence_metadata
    meta = get_mssql_sequence_metadata(source_schema, sequence_name)

    if meta:
        # True migration path: use MSSQL DDL + parse_mssql_sequence for DB2 DDL
        if not mssql_ddl:
            from services.sql_services.sql_ddl import fetch_mssql_sequence_ddl
            mssql_ddl = fetch_mssql_sequence_ddl(source_schema, sequence_name)
        params = converter.parse_mssql_sequence(mssql_ddl, sequence_name, target_schema)
        # ✅ Force cache_size to 1000 regardless of MSSQL definition
        params.cache_size = 1000
        converter.validate_db2_limits(params)
        db2_ddl = params.to_db2_ddl()
        logger.info(f"[MSSQL] Using sys.sequences for {sequence_name} -> DB2 with CACHE 1000")
        return db2_ddl

    # --- 3. Fallback path: sys.sequences missing, use MAXSEQUENCE metadata ---
    # logger.info(f"[MSSQL] sys.sequences missing for {source_schema}.{sequence_name}, using MAXSEQUENCE fallback")

    # 3a. Try DB2 MAXSEQUENCE first (Legacy Single Fetch)
    from services.db2_services.maxsequence_helper import (
        db2_maxsequence_exists,
        db2_get_maxsequence_row,
    )

    if db2_maxsequence_exists(db2_creds, tschema):
        row = db2_get_maxsequence_row(db2_creds, tschema, sequence_name)
        if row:
            params = converter.from_maxsequence_row(row, tschema)
            # cache_size already 1000
            converter.validate_db2_limits(params)
            db2_ddl = params.to_db2_ddl()
            logger.info(f"[MSSQL] Built DB2 sequence from DB2.{tschema}.MAXSEQUENCE for {sequence_name} with CACHE 1000")
            return db2_ddl
        else:
            logger.warning(f"[MSSQL] DB2.{tschema}.MAXSEQUENCE has no row for {sequence_name}")

    # 3b. DB2 MAXSEQUENCE missing or no row; try migrating MAXSEQUENCE table via Python helper
    if not db2_maxsequence_exists(db2_creds, tschema):
        logger.info(f"[MSSQL] DB2.{tschema}.MAXSEQUENCE not found, attempting to migrate table from MSSQL")
        try:
            from services.migration_services.table_migration_coordinator import TableMigrationCoordinator
            coord = TableMigrationCoordinator(
                source_type="mssql",
                source_creds=mssql_creds,
                target_creds=db2_creds,
                source_schema=source_schema,
                target_schema=tschema,
                max_threads=1,
                batch_size=1000,
                auto_create_schema=False,
                transaction_id=None,
                migration_path=f"MSSQL.{source_schema} → DB2.{tschema} (MAXSEQUENCE bootstrap)",
                audit_service=None,
                audit_doc_id=None,
            )
            # This will migrate only the MAXSEQUENCE table if it exists in source
            coord.start_migration(["MAXSEQUENCE"])
            try:
                coord.cleanup()
            except Exception:
                pass
        except Exception as e:
            logger.error(f"[MSSQL] Failed to migrate MAXSEQUENCE table from MSSQL to DB2.{tschema}: {e}")

    # After migration attempt, try DB2 MAXSEQUENCE again
    if db2_maxsequence_exists(db2_creds, tschema):
        row = db2_get_maxsequence_row(db2_creds, tschema, sequence_name)
        if row:
            params = converter.from_maxsequence_row(row, tschema)
            # cache_size already 1000
            converter.validate_db2_limits(params)
            db2_ddl = params.to_db2_ddl()
            logger.info(f"[MSSQL] Built DB2 sequence from DB2.{tschema}.MAXSEQUENCE for {sequence_name} (after table migration) with CACHE 1000")
            return db2_ddl

    # 3c. Last fallback: read MAXSEQUENCE row directly from MSSQL source
    logger.info(f"[MSSQL] Falling back to reading MAXSEQUENCE row from MSSQL source for {source_schema}.{sequence_name}")
    from connections.sql_connection import get_mssql_connection

    try:
        with get_mssql_connection() as conn:
            cursor = conn.cursor()
            # Use ? for pyodbc placeholder
            cursor.execute(f"""
                SELECT tbname, name, maxreserved, maxvalue, [range], sequencename, maxsequenceid
                FROM [{source_schema}].[MAXSEQUENCE]
                WHERE sequencename = ?
            """, (sequence_name,))
            row = cursor.fetchone()
            if not row:
                raise ValueError(f"No MAXSEQUENCE metadata found in MSSQL.{source_schema} for {sequence_name}")
            ms_row = {
                "tbname": row[0],
                "name": row[1],
                "maxreserved": int(row[2]),
                "maxvalue": int(row[3]) if row[3] is not None else None,
                "range": int(row[4]) if row[4] is not None else None,
                "sequencename": row[5],
                "maxsequenceid": int(row[6]),
            }
            params = converter.from_maxsequence_row(ms_row, tschema)
            # cache_size already 1000
            converter.validate_db2_limits(params)
            db2_ddl = params.to_db2_ddl()
            logger.info(f"[MSSQL] Built DB2 sequence from MSSQL MAXSEQUENCE metadata for {sequence_name} with CACHE 1000")
            return db2_ddl
    except Exception as e:
        logger.error(f"[MSSQL] Final MAXSEQUENCE metadata fallback failed for {source_schema}.{sequence_name}: {e}")
        raise


def convert_sequence_ddl(
    source_ddl: str,
    sequence_name: str,
    source_type: str,
    target_schema: Optional[str] = None,
    *,
    mssql_creds: dict = None,
    source_schema: str = None,
    db2_creds: dict = None,
    prefetched_metadata: dict = None  # ✅ NEW: Support Batch Optimization
) -> str:
    """Convert sequence DDL from Oracle/MSSQL to DB2."""
    source_type_lower = source_type.lower()

    if source_type_lower == "oracle":
        return convert_oracle_sequence_to_db2(source_ddl, sequence_name, target_schema)
    elif source_type_lower in ["mssql", "sqlserver", "sql_server"]:
        if not (mssql_creds and source_schema and db2_creds):
            raise ValueError("mssql_creds, source_schema, and db2_creds are required for MSSQL sequence conversion")
        # source_ddl is optional; may be None here, because true path can fetch internally
        return convert_mssql_sequence_to_db2(
            source_ddl,
            sequence_name,
            target_schema,
            mssql_creds=mssql_creds,
            source_schema=source_schema,
            db2_creds=db2_creds,
            prefetched_metadata=prefetched_metadata  # ✅ PASS IT DOWN
        )
    else:
        raise ValueError(f"Unsupported source type for sequences: {source_type}")


def batch_convert_sequences(sequences: Dict[str, Dict[str, Any]], 
                          source_type: str,
                          target_schema: Optional[str] = None) -> Dict[str, str]:
    """Convert multiple sequences in batch."""
    results = {}
    errors = []
    
    for seq_name, seq_info in sequences.items():
        try:
            ddl = seq_info.get('ddl', '')
            if not ddl:
                logger.warning(f"No DDL found for sequence {seq_name}")
                continue

            # Guard: MSSQL needs creds/context, so batch helper is Oracle-only for now
            if source_type.lower() in ["mssql", "sqlserver", "sql_server"]:
                logger.error("batch_convert_sequences is not fully supported for MSSQL without credentials/context; skipping")
                continue
            
            db2_ddl = convert_sequence_ddl(ddl, seq_name, source_type, target_schema)
            results[seq_name] = db2_ddl
            
        except Exception as e:
            error_msg = f"Failed to convert sequence {seq_name}: {e}"
            logger.error(error_msg)
            errors.append(error_msg)
    
    if errors:
        logger.warning(f"Conversion completed with {len(errors)} errors")
    
    return results
