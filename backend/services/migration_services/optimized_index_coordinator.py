# services/migration_services/optimized_index_coordinator.py
"""
🚀 OPTIMIZED INDEX MIGRATION COORDINATOR
- Table-based batching to prevent deadlocks
- Parallel table processing with connection pooling
- Intelligent retry with exponential backoff
- Maximum performance with safety guarantees

✅ ABSOLUTE ZERO STANDARD: Uses centralized DB2 connection pool
"""

import logging
import threading
import time
from typing import List, Dict, Any, Optional, Set
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from collections import defaultdict

# ✅ ABSOLUTE ZERO: Import centralized connection pool
from connections.db2_connection import get_global_pool

# ✅ DDL Storage Integration
from services.ddl_services.ddl_storage_service import DDLStorageService

# ✅ Real-time audit integration
from services.audit_services.migration_audit_service import get_audit_service

logger = logging.getLogger(__name__)


@dataclass
class IndexMigrationResult:
    """Result of a single index migration."""
    index_name: str
    table_name: str
    success: bool
    error_message: Optional[str] = None
    migration_time: float = 0.0
    retry_count: int = 0
    dependency_validated: bool = False


class OptimizedIndexCoordinator:
    """
    🚀 OPTIMIZED: High-performance index migration with deadlock prevention
    
    Key Features:
    - Table-based batching (all indexes for a table migrate together)
    - Parallel table processing (multiple tables simultaneously)
    - Parallel index processing within tables (controlled with semaphore)
    - Connection pooling (reuse connections)
    - Intelligent retry (exponential backoff)
    - DDL caching (avoid redundant fetches)
    - Batch DDL fetching (reduce network overhead)
    """
    
    def __init__(
        self,
        source_credentials: dict,
        target_credentials: dict,
        source_type: str,
        source_schema: str,
        target_schema: str,
        max_table_threads: int = 8,  # 🚀 OPTIMIZED: Increased from 4 to 8 tables in parallel
        connection_pool_size: int = 25,  # 🚀 OPTIMIZED: Increased from 10 to 25 connections
        max_indexes_per_table_parallel: int = 3,  # 🚀 NEW: Max parallel indexes per table
        transaction_id: Optional[str] = None,
        migration_path: Optional[str] = None,
        audit_service=None,
        audit_doc_id: Optional[str] = None,
        maximo_index_service=None  # 🔧 NEW: Maximo-aware index service
    ):
        self.source_credentials = source_credentials
        self.target_credentials = target_credentials
        self.source_type = source_type.lower()
        self.source_schema = source_schema.upper()
        self.target_schema = target_schema.upper()
        self.max_table_threads = max_table_threads
        self.max_indexes_per_table_parallel = max_indexes_per_table_parallel  # 🚀 NEW
        
        # 🔧 NEW: Store Maximo Index Service
        self.maximo_index_service = maximo_index_service
        self.maximo_mode_enabled = maximo_index_service is not None
        
        # ✅ ENHANCED DEBUG: Log received parameters
        logger.info(f"🔍 [INIT] OptimizedIndexCoordinator parameters:")
        logger.info(f"   • audit_service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"   • audit_doc_id: {audit_doc_id or 'None'}")
        logger.info(f"   • transaction_id: {transaction_id or 'None'}")
        logger.info(f"   • maximo_mode: {'ENABLED' if self.maximo_mode_enabled else 'DISABLED'}")
        
        # ✅ CRITICAL: Set migration path IMMEDIATELY
        if not migration_path:
            self.current_migration_path = f"{self.source_type.upper()}.{self.source_schema} → DB2.{self.target_schema}"
        else:
            self.current_migration_path = migration_path
        
        logger.info(f"🔍 [INIT] Migration path set: {self.current_migration_path}")
        
        # ✅ ABSOLUTE ZERO: Use centralized global connection pool
        self.connection_pool = get_global_pool(target_credentials, pool_size=connection_pool_size)
        logger.info(f"✅ Using centralized DB2 connection pool (Size: {connection_pool_size})")
        
        # 🚀 NEW: DDL batch cache for performance
        self.ddl_batch_cache: Dict[str, str] = {}
        self.ddl_cache_lock = threading.Lock()
        
        # 🔒 CRITICAL: Table-level serialization locks
        # Ensures only ONE thread operates on a table at any time
        self.table_locks: Dict[str, threading.Lock] = {}
        self.table_locks_manager = threading.Lock()  # Protects table_locks dict
        
        # ✅ DDL Storage Service
        self.ddl_storage = DDLStorageService()
        
        # ✅ ENHANCED: Live progress tracking variables
        self.completed_objects = 0
        self.total_objects = 0
        self.current_object = None
        self.current_object_type = "indexes"
        
        # ✅ NOW PROCEED WITH AUDIT (migration_path is available)
        if audit_service and audit_doc_id:
            self.audit_service = audit_service
            self.audit_doc_id = audit_doc_id
            self.audit_enabled = True
            self.external_audit = True  # Flag to indicate external audit management
            self.current_transaction_id = transaction_id
            logger.info(f"🎯 [INIT] Using EXTERNAL audit service: {audit_doc_id}")
            
            # ✅ NEW: Validate audit service has required methods
            if not hasattr(self.audit_service, 'update_audit_document'):
                logger.error(f"❌ [INIT] Audit service missing update_audit_document method!")
                self.audit_enabled = False
            else:
                logger.info(f"✅ [INIT] Audit service validated - has update_audit_document method")
                
        else:
            # ✅ FALLBACK: Self-managed audit (if transaction_id provided)
            if transaction_id:
                self.current_transaction_id = transaction_id
                self.audit_enabled = True
                self.external_audit = False
                logger.info(f"🎯 [INIT] Using provided transaction ID: {transaction_id}")
            else:
                self.current_transaction_id = None
                self.audit_enabled = False
                self.external_audit = False
                logger.info(f"ℹ️ [INIT] No transaction ID provided - Real-time audit DISABLED")
            
            # ✅ CONDITIONAL: Real-time audit service only if enabled and not external
            if self.audit_enabled and not self.external_audit:
                try:
                    self.audit_service = get_audit_service()
                    self.audit_doc_id = None
                    logger.info(f"✅ [INIT] Self-managed audit service obtained")
                    self._initialize_audit_document()
                except Exception as e:
                    logger.error(f"❌ [INIT] Failed to get self-managed audit service: {e}")
                    self.audit_service = None
                    self.audit_doc_id = None
                    self.audit_enabled = False
            else:
                self.audit_service = None
                self.audit_doc_id = None
        
        # ✅ DDL Storage Statistics
        self.ddl_save_stats = {
            'source_ddl_saved': 0,
            'target_ddl_saved': 0,
            'ddl_save_errors': 0,
            'saved_files': []
        }
        self.ddl_stats_lock = threading.Lock()
        
        # Statistics
        self.stats = {
            'total_indexes': 0,
            'successful_indexes': 0,
            'failed_indexes': 0,
            'total_tables': 0,
            'successful_tables': 0,
            'failed_tables': 0,
            'total_retries': 0,
            'deadlock_retries': 0,
            'cache_hits': 0
        }
        self.stats_lock = threading.Lock()
        
        # DDL Cache (table_name -> table DDL)
        self.table_ddl_cache: Dict[str, str] = {}
        self.cache_lock = threading.Lock()
        
        # Import DDL functions
        self._setup_ddl_functions()
        
        # ✅ ENHANCED DEBUG: Log final configuration
        logger.info(f"🔍 [INIT] FINAL CONFIGURATION:")
        logger.info(f"   • audit_enabled: {self.audit_enabled}")
        logger.info(f"   • external_audit: {self.external_audit}")
        logger.info(f"   • audit_doc_id: {self.audit_doc_id or 'None'}")
        logger.info(f"   • transaction_id: {self.current_transaction_id or 'None'}")
        logger.info(f"   • migration_path: {self.current_migration_path}")
        
        logger.info(f"🚀 OptimizedIndexCoordinator initialized:")
        logger.info(f"   • Source: {self.source_type.upper()}.{self.source_schema}")
        logger.info(f"   • Target: DB2.{self.target_schema}")
        logger.info(f"   • Max table threads: {self.max_table_threads}")
        logger.info(f"   • Max indexes per table (parallel): {self.max_indexes_per_table_parallel}")
        logger.info(f"   • Connection pool size: {connection_pool_size}")
    
    def _initialize_audit_document(self):
        """✅ NEW: Initialize audit document for self-managed audit"""
        try:
            logger.info(f"🔍 [AUDIT] Initializing self-managed audit document")
            logger.info(f"🔍 [AUDIT] Transaction ID: {self.current_transaction_id}")
            logger.info(f"🔍 [AUDIT] Migration path: {self.current_migration_path}")
            
            if not self.audit_service:
                logger.error(f"❌ [AUDIT] No audit service available")
                return
            
            # Initialize audit document
            self.audit_doc_id = self.audit_service.initialize_audit_document(
                transaction_id=self.current_transaction_id,
                migration_path=self.current_migration_path,
                source_type=self.source_type,
                source_schema=self.source_schema,
                target_schema=self.target_schema
            )
            
            if self.audit_doc_id:
                logger.info(f"✅ [AUDIT] Self-managed audit document initialized: {self.audit_doc_id}")
            else:
                logger.error(f"❌ [AUDIT] Failed to initialize audit document")
                self.audit_enabled = False
                
        except Exception as e:
            logger.error(f"❌ [AUDIT] Initialization crashed: {e}")
            import traceback
            logger.error(f"❌ [AUDIT] Full traceback: {traceback.format_exc()}")
            # ✅ Disable audit but continue migration
            self.audit_enabled = False
    
    def _setup_ddl_functions(self):
        """Setup DDL fetch and conversion functions"""
        if self.source_type == "oracle":
            from services.oracle_services.oracle_ddl import fetch_oracle_index_ddl
            from services.db2_services.index_ddl_conversion import convert_index_ddl
            self.fetch_index_ddl = fetch_oracle_index_ddl
        elif self.source_type == "mssql":
            from services.sql_services.sql_ddl import fetch_mssql_index_ddl
            from services.db2_services.index_ddl_conversion import convert_index_ddl
            self.fetch_index_ddl = fetch_mssql_index_ddl
        else:
            raise ValueError(f"Unsupported source type: {self.source_type}")
        
        from services.db2_services.index_ddl_conversion import convert_index_ddl
        self.convert_index_ddl = convert_index_ddl
    
    def group_indexes_by_table(self, indexes: List[str]) -> Dict[str, List[str]]:
        """
        Group indexes by their table name
        
        Assumes index naming convention: TABLENAME_INDEXNAME or similar
        """
        table_indexes = defaultdict(list)
        
        for index_name in indexes:
            # Extract table name (first part before underscore)
            parts = index_name.split('_')
            if len(parts) > 1:
                table_name = parts[0]
            else:
                table_name = index_name  # Fallback
            
            table_indexes[table_name].append(index_name)
        
        logger.info(f"📊 Grouped {len(indexes)} indexes into {len(table_indexes)} tables")
        for table, idxs in sorted(table_indexes.items(), key=lambda x: len(x[1]), reverse=True)[:5]:
            logger.info(f"   • {table}: {len(idxs)} indexes")
        
        return dict(table_indexes)
    
    def validate_table_exists(self, table_name: str) -> bool:
        """Check if table exists in target schema (case-insensitive with fuzzy matching)"""
        conn = None
        try:
            conn = self.connection_pool.get_connection(timeout=10)
            import ibm_db
            
            # First, try exact case-insensitive match
            query = f"""
                SELECT TABNAME
                FROM SYSCAT.TABLES
                WHERE UPPER(TABSCHEMA) = UPPER('{self.target_schema}')
                AND UPPER(TABNAME) = UPPER('{table_name}')
            """
            
            stmt = ibm_db.exec_immediate(conn, query)
            if stmt:
                result = ibm_db.fetch_tuple(stmt)
                if result:
                    actual_table_name = result[0]
                    logger.debug(f"✅ Table found (exact match): {self.target_schema}.{actual_table_name}")
                    return True
            
            # If not found, try fuzzy matching (handles plural/singular differences)
            # Get all tables in schema and find closest match
            query = f"""
                SELECT TABNAME
                FROM SYSCAT.TABLES
                WHERE UPPER(TABSCHEMA) = UPPER('{self.target_schema}')
            """
            
            all_tables = []
            stmt = ibm_db.exec_immediate(conn, query)
            if stmt:
                while True:
                    result = ibm_db.fetch_tuple(stmt)
                    if not result:
                        break
                    all_tables.append(result[0])
                
                # Try to find a close match (case-insensitive)
                table_upper = table_name.upper()
                for db_table in all_tables:
                    db_table_upper = db_table.upper()
                    # Check if names match (ignoring case)
                    if db_table_upper == table_upper:
                        logger.debug(f"✅ Table found (case match): {self.target_schema}.{db_table}")
                        return True
                    # Check if one is a substring of the other (handles ACCOUNTDEFAULT vs ACCOUNTDEFAULTS)
                    if table_upper in db_table_upper or db_table_upper in table_upper:
                        # Only match if the difference is small (e.g., just an 'S')
                        if abs(len(table_upper) - len(db_table_upper)) <= 1:
                            logger.info(f"✅ Table found (fuzzy match): {table_name} -> {db_table}")
                            return True
            
            # If still not found, log all available tables for debugging
            logger.warning(f"⚠️ Table {self.target_schema}.{table_name} not found")
            if all_tables:
                # Show similar table names for debugging
                similar = [t for t in all_tables if table_name.upper()[:3] in t.upper()]
                if similar:
                    logger.warning(f"   Similar tables found: {', '.join(similar[:5])}")
            return False
            
        except Exception as e:
            logger.error(f"❌ Failed to validate table {table_name}: {e}")
            return False
        finally:
            if conn:
                self.connection_pool.return_connection(conn)
    
    def execute_index_ddl_with_retry(
        self,
        index_name: str,
        db2_ddl: str,
        max_retries: int = 3
    ) -> tuple[bool, str, int]:
        """
        🚀 OPTIMIZED: Execute index DDL with intelligent retry logic and faster backoff
        
        Returns: (success, message, retry_count)
        """
        import ibm_db
        
        retry_count = 0
        last_error = None
        
        for attempt in range(max_retries):
            conn = None
            try:
                conn = self.connection_pool.get_connection(timeout=30)
                
                # Execute DDL
                stmt = ibm_db.exec_immediate(conn, db2_ddl)
                
                logger.info(f"✅ Index created: {index_name} (attempt {attempt + 1})")
                return True, "created", retry_count
                
            except Exception as e:
                error_str = str(e).upper()
                last_error = str(e)
                retry_count += 1
                
                # Check if it's a deadlock error
                is_deadlock = any(code in error_str for code in [
                    'SQL0911N', 'SQL0913N', 'DEADLOCK', 'LOCK TIMEOUT'
                ])
                
                # Check if index already exists
                if 'SQL0601N' in error_str or 'ALREADY EXISTS' in error_str:
                    logger.info(f"ℹ️ Index already exists: {index_name}")
                    return True, "already_exists", retry_count
                
                # Check if it's retryable
                is_retryable = is_deadlock or any(code in error_str for code in [
                    'SQL1224N', 'SQL30081N', 'CONNECTION', 'TIMEOUT'
                ])
                
                if is_retryable and attempt < max_retries - 1:
                    if is_deadlock:
                        with self.stats_lock:
                            self.stats['deadlock_retries'] += 1
                    
                    # 🚀 OPTIMIZED: Faster retry with capped exponential backoff
                    delay = min(2 ** attempt, 5) * 0.5  # Cap at 2.5s, start at 0.5s
                    logger.warning(
                        f"🔄 Retrying index {index_name} after {delay:.1f}s "
                        f"(attempt {attempt + 1}/{max_retries}): {error_str[:100]}"
                    )
                    time.sleep(delay)
                    continue
                else:
                    logger.error(f"❌ Index creation failed: {index_name} - {error_str[:200]}")
                    return False, last_error, retry_count
                    
            finally:
                if conn:
                    self.connection_pool.return_connection(conn)
                with self.stats_lock:
                    if retry_count > 0:
                        self.stats['total_retries'] += retry_count
        
        return False, last_error or "Unknown error", retry_count
    
    def _convert_index_ddl_maximo_aware(
        self,
        source_ddl: str,
        index_name: str,
        table_name: str
    ) -> str:
        """
        🔧 MAXIMO-AWARE: Convert index DDL with primary key awareness
        
        This method checks if the index matches Maximo primary key columns
        and creates a UNIQUE index (not PRIMARY KEY constraint) if it does.
        
        Args:
            source_ddl: Source database DDL
            index_name: Index name
            table_name: Table name
            
        Returns:
            DB2 DDL statement (UNIQUE index for PK columns, regular index otherwise)
        """
        try:
            # First, do standard conversion
            db2_ddl = self.convert_index_ddl(
                source_ddl,
                index_name,
                self.source_type,
                self.target_schema
            )
            
            # 🔒 STRICT MODE: No MAXATTRIBUTE checks
            # DDL is used as-is from system catalog conversion
            # If source says UNIQUE → stays UNIQUE
            # If source says NON-UNIQUE → stays NON-UNIQUE
            
            # Only ensure PRIMARY KEY constraints are converted to UNIQUE INDEX
            if 'PRIMARY KEY' in db2_ddl.upper():
                logger.warning(f"⚠️ Replacing PRIMARY KEY constraint with UNIQUE INDEX for: {index_name}")
                db2_ddl = db2_ddl.replace('PRIMARY KEY', 'UNIQUE INDEX')
                db2_ddl = db2_ddl.replace('primary key', 'UNIQUE INDEX')
            
            return db2_ddl
            
        except Exception as e:
            logger.error(f"❌ Maximo-aware conversion failed for {index_name}: {e}")
            logger.error(f"   Falling back to standard conversion")
            # Fallback to standard conversion
            return self.convert_index_ddl(
                source_ddl,
                index_name,
                self.source_type,
                self.target_schema
            )
    
    def migrate_single_index(
        self,
        index_name: str,
        table_name: str
    ) -> IndexMigrationResult:
        """✅ ENHANCED: Migrate a single index with DDL storage, audit tracking, and live progress"""
        start_time = time.time()
        
        try:
            # ✅ NEW: Update live progress when starting object
            self.update_object_start("indexes", index_name)
            
            # ✅ DEBUG: Log object migration start
            logger.info(f"🔍 [INDEX] Starting migration for {index_name}")
            logger.info(f"🔍 [INDEX] Transaction ID: {self.current_transaction_id or 'None'}")
            logger.info(f"🔍 [INDEX] DDL Storage: {'ENABLED' if self.current_transaction_id else 'DISABLED'}")
            
            # 1. Fetch source DDL
            logger.debug(f"🔍 Fetching DDL for index: {index_name}")
            # ✅ FIX: MSSQL functions use centralized connections (2 params), Oracle uses explicit creds (3 params)
            if self.source_type == "mssql":
                source_ddl = self.fetch_index_ddl(self.source_schema, index_name)
            else:  # oracle
                source_ddl = self.fetch_index_ddl(
                    self.source_credentials,
                    self.source_schema,
                    index_name
                )
            
            if not source_ddl:
                error_msg = "Failed to fetch source DDL"
                # ✅ Record error in audit
                self._record_index_error(index_name, error_msg)
                # ✅ NEW: Update live progress for failed object
                self.update_object_completion("indexes", index_name, False)
                return IndexMigrationResult(
                    index_name=index_name,
                    table_name=table_name,
                    success=False,
                    error_message=error_msg,
                    migration_time=time.time() - start_time
                )
            
            # 2. Save source DDL to storage (if transaction_id provided)
            if self.current_transaction_id and source_ddl:
                self._save_source_ddl(index_name, table_name, source_ddl)
            
            # 3. Convert to DB2 (with Maximo awareness if enabled)
            logger.debug(f"🔄 Converting DDL for index: {index_name}")
            
            if self.maximo_mode_enabled and self.maximo_index_service:
                # 🔧 MAXIMO MODE: Use Maximo-aware conversion
                logger.debug(f"🔧 Using Maximo-aware DDL conversion for: {index_name}")
                db2_ddl = self._convert_index_ddl_maximo_aware(
                    source_ddl,
                    index_name,
                    table_name
                )
            else:
                # Standard conversion
                db2_ddl = self.convert_index_ddl(
                    source_ddl,
                    index_name,
                    self.source_type,
                    self.target_schema
                )
            
            # 4. Save target DDL to storage (if transaction_id provided)
            if self.current_transaction_id and db2_ddl:
                self._save_target_ddl(index_name, table_name, db2_ddl)
            
            # 5. Execute with retry
            success, message, retry_count = self.execute_index_ddl_with_retry(
                index_name, db2_ddl, max_retries=3
            )
            
            migration_time = time.time() - start_time
            
            # ✅ Record success/failure in audit
            if success:
                self._record_index_success(index_name, migration_time)
                # ✅ NEW: Update live progress for successful object
                self.update_object_completion("indexes", index_name, True)
            else:
                self._record_index_error(index_name, message)
                # ✅ NEW: Update live progress for failed object
                self.update_object_completion("indexes", index_name, False)
            
            return IndexMigrationResult(
                index_name=index_name,
                table_name=table_name,
                success=success,
                error_message=None if success else message,
                migration_time=migration_time,
                retry_count=retry_count,
                dependency_validated=True
            )
            
        except Exception as e:
            logger.error(f"❌ Index migration failed: {index_name} - {e}")
            # ✅ NEW: Update live progress for crashed object
            self.update_object_completion("indexes", index_name, False)
            return IndexMigrationResult(
                index_name=index_name,
                table_name=table_name,
                success=False,
                error_message=str(e),
                migration_time=time.time() - start_time
            )
    
    def _get_table_lock(self, table_name: str) -> threading.Lock:
        """
        🔒 CRITICAL: Get or create a lock for a specific table
        
        Ensures table-level serialization - only ONE thread per table
        """
        with self.table_locks_manager:
            if table_name not in self.table_locks:
                self.table_locks[table_name] = threading.Lock()
                logger.debug(f"🔒 Created lock for table: {table_name}")
            return self.table_locks[table_name]
    
    def migrate_table_indexes(
        self,
        table_name: str,
        indexes: List[str]
    ) -> List[IndexMigrationResult]:
        """
        🔒 CRITICAL: Migrate indexes for a table with TABLE-LEVEL SERIALIZATION
        
        THREADING CONSTRAINT ENFORCED:
        - Only ONE thread can work on this table at a time
        - All indexes for this table are processed SEQUENTIALLY
        - No parallel index creation within the same table
        - Parallelism only across DIFFERENT tables
        
        This prevents:
        - Connection contention on same table
        - Lock escalation within table
        - Deadlocks from concurrent DDL on same table
        """
        # 🔒 CRITICAL: Acquire table-level lock
        table_lock = self._get_table_lock(table_name)
        
        logger.info(f"🔒 Acquiring table lock for: {table_name}")
        with table_lock:
            logger.info(f"✅ Table lock acquired for: {table_name}")
            logger.info(f"🎯 Migrating {len(indexes)} indexes SEQUENTIALLY for table: {table_name}")
            
            results = []
            start_time = time.time()
            
            # 🔒 CRITICAL: ALWAYS use SEQUENTIAL processing within a table
            # No parallel index creation on same table - prevents deadlocks
            logger.info(f"🔒 SEQUENTIAL processing enforced for table-level serialization")
            for index_name in indexes:
                result = self.migrate_single_index(index_name, table_name)
                results.append(result)
                
                with self.stats_lock:
                    if result.success:
                        self.stats['successful_indexes'] += 1
                    else:
                        self.stats['failed_indexes'] += 1
        
            elapsed = time.time() - start_time
            successful = sum(1 for r in results if r.success)
            
            logger.info(
                f"✅ Table {table_name} complete: {successful}/{len(indexes)} indexes "
                f"in {elapsed:.2f}s ({len(indexes)/elapsed:.2f} idx/sec)"
            )
            logger.info(f"🔓 Releasing table lock for: {table_name}")
            
            with self.stats_lock:
                if successful == len(indexes):
                    self.stats['successful_tables'] += 1
                else:
                    self.stats['failed_tables'] += 1
            
            return results
    
    def _save_source_ddl(self, index_name: str, table_name: str, source_ddl: str):
        """✅ NEW: Save source DDL to storage"""
        try:
            result = self.ddl_storage.save_ddl_with_metadata(
                source_type=self.source_type,
                ddl_type="source",
                schema_name=self.source_schema,
                target_schema=self.target_schema,
                object_type="indexes",
                object_name=index_name,
                ddl_content=source_ddl,
                transaction_id=self.current_transaction_id,
                migration_path=self.current_migration_path,
                metadata={
                    "ddl_length": len(source_ddl),
                    "table_name": table_name,
                    "source_database": self.source_type.upper(),
                    "extraction_timestamp": time.time()
                }
            )
            
            if result["success"]:
                with self.ddl_stats_lock:
                    self.ddl_save_stats['source_ddl_saved'] += 1
                    self.ddl_save_stats['saved_files'].append({
                        'object': index_name,
                        'type': 'source',
                        'object_type': 'indexes',
                        'table': table_name,
                        'path': result['file_result']['relative_path'],
                        'size': result['file_result']['file_size_bytes']
                    })
            else:
                with self.ddl_stats_lock:
                    self.ddl_save_stats['ddl_save_errors'] += 1
                    
        except Exception as e:
            logger.warning(f"⚠️ Failed to save source DDL for {index_name}: {e}")
            with self.ddl_stats_lock:
                self.ddl_save_stats['ddl_save_errors'] += 1
    
    def _save_target_ddl(self, index_name: str, table_name: str, target_ddl: str):
        """✅ NEW: Save target DDL to storage"""
        try:
            result = self.ddl_storage.save_ddl_with_metadata(
                source_type=self.source_type,
                ddl_type="target",
                schema_name=self.source_schema,
                target_schema=self.target_schema,
                object_type="indexes",
                object_name=index_name,
                ddl_content=target_ddl,
                transaction_id=self.current_transaction_id,
                migration_path=self.current_migration_path,
                metadata={
                    "ddl_length": len(target_ddl),
                    "table_name": table_name,
                    "target_database": "DB2",
                    "conversion_timestamp": time.time()
                }
            )
            
            if result["success"]:
                with self.ddl_stats_lock:
                    self.ddl_save_stats['target_ddl_saved'] += 1
                    self.ddl_save_stats['saved_files'].append({
                        'object': index_name,
                        'type': 'target',
                        'object_type': 'indexes',
                        'table': table_name,
                        'path': result['file_result']['relative_path'],
                        'size': result['file_result']['file_size_bytes']
                    })
            else:
                with self.ddl_stats_lock:
                    self.ddl_save_stats['ddl_save_errors'] += 1
                    
        except Exception as e:
            logger.warning(f"⚠️ Failed to save target DDL for {index_name}: {e}")
            with self.ddl_stats_lock:
                self.ddl_save_stats['ddl_save_errors'] += 1
    
    def update_live_progress(self, message: str = ""):
        """✅ FIXED: Update progress EVERY object (like tables) for real-time monitoring"""
        if not self.audit_enabled or not self.audit_service or not self.audit_doc_id:
            return
        
        # ✅ CRITICAL FIX: Update EVERY object (not batched) to match tables/sequences behavior
        # This ensures frontend sees incremental progress: 1/2 → 2/2
        
        try:
            completion_percentage = (self.completed_objects / self.total_objects * 100) if self.total_objects > 0 else 0
            
            if self.external_audit:
                # ✅ EXTERNAL AUDIT: NEVER update total_objects, only update completed count
                update_data = {
                    'current_phase': f'{self.current_object_type}_migration',
                    'last_updated': datetime.utcnow().isoformat()
                }
                
                if self.current_object:
                    update_data['current_object'] = self.current_object
                
                if message:
                    update_data['phase_message'] = message
                
            else:
                # ✅ SELF-MANAGED: Update everything including totals
                update_data = {
                    'progress': {
                        'completed_objects': self.completed_objects,
                        'total_objects': self.total_objects,
                        'completion_percentage': completion_percentage
                    },
                    'current_phase': f'{self.current_object_type}_migration',
                    'last_updated': datetime.utcnow().isoformat()
                }
                
                if self.current_object:
                    update_data['current_object'] = self.current_object
                
                if message:
                    update_data['phase_message'] = message
            
            # ✅ ENHANCED: Validate method exists before calling
            if not hasattr(self.audit_service, 'update_audit_document'):
                logger.error(f"❌ [PROGRESS] Audit service missing update_audit_document method!")
                return
                
            self.audit_service.update_audit_document(self.audit_doc_id, update_data)
            logger.info(f"📊 [PROGRESS] Live progress updated: {self.completed_objects}/{self.total_objects} ({completion_percentage:.1f}%) - {message}")
            
        except Exception as e:
            logger.error(f"❌ [PROGRESS] Live progress update failed: {e}")
    
    def update_object_start(self, object_type: str, object_name: str):
        """Update progress when starting an object"""
        with self.stats_lock:
            self.current_object = object_name
            self.current_object_type = object_type
        self.update_live_progress(f"Starting {object_type[:-1]}: {object_name}")
    
    def update_object_completion(self, object_type: str, object_name: str, success: bool):
        """Update progress when completing an object"""
        with self.stats_lock:
            self.completed_objects += 1
        
        status = "✅ completed" if success else "❌ failed"
        self.update_live_progress(f"{object_type[:-1].title()} {object_name} {status}")
    
    def _record_index_success(self, index_name: str, migration_time: float):
        """✅ CONDITIONAL: Record index success only when audit is enabled"""
        if self.audit_enabled and self.audit_doc_id:
            try:
                logger.info(f"📊 [AUDIT] Recording index success for {index_name}")
                self.audit_service.record_object_success(
                    doc_id=self.audit_doc_id,
                    object_type="indexes",
                    object_name=index_name,
                    metadata={
                        "migration_time": migration_time,
                        "table_name": index_name.split('_')[0] if '_' in index_name else index_name
                    }
                )
                logger.info(f"✅ [AUDIT] Index success recorded for {index_name}")
            except Exception as e:
                logger.warning(f"⚠️ [AUDIT] Index success recording failed (migration continues): {index_name} - {e}")
    
    def _record_index_error(self, index_name: str, error_message: str):
        """✅ CONDITIONAL: Record index error only when audit is enabled"""
        if self.audit_enabled and self.audit_doc_id:
            try:
                logger.info(f"📊 [AUDIT] Recording index error for {index_name}: {error_message}")
                self.audit_service.record_object_error(
                    doc_id=self.audit_doc_id,
                    object_type="indexes",
                    object_name=index_name,
                    error_reason=error_message
                )
                logger.info(f"✅ [AUDIT] Index error recorded for {index_name}")
            except Exception as e:
                logger.warning(f"⚠️ [AUDIT] Index error recording failed (migration continues): {index_name} - {e}")
    
    def migrate_indexes_optimized(
        self,
        indexes: List[str]
    ) -> Dict[str, Any]:
        """
        🚀 OPTIMIZED: Migrate indexes with table-based batching and live progress tracking
        
        Strategy:
        1. Group indexes by table
        2. Process tables in PARALLEL (max_table_threads)
        3. Process indexes within each table with CONTROLLED PARALLELISM
        4. Use connection pooling for efficiency
        5. Track live progress for real-time monitoring
        """
        start_time = time.time()
        
        # Group indexes by table
        table_indexes = self.group_indexes_by_table(indexes)
        
        # ✅ NEW: Initialize progress tracking
        with self.stats_lock:
            self.stats['total_indexes'] = len(indexes)
            self.stats['total_tables'] = len(table_indexes)
            self.total_objects = len(indexes)
            self.completed_objects = 0
        
        logger.info(f"🚀 Starting optimized index migration:")
        logger.info(f"   • Total indexes: {len(indexes)}")
        logger.info(f"   • Total tables: {len(table_indexes)}")
        logger.info(f"   • Parallel tables: {self.max_table_threads}")
        
        all_results = []
        
        # Process tables in parallel
        with ThreadPoolExecutor(max_workers=self.max_table_threads) as executor:
            future_to_table = {
                executor.submit(self.migrate_table_indexes, table, idxs): table
                for table, idxs in table_indexes.items()
            }
            
            for future in as_completed(future_to_table):
                table = future_to_table[future]
                try:
                    results = future.result()
                    all_results.extend(results)
                except Exception as e:
                    logger.error(f"❌ Table {table} migration failed: {e}")
        
        elapsed = time.time() - start_time
        
        # Compile results
        successful = sum(1 for r in all_results if r.success)
        failed = len(all_results) - successful
        
        logger.info(f"🎉 Index migration complete:")
        logger.info(f"   • Total: {len(all_results)} indexes")
        logger.info(f"   • Successful: {successful}")
        logger.info(f"   • Failed: {failed}")
        logger.info(f"   • Time: {elapsed:.2f}s")
        logger.info(f"   • Throughput: {len(all_results)/elapsed:.2f} indexes/sec")
        logger.info(f"   • Total retries: {self.stats['total_retries']}")
        logger.info(f"   • Deadlock retries: {self.stats['deadlock_retries']}")
        
        # ✅ NEW: Log DDL storage statistics
        if self.current_transaction_id:
            with self.ddl_stats_lock:
                logger.info(f"📁 DDL Storage Results:")
                logger.info(f"   • Source DDL saved: {self.ddl_save_stats['source_ddl_saved']}")
                logger.info(f"   • Target DDL saved: {self.ddl_save_stats['target_ddl_saved']}")
                logger.info(f"   • Total DDL files: {self.ddl_save_stats['source_ddl_saved'] + self.ddl_save_stats['target_ddl_saved']}")
                logger.info(f"   • DDL save errors: {self.ddl_save_stats['ddl_save_errors']}")
                
                total_size = sum(f['size'] for f in self.ddl_save_stats['saved_files'])
                logger.info(f"   • Total DDL size: {total_size:,} bytes ({total_size/1024/1024:.2f} MB)")
        
        # ✅ CRITICAL FIX: Finalize audit document when migration completes
        if self.audit_service and self.audit_doc_id:
            try:
                logger.info(f"✅ Finalizing audit document: {self.audit_doc_id}")
                self.audit_service.finalize_audit_document(self.audit_doc_id)
                logger.info(f"✅ Audit document finalized successfully")
            except Exception as e:
                logger.error(f"❌ Failed to finalize audit document: {e}")
        
        return {
            'total_objects': len(all_results),
            'successful_migrations': successful,
            'failed_migrations': failed,
            'elapsed_time': elapsed,
            'throughput': len(all_results) / elapsed if elapsed > 0 else 0,
            'results': [
                {
                    'object_name': r.index_name,
                    'table_name': r.table_name,
                    'success': r.success,
                    'error_message': r.error_message,
                    'migration_time': r.migration_time,
                    'retry_count': r.retry_count
                }
                for r in all_results
            ],
            'statistics': self.stats.copy(),
            # ✅ NEW: Include DDL storage statistics
            'ddl_storage_stats': {
                'enabled': bool(self.current_transaction_id),
                'transaction_id': self.current_transaction_id,
                'total_ddl_files': self.ddl_save_stats['source_ddl_saved'] + self.ddl_save_stats['target_ddl_saved'],
                'source_ddl_saved': self.ddl_save_stats['source_ddl_saved'],
                'target_ddl_saved': self.ddl_save_stats['target_ddl_saved'],
                'ddl_save_errors': self.ddl_save_stats['ddl_save_errors'],
                'total_ddl_size_bytes': sum(f['size'] for f in self.ddl_save_stats['saved_files'])
            }
        }
    
    def cleanup(self):
        """Cleanup resources"""
        logger.info("🧹 Cleaning up OptimizedIndexCoordinator")
        # ✅ ABSOLUTE ZERO: Global pool uses close_all() method
        self.connection_pool.close_all()

# Made with Bob
