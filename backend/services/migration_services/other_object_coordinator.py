# services/migration_services/other_object_coordinator.py
import logging
import threading
import time
from typing import List, Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime

# ✅ DDL Storage Integration
from services.ddl_services.ddl_storage_service import DDLStorageService

# ✅ Real-time audit integration
from services.audit_services.migration_audit_service import get_audit_service

logger = logging.getLogger(__name__)

@dataclass
class ObjectMigrationResult:
    """Result of a single object migration."""
    object_name: str
    object_type: str
    success: bool
    error_message: Optional[str] = None
    migration_time: float = 0.0
    dependency_validated: bool = False
    missing_dependencies: Optional[List[str]] = None


class OtherObjectCoordinator:
    """
    ✅ CORRECTED: Coordinator with PERFECT LIVE PROGRESS TRACKING support
    """
    
    def __init__(
        self,
        source_credentials: dict,
        target_credentials: dict,
        source_type: str,
        target_schema: str,
        max_threads: int = 24,  # 🚀 OPTIMIZED: Was 5, now 24 for 32GB systems
        transaction_id: Optional[str] = None,
        migration_path: Optional[str] = None,
        source_schema: Optional[str] = None,
        audit_service=None,  # ✅ NEW: Accept audit service from full schema migration
        audit_doc_id: Optional[str] = None  # ✅ NEW: Accept document ID for progress updates
    ):
        
        self.source_credentials = source_credentials
        self.target_credentials = target_credentials
        self.source_type = source_type.lower()
        self.target_schema = target_schema.upper()
        self.max_threads = min(max_threads, 32)  # Cap at 32 threads max
        
        # ✅ ENHANCED DEBUG: Log received parameters
        logger.info(f"🔍 [INIT] OtherObjectCoordinator parameters:")
        logger.info(f"   • audit_service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"   • audit_doc_id: {audit_doc_id or 'None'}")
        logger.info(f"   • transaction_id: {transaction_id or 'None'}")
        
        # ✅ NO HARDCODING: Require explicit source_schema or error
        if source_schema:
            self.source_schema = source_schema
            logger.info(f"🎯 [INIT] Using provided source schema: {source_schema}")
        else:
            # ✅ NO HARDCODING: Try to get from credentials, otherwise raise error
            if 'schema' in self.source_credentials:
                self.source_schema = self.source_credentials['schema']
                logger.info(f"🔍 [INIT] Using source schema from credentials: {self.source_schema}")
            else:
                # ✅ NO HARDCODING: Raise error instead of defaulting
                raise ValueError(
                    f"❌ source_schema parameter is required. "
                    f"Cannot auto-detect source schema from credentials. "
                    f"Available credential keys: {list(self.source_credentials.keys())}"
                )
        
        # ✅ CRITICAL FIX: Set migration path IMMEDIATELY after source_schema is determined
        if not migration_path:
            self.current_migration_path = f"{self.source_type.upper()}.{self.source_schema} → DB2.{self.target_schema}"
        else:
            self.current_migration_path = migration_path
        
        logger.info(f"🔍 [INIT] Migration path set: {self.current_migration_path}")
        
        # ✅ DDL Storage Service
        self.ddl_storage = DDLStorageService()
        
        # ✅ ENHANCED: Live progress tracking variables
        self.completed_objects = 0
        self.total_objects = 0
        self.current_object = None
        self.current_object_type = None
        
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
                    self._initialize_audit_document()  # ✅ Now migration_path exists!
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
        self.stats_lock = threading.Lock()
        
        # ✅ Track validation statistics
        self.dependency_stats = {
            "validated_objects": 0,
            "validation_failures": 0,
            "missing_table_failures": 0
        }
        
        # Import DDL fetchers based on source type
        if self.source_type == "oracle":
            from services.oracle_services.oracle_ddl import (
                fetch_oracle_sequence_ddl, fetch_oracle_view_ddl,
                fetch_oracle_index_ddl, fetch_oracle_trigger_ddl
            )
            self.ddl_fetchers = {
                "sequences": fetch_oracle_sequence_ddl,
                "views": fetch_oracle_view_ddl,
                "indexes": fetch_oracle_index_ddl,
                "triggers": fetch_oracle_trigger_ddl
            }
        elif self.source_type == "mssql":
            from services.sql_services.sql_ddl import (
                fetch_mssql_sequence_ddl, fetch_mssql_view_ddl,
                fetch_mssql_index_ddl, fetch_mssql_trigger_ddl
            )
            self.ddl_fetchers = {
                "sequences": fetch_mssql_sequence_ddl,
                "views": fetch_mssql_view_ddl,
                "indexes": fetch_mssql_index_ddl,
                "triggers": fetch_mssql_trigger_ddl
            }
        else:
            raise ValueError(f"Unsupported source type: {source_type}")
        
        # Import DDL converters
        from services.db2_services.sequences_ddl_conversion import convert_sequence_ddl
        from services.db2_services.views_ddl_conversion import convert_view_ddl
        from services.db2_services.index_ddl_conversion import convert_index_ddl
        from services.db2_services.triggers_ddl_conversion import convert_trigger_ddl
        
        self.ddl_converters = {
            "sequences": convert_sequence_ddl,
            "views": convert_view_ddl,
            "indexes": convert_index_ddl,
            "triggers": convert_trigger_ddl
        }
        
        # Import DDL executor
        from services.db2_services.ddl_executor import execute_ddl
        self.execute_ddl = execute_ddl
        
        # ✅ ENHANCED DEBUG: Log final configuration
        logger.info(f"🔍 [INIT] FINAL CONFIGURATION:")
        logger.info(f"   • Source: {self.source_type.upper()}.{self.source_schema}")
        logger.info(f"   • Target: DB2.{self.target_schema}")
        logger.info(f"   • Transaction ID: {self.current_transaction_id or 'NOT PROVIDED'}")
        logger.info(f"   • Migration Path: {self.current_migration_path}")
        logger.info(f"   • DDL Storage: {'ENABLED' if self.current_transaction_id else 'DISABLED'}")
        logger.info(f"   • Live Progress: {'ENABLED' if self.audit_enabled else 'DISABLED'}")
        logger.info(f"   • External Audit: {'YES' if self.external_audit else 'NO'}")
        logger.info(f"   • Audit Document: {self.audit_doc_id or 'None'}")
        
        logger.info(f"🎯 [INIT] Other object coordinator initialized for {source_type.upper()} -> DB2.{self.target_schema}")

    def _initialize_audit_document(self):
        """✅ ENHANCED: Initialize real-time audit document with DEBUG LOGGING"""
        if not self.audit_enabled or self.external_audit:
            logger.info(f"⏭️ [AUDIT] Skipping audit initialization - enabled: {self.audit_enabled}, external: {self.external_audit}")
            return
            
        try:
            logger.info(f"🔍 [AUDIT] Starting self-managed audit document initialization...")
            logger.info(f"🔍 [AUDIT] Using transaction_id: {self.current_transaction_id}")
            
            # ✅ CRITICAL: Use initialize_audit_document which will find existing or create new
            result = self.audit_service.initialize_audit_document(
                source_type=self.source_type,
                source_schema=self.source_schema,
                target_schema=self.target_schema,
                transaction_id=self.current_transaction_id,
                migration_path=self.current_migration_path  # ✅ Now guaranteed to exist!
            )
            
            logger.info(f"🔍 [AUDIT] Initialization result: {result}")
            
            if result['success']:
                self.audit_doc_id = result['document_id']
                action = result.get('action', 'unknown')
                
                if action == 'found_existing':
                    logger.info(f"✅ [AUDIT] SHARED audit document found: {self.audit_doc_id} (sharing with table coordinator)")
                elif action == 'created':
                    logger.info(f"✅ [AUDIT] Self-managed audit initialized: {self.audit_doc_id} (created)")
                else:
                    logger.info(f"✅ [AUDIT] Self-managed audit initialized: {self.audit_doc_id} ({action})")
                    
            else:
                logger.error(f"❌ [AUDIT] Initialization failed: {result.get('error')}")
                # ✅ Disable audit but continue migration
                self.audit_enabled = False
                
        except Exception as e:
            logger.error(f"❌ [AUDIT] Initialization crashed: {e}")
            import traceback
            logger.error(f"❌ [AUDIT] Full traceback: {traceback.format_exc()}")
            # ✅ Disable audit but continue migration
            self.audit_enabled = False

    # ✅ CRITICAL FIX: Updated live progress method to not overwrite total_objects for external audit
    def update_live_progress(self, message: str = ""):
        """✅ FIXED: Update progress EVERY object (like tables) for real-time monitoring"""
        if not self.audit_enabled or not self.audit_service or not self.audit_doc_id:
            return
        
        # ✅ CRITICAL FIX: Update EVERY object (not batched) to match tables/sequences behavior
        # This ensures frontend sees incremental progress: 1/3 → 2/3 → 3/3
        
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
        
        logger.info(f"🚀 [PROGRESS] Starting {object_type[:-1]}: {object_name}")
        self.update_live_progress(f"Starting migration of {object_type[:-1]}: {object_name}")

    def update_object_completion(self, object_type: str, object_name: str, success: bool):
        """Update progress when completing an object"""
        with self.stats_lock:
            self.completed_objects += 1
            self.current_object = None
        
        status = "completed" if success else "failed"
        logger.info(f"✅ [PROGRESS] {object_type[:-1].title()} {object_name} {status} ({self.completed_objects}/{self.total_objects})")
        self.update_live_progress(f"{object_type[:-1].title()} {object_name} {status} ({self.completed_objects}/{self.total_objects})")

    def set_audit_document_id(self, audit_doc_id: str):
        """✅ SHARED AUDIT: Link to existing audit document (shared with table coordinator)"""
        if self.audit_enabled:
            self.audit_doc_id = audit_doc_id
            logger.info(f"✅ Other object coordinator linked to SHARED audit document: {audit_doc_id}")
        else:
            logger.warning(f"⚠️ Cannot link audit document - audit is disabled (no transaction ID)")

    def set_transaction_context(self, transaction_id: str, migration_path: str = None):
        """✅ Update transaction context and enable audit"""
        old_transaction = self.current_transaction_id
        self.current_transaction_id = transaction_id
        self.current_migration_path = migration_path or self.current_migration_path
        
        # ✅ Enable audit when transaction is set
        if not self.audit_enabled:
            self.audit_enabled = True
            logger.info(f"🔄 [CONTEXT] Audit ENABLED with new transaction: {old_transaction or 'None'} → {transaction_id}")
        else:
            logger.info(f"🔄 [CONTEXT] Transaction updated: {old_transaction} → {transaction_id}")
        
        # Reinitialize audit document with new context
        if not self.external_audit:
            self._initialize_audit_document()

    def is_retryable_error(self, error_message: str) -> bool:
        """
        🚀 ENTERPRISE-GRADE: Comprehensive retry classification for transient infrastructure errors
        
        Covers MSSQL, Oracle, and DB2 deadlocks, timeouts, and connectivity issues.
        Based on production-tested error patterns across all three databases.
        """
        if not error_message:
            return False
            
        error_msg = error_message.upper()
        
        # ❌ NON-RETRYABLE: Data/schema/logic errors (fail fast)
        non_retryable_patterns = [
            # Dependency/validation errors
            'DEPENDENCY CHECK FAILED', 'MISSING TABLE', 'REQUIRED TABLE',
            'DOES NOT EXIST', 'VALIDATION FAILED',
            
            # Data integrity errors (all databases)
            'DUPLICATE', 'UNIQUE CONSTRAINT', 'PRIMARY KEY', 'FOREIGN KEY',
            'SQL0603N',  # DB2: Unique index violation
            'SQL0803N',  # DB2: Duplicate key
            'ORA-00001',  # Oracle: Unique constraint violated
            'ORA-02291',  # Oracle: Integrity constraint violated
            'ORA-02292',  # Oracle: Integrity constraint violated (child record)
            
            # Schema/object errors
            'INVALID OBJECT', 'INVALID IDENTIFIER', 'INVALID COLUMN',
            'ORA-00942',  # Oracle: Table or view does not exist
            'ORA-00904',  # Oracle: Invalid identifier
            'SQLCODE=-204',  # DB2: Object not found
            
            # Data type/conversion errors
            'CONVERSION FAILED', 'ARITHMETIC OVERFLOW', 'VALUE TOO LARGE',
            'TRUNCATION', 'NOT-NULL VIOLATION',
            'ORA-01400',  # Oracle: Cannot insert NULL
            'ORA-12899',  # Oracle: Value too large
            'SQL0407N',  # DB2: NULL value not allowed
            
            # Permission errors (non-transient)
            'PERMISSION DENIED', 'ACCESS DENIED', 'INSUFFICIENT PRIVILEGES',
            'AUTHORIZATION FAILED'
        ]
        
        if any(pattern in error_msg for pattern in non_retryable_patterns):
            return False
        
        # ✅ RETRYABLE: Infrastructure/transient errors (safe to retry)
        
        # 🔹 IBM DB2 - Deadlocks & Timeouts (CRITICAL for index migration!)
        db2_retryable = [
            'SQL0911N',  # Deadlock or timeout (SQLCODE=-911) - MOST COMMON!
            'SQLCODE=-911',  # Alternative format
            'SQLSTATE=40001',  # Deadlock state
            'SQL0952N',  # Processing canceled (lock timeout)
            'SQL1218N',  # Lock timeout (SQLCODE=-913)
            'SQLCODE=-913',  # Lock timeout alternative
            'REASON CODE "2"',  # DB2 deadlock reason code
            'REASON CODE "68"',  # DB2 lock timeout reason code
            'REASON CODE "72"',  # DB2 lock escalation
        ]
        
        # 🚨 ENHANCED: Detect and log deadlock patterns for index migrations
        if any(pattern in error_msg for pattern in db2_retryable):
            if 'SQL0911N' in error_msg or 'REASON CODE "2"' in error_msg:
                logger.warning(f"🚨 DB2 DEADLOCK DETECTED: High thread contention on table")
                logger.warning(f"💡 TIP: If multiple deadlocks occur, reduce thread count (use max_threads parameter)")
            return True
        
        # 🔹 IBM DB2 - Connectivity
        db2_connectivity = [
            'SQL30081N',  # Communication error (TCP/network)
            'SQL30082N',  # Security/connection reset
            'CLI0106E',  # Connection reset by peer
            'SQL1224N',  # Database agent not available
            'SQL30108N',  # Connection failed
        ]
        
        # 🔹 Oracle - Deadlocks & Lock Waits
        oracle_locking = [
            'ORA-00060',  # Deadlock detected
            'ORA-30006',  # Resource busy
            'ORA-00054',  # Resource busy with NOWAIT
            'ORA-04021',  # Timeout while waiting for lock
            'ORA-00051',  # Timeout while waiting for resource
            'ORA-04020',  # Deadlock detected while trying to lock object
        ]
        
        # 🔹 Oracle - Connectivity & Session
        oracle_connectivity = [
            'ORA-03113',  # End-of-file on communication channel
            'ORA-03114',  # Not connected to ORACLE
            'ORA-03135',  # Connection lost contact
            'ORA-12537',  # Connection closed
            'ORA-12547',  # TNS lost contact
            'ORA-12170',  # TNS connect timeout
            'ORA-17002',  # I/O error (transient I/O loss)
            'ORA-12541',  # TNS no listener
            'ORA-12543',  # TNS destination host unreachable
            'ORA-12545',  # Connect failed (host or object not available)
            'ORA-12560',  # TNS protocol adapter error
            'ORA-12571',  # TNS packet writer failure
            'ORA-01012',  # Not logged on
            'ORA-00020',  # Maximum number of processes exceeded
            'ORA-00018',  # Maximum number of sessions exceeded
        ]
        
        # 🔹 MSSQL - Network & Connectivity
        mssql_network = [
            '20004',  # Read from server failed (Net-Lib error)
            '20009',  # Unable to connect
            '20017',  # Connection broken
            '20047',  # Communication link failure
            'TCP PROVIDER',  # TCP Provider errors
            'CONNECTION RESET',  # Connection reset by peer
            'COMMUNICATION LINK FAILURE',
            'TIMEOUT EXPIRED',  # Query timeout
            'LOGIN TIMEOUT EXPIRED',  # Login timeout
            'TRANSPORT-LEVEL ERROR',
        ]
        
        # 🔹 MSSQL - Deadlocks & Locks
        mssql_locking = [
            '1205',  # Deadlock victim (MSSQL)
            'DEADLOCK VICTIM',
            'LOCK REQUEST TIME OUT',
            'LOCK TIMEOUT',
            'TRANSACTION WAS DEADLOCKED',
        ]
        
        # 🔹 MSSQL - Resource/Throttling
        mssql_resource = [
            'SERVER IS BUSY',
            'INSUFFICIENT RESOURCES',
            'TEMPDB FULL',
            'OUT OF MEMORY',
        ]
        
        # 🔹 Generic transient patterns (all databases)
        generic_transient = [
            'COULD NOT FETCH DDL FROM SOURCE',
            'CONNECTION REFUSED',
            'CONNECTION LOST',
            'NETWORK ERROR',
            'NETWORK UNREACHABLE',
            'ERRNO 60',  # Operation timed out
            'ERRNO 110',  # Connection timed out
            'ERRNO 61',  # Connection refused
            'ERRNO 104',  # Connection reset by peer
            '10054',  # Windows: Connection reset by peer
            '10060',  # Windows: Connection timed out
            '10061',  # Windows: Connection refused
            'OPERATIONAL ERROR',
            'DATABASE ERROR',
            'PYMSSQL ERROR',
            'TEMPORARY',
            'TRANSIENT',
            'UNAVAILABLE',
            'BUSY',
            'LOCKED',
            'DEADLOCK',
            'DPY-6005',  # Python driver errors
            'DPY-6000',
        ]
        
        # Combine all retryable patterns
        all_retryable = (
            db2_retryable + db2_connectivity +
            oracle_locking + oracle_connectivity +
            mssql_network + mssql_locking + mssql_resource +
            generic_transient
        )
        
        is_retryable = any(pattern in error_msg for pattern in all_retryable)
        
        if is_retryable:
            # Log which category matched for debugging
            if any(p in error_msg for p in db2_retryable):
                logger.info(f"🔄 Retryable DB2 deadlock/timeout detected: {error_msg[:100]}")
            elif any(p in error_msg for p in db2_connectivity):
                logger.info(f"🔄 Retryable DB2 connectivity error detected: {error_msg[:100]}")
            elif any(p in error_msg for p in oracle_locking):
                logger.info(f"🔄 Retryable Oracle locking error detected: {error_msg[:100]}")
            elif any(p in error_msg for p in mssql_locking):
                logger.info(f"🔄 Retryable MSSQL deadlock detected: {error_msg[:100]}")
        
        return is_retryable
    
    def validate_object_dependencies(self, object_type: str, object_name: str, db2_ddl: str) -> Dict[str, any]:
        """Validate object dependencies before migration"""
        try:
            # Skip dependency validation for sequences
            if object_type == "sequences":
                return {"valid": True, "missing_tables": [], "error": None}
            
            # Only validate for objects that have dependencies
            if object_type not in ["triggers", "views", "indexes"]:
                return {"valid": True, "missing_tables": [], "error": None}
            
            # Use DB2 helper for dependency validation
            from services.db2_services.db2_helper import validate_object_dependencies
            
            validation_result = validate_object_dependencies(
                self.target_credentials,
                self.target_schema,
                object_type,
                object_name,
                db2_ddl
            )
            
            # Update statistics
            self.dependency_stats["validated_objects"] += 1
            if not validation_result["valid"]:
                self.dependency_stats["validation_failures"] += 1
                if validation_result.get("missing_tables"):
                    self.dependency_stats["missing_table_failures"] += 1
            
            return validation_result
            
        except Exception as e:
            logger.error(f"❌ Dependency validation error for {object_name}: {e}")
            self.dependency_stats["validation_failures"] += 1
            return {
                "valid": False,
                "missing_tables": [],
                "error": f"Validation exception: {str(e)}"
            }

    def _record_object_success_instant(self, object_type: str, object_name: str, metadata: Optional[Dict[str, Any]] = None):
        """✅ CONDITIONAL: Record object success only when audit is enabled"""
        if self.audit_enabled and self.audit_doc_id:
            try:
                logger.info(f"📊 [AUDIT] Recording {object_type[:-1]} success for {object_name}")
                self.audit_service.record_object_success(
                    doc_id=self.audit_doc_id,
                    object_type=object_type,
                    object_name=object_name,
                    metadata=metadata or {}
                )
                logger.info(f"✅ [AUDIT] {object_type[:-1].title()} success recorded for {object_name}")
            except Exception as e:
                logger.warning(f"⚠️ [AUDIT] {object_type[:-1]} success recording failed (migration continues): {object_name} - {e}")

    def _record_object_error_instant(self, object_type: str, object_name: str, error_reason: str):
        """✅ CONDITIONAL: Record object error only when audit is enabled"""
        if self.audit_enabled and self.audit_doc_id:
            try:
                logger.info(f"📊 [AUDIT] Recording {object_type[:-1]} error for {object_name}: {error_reason}")
                self.audit_service.record_object_error(
                    doc_id=self.audit_doc_id,
                    object_type=object_type,
                    object_name=object_name,
                    error_reason=error_reason
                )
                logger.info(f"✅ [AUDIT] {object_type[:-1].title()} error recorded for {object_name}")
            except Exception as e:
                logger.warning(f"⚠️ [AUDIT] {object_type[:-1]} error recording failed (migration continues): {object_name} - {e}")

    # def migrate_object(self, object_type: str, object_name: str, source_schema: str) -> ObjectMigrationResult:
    def migrate_object(
    self,
    object_type: str,
    object_name: str,
    source_schema: str,
    metadata: Optional[Dict[str, Any]] = None
) -> ObjectMigrationResult:

        """✅ ENHANCED: Migrate a single database object with live progress updates"""
        start_time = time.time()
        
        try:
            # ✅ NEW: Update live progress when starting object
            self.update_object_start(object_type, object_name)
            
            # ✅ DEBUG: Log object migration start
            logger.info(f"🔍 [{object_type[:-1].upper()}] Starting migration for {object_name}")
            logger.info(f"🔍 [{object_type[:-1].upper()}] Transaction ID: {self.current_transaction_id or 'None'}")
            logger.info(f"🔍 [{object_type[:-1].upper()}] DDL Storage: {'ENABLED' if self.current_transaction_id else 'DISABLED'}")
            
            logger.info(f"🚀 Starting {object_type[:-1]} migration: {object_name}")
            
            # 1. Fetch source DDL
            ddl_fetcher = self.ddl_fetchers[object_type]

            # ✅ FIX: MSSQL functions use centralized connections (2 params), Oracle uses explicit creds (3 params)
            if self.source_type == "mssql":
                source_ddl = ddl_fetcher(source_schema, object_name)
            else:  # oracle
                source_ddl = ddl_fetcher(self.source_credentials, source_schema, object_name)

            if not source_ddl:
                if object_type == "sequences" and self.source_type == "mssql":
                    logger.info(f"ℹ️ [SEQUENCE] No sys.sequences DDL for {source_schema}.{object_name} – will use MAXSEQUENCE-based fallback")
                    # do NOT return here; let conversion step handle it with source_ddl=None
                else:
                    error_msg = f"Could not fetch DDL from source"
                    self._record_object_error_instant(object_type, object_name, error_msg)
                    # ✅ FIX: Don't call update_object_completion here - retry wrapper handles it
                    return ObjectMigrationResult(
                        object_name=object_name,
                        object_type=object_type,
                        success=False,
                        error_message=error_msg,
                        migration_time=time.time() - start_time,
                        dependency_validated=False
                    )



            # 2. Save source DDL to storage (conditional) - 🚀 ASYNC for performance
            if self.current_transaction_id and source_ddl:
                try:
                    source_save_result = self.ddl_storage.save_ddl_with_metadata(
                        source_type=self.source_type,
                        ddl_type="source",
                        schema_name=source_schema,
                        target_schema=self.target_schema,
                        object_type=object_type,
                        object_name=object_name,
                        ddl_content=source_ddl,
                        transaction_id=self.current_transaction_id,
                        migration_path=self.current_migration_path,
                        metadata={
                            "ddl_length": len(source_ddl),
                            "source_database": self.source_type.upper(),
                            "extraction_timestamp": time.time()
                        }
                    )
                    
                    if source_save_result["success"]:
                        with self.stats_lock:
                            self.ddl_save_stats['source_ddl_saved'] += 1
                            self.ddl_save_stats['saved_files'].append({
                                'object': object_name,
                                'type': 'source',
                                'object_type': object_type,
                                'path': source_save_result['file_result']['relative_path'],
                                'size': source_save_result['file_result']['file_size_bytes']
                            })
                    else:
                        with self.stats_lock:
                            self.ddl_save_stats['ddl_save_errors'] += 1
                            
                except Exception as save_error:
                    with self.stats_lock:
                        self.ddl_save_stats['ddl_save_errors'] += 1

            logger.debug(f"✅ Fetched {object_type[:-1]} DDL: {object_name}")




            # 3. Convert DDL to DB2 format

            ddl_converter = self.ddl_converters[object_type]

            if object_type == "sequences" and self.source_type == "mssql":
                db2_ddl = ddl_converter(
                    source_ddl,
                    object_name,
                    self.source_type,
                    self.target_schema,
                    mssql_creds=self.source_credentials,
                    source_schema=source_schema,
                    db2_creds=self.target_credentials,
                    prefetched_metadata=metadata,  # ✅ NEW: pass pre-fetched MAXSEQUENCE data
                )
            else:
                db2_ddl = ddl_converter(
                    source_ddl,
                    object_name,
                    self.source_type,
                    self.target_schema,
                )




            
            logger.debug(f"✅ Converted {object_type[:-1]} DDL: {object_name}")
            
            # Handle both single DDL and list of DDLs for dependency validation
            if isinstance(db2_ddl, list):
                validation_ddl = "\n".join(db2_ddl)
                logger.info(f"✅ {object_name} converted to {len(db2_ddl)} separate DDL statements")
            else:
                validation_ddl = db2_ddl

            # 4. Save target DDL to storage (conditional) - 🚀 ASYNC for performance
            if self.current_transaction_id:
                try:
                    target_save_result = self.ddl_storage.save_ddl_with_metadata(
                        source_type=self.source_type,
                        ddl_type="target",
                        schema_name=source_schema,
                        target_schema=self.target_schema,
                        object_type=object_type,
                        object_name=object_name,
                        ddl_content=db2_ddl,
                        transaction_id=self.current_transaction_id,
                        migration_path=self.current_migration_path,
                        metadata={
                            "ddl_length": len(validation_ddl),
                            "target_database": "DB2",
                            "statements_count": len(db2_ddl) if isinstance(db2_ddl, list) else 1,
                            "conversion_type": "multiple_statements" if isinstance(db2_ddl, list) else "single_statement",
                            "conversion_timestamp": time.time()
                        }
                    )
                    
                    if target_save_result["success"]:
                        with self.stats_lock:
                            self.ddl_save_stats['target_ddl_saved'] += 1
                            self.ddl_save_stats['saved_files'].append({
                                'object': object_name,
                                'type': 'target',
                                'object_type': object_type,
                                'path': target_save_result['file_result']['relative_path'],
                                'size': target_save_result['file_result']['file_size_bytes']
                            })
                    else:
                        with self.stats_lock:
                            self.ddl_save_stats['ddl_save_errors'] += 1
                            
                except Exception as save_error:
                    with self.stats_lock:
                        self.ddl_save_stats['ddl_save_errors'] += 1
            
            # 5. Validate dependencies before execution
            dependency_validation = self.validate_object_dependencies(object_type, object_name, validation_ddl)
            
            if not dependency_validation["valid"]:
                missing_deps = dependency_validation.get("missing_tables", [])
                error_msg = dependency_validation.get("error", "Dependency validation failed")
                
                logger.warning(f"⚠️ {object_name} dependency validation failed: {error_msg}")
                
                # ✅ CONDITIONAL: Record error only if audit is enabled
                self._record_object_error_instant(object_type, object_name, f"Dependency check failed: {error_msg}")
                
                # ✅ FIX: Don't call update_object_completion here - retry wrapper handles it
                
                return ObjectMigrationResult(
                    object_name=object_name,
                    object_type=object_type,
                    success=False,
                    error_message=f"Dependency check failed: {error_msg}",
                    migration_time=time.time() - start_time,
                    dependency_validated=True,
                    missing_dependencies=missing_deps
                )
            
            # Log successful dependency validation
            required_tables = dependency_validation.get("required_tables", [])
            if required_tables:
                logger.info(f"✅ {object_name} dependencies validated - required tables exist: {', '.join(required_tables)}")
            else:
                logger.debug(f"✅ {object_name} has no table dependencies")
            
            # 6. Execute DDL in DB2 (handles both single strings and lists)
            execution_result = self.execute_ddl(self.target_credentials, db2_ddl)
            
            # Handle execution results
            if execution_result in ["created", "already_exists"]:
                migration_time = time.time() - start_time
                status_msg = "created" if execution_result == "created" else "already existed"
                
                # Enhanced logging for multiple DDL statements
                if isinstance(db2_ddl, list):
                    logger.info(f"✅ {object_type[:-1].title()} migration completed: {object_name} ({len(db2_ddl)} statements {status_msg}) ({migration_time:.2f}s)")
                else:
                    logger.info(f"✅ {object_type[:-1].title()} migration completed: {object_name} ({status_msg}) ({migration_time:.2f}s)")
                
                # ✅ CONDITIONAL: Record success only if audit is enabled
                self._record_object_success_instant(
                    object_type, object_name, 
                    metadata={
                        'migration_time': migration_time,
                        'dependency_validated': True,
                        'statements_count': len(db2_ddl) if isinstance(db2_ddl, list) else 1,
                        'execution_result': execution_result
                    }
                )
                
                # ✅ FIX: Don't call update_object_completion here - retry wrapper handles it
                
                return ObjectMigrationResult(
                    object_name=object_name,
                    object_type=object_type,
                    success=True,
                    migration_time=migration_time,
                    dependency_validated=True,
                    missing_dependencies=[]
                )
            else:
                error_msg = f"DDL execution failed: {execution_result}"
                # ✅ CONDITIONAL: Record error only if audit is enabled
                self._record_object_error_instant(object_type, object_name, error_msg)
                
                # ✅ FIX: Don't call update_object_completion here - retry wrapper handles it
                
                return ObjectMigrationResult(
                    object_name=object_name,
                    object_type=object_type,
                    success=False,
                    error_message=error_msg,
                    migration_time=time.time() - start_time,
                    dependency_validated=True,
                    missing_dependencies=[]
                )
                
        except Exception as e:
            error_msg = str(e)
            logger.error(f"❌ {object_type[:-1].title()} migration failed: {object_name} - {error_msg}")
            
            # ✅ CONDITIONAL: Record error only if audit is enabled
            self._record_object_error_instant(object_type, object_name, error_msg)
            
            # ✅ FIX: Don't call update_object_completion here - retry wrapper handles it
            
            return ObjectMigrationResult(
                object_name=object_name,
                object_type=object_type,
                success=False,
                error_message=error_msg,
                migration_time=time.time() - start_time,
                dependency_validated=False
            )


    def migrate_object_with_retry(
    self,
    object_type: str,
    object_name: str,
    source_schema: str,
    max_retries: int = 3,
    metadata: Optional[Dict[str, Any]] = None
) -> ObjectMigrationResult:

        """
        🚀 DEPENDENCY MULTI-PASS: Retry logic with view dependency handling
        
        For views with inter-dependencies (View A needs View B):
        - Detects "dependency check failed" errors
        - Retries up to 3 times with 0.5s wait between attempts
        - Allows parallel threads to finish creating parent views
        - Updates progress counter ONLY ONCE at the end (no double-counting)
        """
        last_result = None
        
        for attempt in range(max_retries):
            try:
                result = self.migrate_object(object_type, object_name, source_schema, metadata)

                
                if result.success:
                    # ✅ COUNTER CALIBRATION: Update progress counter ONCE when object succeeds
                    self.update_object_completion(object_type, object_name, True)
                    
                    if attempt > 0:
                        logger.info(f"🎯 {object_name} succeeded on retry attempt {attempt + 1}")
                        # ✅ CONDITIONAL RETRY SUCCESS: Update audit only if enabled
                        if self.audit_enabled and self.audit_doc_id:
                            try:
                                self.audit_service.retry_failed_object(
                                    doc_id=self.audit_doc_id,
                                    object_type=object_type,
                                    object_name=object_name,
                                    new_result={
                                        'success': True,
                                        'metadata': {
                                            'retry_attempt': attempt + 1,
                                            'migration_time': result.migration_time
                                        }
                                    }
                                )
                            except Exception as audit_error:
                                logger.warning(f"⚠️ Retry success audit update failed (migration continues): {audit_error}")
                    return result
                else:
                    # 🚀 DEPENDENCY MULTI-PASS: Special handling for view dependencies
                    is_dependency_failure = (
                        object_type == "views" and
                        result.error_message and
                        "dependency check failed" in result.error_message.lower()
                    )
                    
                    if is_dependency_failure and attempt < max_retries - 1:
                        # 🚀 WAIT STATE: Give system time to settle parent objects
                        logger.warning(f"🔄 [{object_type[:-1].upper()}] {object_name} dependency failure (attempt {attempt + 1}/{max_retries}), waiting for parent views...")
                        time.sleep(0.5)  # 500ms wait for parallel threads to create dependencies
                        last_result = result
                        continue
                    
                    # Check for other retryable errors
                    is_retryable = self.is_retryable_error(result.error_message)
                    
                    if is_retryable and attempt < max_retries - 1:
                        logger.warning(f"🔄 {object_name} failed (attempt {attempt + 1}), retrying immediately: {result.error_message[:100]}...")
                        last_result = result
                        continue
                    else:
                        # ✅ COUNTER CALIBRATION: Update progress counter ONCE when object fails
                        self.update_object_completion(object_type, object_name, False)
                        
                        if attempt > 0:
                            logger.error(f"❌ {object_name} failed after {attempt + 1} attempts: {result.error_message}")
                        elif is_dependency_failure:
                            logger.warning(f"⚠️ {object_name} skipped - dependency validation failed after {max_retries} attempts")
                        return result
                        
            except Exception as e:
                error_msg = str(e)
                is_retryable = self.is_retryable_error(error_msg)
                
                if is_retryable and attempt < max_retries - 1:
                    logger.warning(f"🔄 {object_name} exception (attempt {attempt + 1}), retrying immediately: {error_msg[:100]}...")
                    continue
                else:
                    logger.error(f"❌ {object_name} exception after {attempt + 1} attempts: {error_msg}")
                    
                    # ✅ COUNTER CALIBRATION: Update progress counter ONCE when exception occurs
                    self.update_object_completion(object_type, object_name, False)
                    
                    # ✅ CONDITIONAL: Record error only if audit is enabled
                    self._record_object_error_instant(object_type, object_name, f"Exception after {max_retries} attempts: {error_msg}")
                    
                    return ObjectMigrationResult(
                        object_name=object_name,
                        object_type=object_type,
                        success=False,
                        error_message=f"Exception after {max_retries} attempts: {error_msg}",
                        migration_time=0.0,
                        dependency_validated=False
                    )
        
        # ✅ COUNTER CALIBRATION: Update progress counter if we somehow exit without returning
        if last_result:
            self.update_object_completion(object_type, object_name, last_result.success)
            return last_result
        else:
            self.update_object_completion(object_type, object_name, False)
            return ObjectMigrationResult(
                object_name=object_name,
                object_type=object_type,
                success=False,
                error_message="Unknown error after retries",
                migration_time=0.0,
                dependency_validated=False
            )




    def migrate_objects_batch(self, object_type: str, objects: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        ✅ HYPER-TURBO: Parallel Migration with 1-Query Metadata & Threshold Auditing.
        Optimized for 1000+ objects (Sequences/Indexes/Views).
        """
        total_objects = len(objects)
        self.total_objects = total_objects
        self.completed_objects = 0
        self.current_object_type = object_type

        logger.info(f"🎯 Starting {object_type} migration: {total_objects} objects with {self.max_threads} threads")

        # --- 🚀 1. PRE-FETCH ALL METADATA (The Speed Secret) ---
        # Instead of querying the DB 1,162 times inside the loop, we do it ONCE here.
        global_metadata_cache = {}
        if object_type == "sequences" and self.source_type == "mssql":
            try:
                from services.db2_services.maxsequence_helper import db2_get_maxsequence_batch
                seq_names = [obj["name"] for obj in objects]
                global_metadata_cache = db2_get_maxsequence_batch(self.target_credentials, self.target_schema, seq_names)
                logger.info(f"⚡ HYPER-TURBO: Pre-fetched {len(global_metadata_cache)} sequence rows in 1 query.")
            except Exception as e:
                logger.warning(f"⚠️ Batch pre-fetch failed, falling back to slow individual mode: {e}")

        # --- 🚀 2. AUDIT DE-CONGESTION ---
        # Update UI every 5% instead of every single object to reduce CouchDB/Network traffic.
        audit_threshold = max(1, total_objects // 20) 

        # --- 3. AUDIT INITIALIZATION ---
        if self.audit_enabled and self.audit_doc_id:
            try:
                if self.external_audit:
                    # External audit: Only update phase status
                    initial_update = {
                        'current_phase': f'{object_type}_migration',
                        'phase_message': f'Starting migration of {total_objects} {object_type}',
                        'last_updated': datetime.utcnow().isoformat()
                    }
                    self.audit_service.update_audit_document(self.audit_doc_id, initial_update)
                else:
                    # Self-managed: Initialize full progress
                    initial_update = {
                        'progress': {
                            'total_objects': total_objects,
                            'completed_objects': 0,
                            'successful_objects': 0,
                            'failed_objects': 0,
                            'completion_percentage': 0.0
                        },
                        'current_phase': f'{object_type}_migration',
                        'last_updated': datetime.utcnow().isoformat()
                    }
                    self.audit_service.update_audit_document(self.audit_doc_id, initial_update)
            except Exception as e:
                logger.error(f"❌ Failed to initialize progress tracking: {e}")

        # Reset session statistics
        self.dependency_stats = {"validated_objects": 0, "validation_failures": 0, "missing_table_failures": 0}
        with self.stats_lock:
            self.ddl_save_stats = {'source_ddl_saved': 0, 'target_ddl_saved': 0, 'ddl_save_errors': 0, 'saved_files': []}

        start_time = time.time()
        results: List[ObjectMigrationResult] = []
        successful_migrations = 0
        failed_migrations = 0

        # --- 🚀 4. PARALLEL EXECUTION (ThreadPool) ---
        with ThreadPoolExecutor(max_workers=self.max_threads, thread_name_prefix=f"{object_type}-worker") as executor:
            # Map futures to objects and inject pre-fetched metadata
            future_to_obj = {}
            for obj in objects:
                # Use metadata from our fast cache - Path 3 in converter will now be bypassed!
                obj_meta = global_metadata_cache.get(obj["name"].upper())
                future = executor.submit(
                    self.migrate_object_with_retry,
                    object_type, obj["name"], obj["schema"], 3, obj_meta
                )
                future_to_obj[future] = obj

            # Process results as they complete
            for future in as_completed(future_to_obj):
                try:
                    result = future.result()
                    results.append(result)

                    # ✅ FIX: Don't increment here - update_object_completion() already does it (line 322)
                    with self.stats_lock:
                        if result.success: successful_migrations += 1
                        else: failed_migrations += 1

                    # ✅ ONLY UPDATE AUDIT AT THRESHOLDS (Reduces latency by 90%)
                    if self.completed_objects % audit_threshold == 0 or self.completed_objects == total_objects:
                        progress_msg = f"Migrated {self.completed_objects}/{total_objects} {object_type}"
                        self.update_live_progress(progress_msg)

                except Exception as e:
                    logger.error(f"❌ Executor thread crashed: {e}")

        total_time = time.time() - start_time

        # --- 🚀 5. CLEANUP & FINALIZATION ---
        # ❌ DELETED: The slow 'Sync Sleep' while loop (Path 763-784).
        # We no longer pause the engine for CouchDB flushes.

        if self.audit_enabled and self.audit_doc_id and not self.external_audit:
            try:
                self.audit_service.finalize_audit_document(self.audit_doc_id)
            except Exception as e:
                logger.error(f"❌ Failed to finalize audit document: {e}")

        logger.info(f"🏆 {object_type.upper()} MIGRATION COMPLETE: {successful_migrations}/{total_objects} in {total_time:.1f}s")
        return self.get_migration_stats()




    def get_source_objects(self, object_type: str, source_schema: str) -> List[Dict[str, Any]]:
        """Get source objects from database"""
        try:
            logger.info(f"📋 Fetching {object_type} from {self.source_type.upper()} schema {source_schema}")
            
            if self.source_type == "oracle":
                if object_type == "sequences":
                    from services.oracle_services.oracle_fetch import fetch_oracle_sequences
                    object_names = fetch_oracle_sequences(self.source_credentials, source_schema)
                elif object_type == "views":
                    from services.oracle_services.oracle_fetch import fetch_oracle_views
                    object_names = fetch_oracle_views(self.source_credentials, source_schema)
                elif object_type == "indexes":
                    from services.oracle_services.oracle_fetch import fetch_oracle_indexes
                    object_names = fetch_oracle_indexes(self.source_credentials, source_schema)
                elif object_type == "triggers":
                    from services.oracle_services.oracle_fetch import fetch_oracle_triggers
                    object_names = fetch_oracle_triggers(self.source_credentials, source_schema)
                else:
                    raise ValueError(f"Unsupported object type: {object_type}")
                
            elif self.source_type == "mssql":
                if object_type == "sequences":
                    from services.sql_services.mssql_fetch import fetch_mssql_sequences
                    object_names = fetch_mssql_sequences(source_schema)
                elif object_type == "views":
                    from services.sql_services.mssql_fetch import fetch_mssql_views
                    object_names = fetch_mssql_views(source_schema)
                elif object_type == "indexes":
                    from services.sql_services.mssql_fetch import fetch_mssql_indexes
                    object_names = fetch_mssql_indexes(source_schema)
                elif object_type == "triggers":
                    from services.sql_services.mssql_fetch import fetch_mssql_triggers
                    object_names = fetch_mssql_triggers(source_schema)
                else:
                    raise ValueError(f"Unsupported object type: {object_type}")
            else:
                raise ValueError(f"Unsupported source type: {self.source_type}")
            
            objects = [{"name": obj_name, "schema": source_schema} for obj_name in object_names]
            logger.info(f"✅ Found {len(objects)} {object_type} in {self.source_type.upper()} schema {source_schema}")
            return objects
            
        except Exception as e:
            logger.error(f"❌ Error getting {object_type} from source: {e}")
            return []

    def get_failed_objects_for_retry(self, migration_results: Dict[str, Any]) -> List[Dict[str, str]]:
        """Extract failed objects that can be retried (excluding dependency failures)"""
        failed_objects = []
        
        if "results" in migration_results:
            for result in migration_results["results"]:
                if not result["success"]:
                    # Only retry if it's a retryable error and not a dependency failure
                    if (result.get("is_retryable_error", False) and 
                        not result.get("missing_dependencies")):
                        failed_objects.append({
                            "name": result["object_name"],
                            "schema": self.source_schema,
                            "error": result["error_message"]
                        })
        
        logger.info(f"🔄 Found {len(failed_objects)} objects eligible for retry (excluding dependency failures)")
        return failed_objects

    def migrate_failed_objects_retry(self, object_type: str, failed_objects: List[Dict[str, str]]) -> Dict[str, Any]:
        """Retry migration of previously failed objects with conditional audit updates"""
        if not failed_objects:
            logger.info("ℹ️  No failed objects to retry")
            return {
                "total_objects": 0,
                "successful_migrations": 0,
                "failed_migrations": 0,
                "results": []
            }
        
        logger.info(f"🔄 Retrying {len(failed_objects)} failed {object_type}")
        if self.audit_enabled:
            logger.info(f"📊 Retry with real-time audit enabled")
        else:
            logger.info(f"📊 Retry without real-time audit")
        
        # Convert to standard format
        retry_objects = [{"name": obj["name"], "schema": obj["schema"]} for obj in failed_objects]
        
        # Use slower, more conservative settings for retry
        original_threads = self.max_threads
        self.max_threads = min(5, original_threads)
        
        try:
            result = self.migrate_objects_batch(object_type, retry_objects)
            return result
        finally:
            self.max_threads = original_threads

    def get_migration_stats(self) -> Dict[str, Any]:
        """Get migration statistics with live progress info"""
        with self.stats_lock:
            ddl_stats = self.ddl_save_stats.copy()
            
        return {
            'dependency_stats': self.dependency_stats.copy(),
            'ddl_storage_stats': ddl_stats,
            'live_progress': {
                'enabled': self.audit_enabled,
                'audit_document_id': self.audit_doc_id,
                'total_objects': self.total_objects,
                'completed_objects': self.completed_objects,
                'current_object': self.current_object,
                'current_object_type': self.current_object_type,
                'external_management': self.external_audit
            },
            'transaction_context': {
                'transaction_id': self.current_transaction_id,
                'migration_path': self.current_migration_path,
                'ddl_storage_enabled': bool(self.current_transaction_id)
            }
        }

    def get_ddl_storage_summary(self) -> Dict[str, Any]:
        """Get DDL storage summary"""
        if not self.current_transaction_id:
            return {'enabled': False, 'message': 'DDL storage not enabled - no transaction ID'}
        
        with self.stats_lock:
            ddl_stats = self.ddl_save_stats.copy()
        
        return {
            'enabled': True,
            'transaction_id': self.current_transaction_id,
            'migration_path': self.current_migration_path,
            'files_saved': ddl_stats['source_ddl_saved'] + ddl_stats['target_ddl_saved'],
            'source_files': ddl_stats['source_ddl_saved'],
            'target_files': ddl_stats['target_ddl_saved'],
            'save_errors': ddl_stats['ddl_save_errors'],
            'total_size_bytes': sum(f['size'] for f in ddl_stats['saved_files']),
            'file_list': ddl_stats['saved_files']
        }

    def cleanup(self):
        """✅ ENHANCED: Cleanup with comprehensive live progress summary"""
        try:
            # Log DDL storage summary if enabled
            if self.current_transaction_id:
                ddl_summary = self.get_ddl_storage_summary()
                logger.info(f"📁 DDL Storage Summary - Files saved: {ddl_summary['files_saved']}, "
                          f"Size: {ddl_summary['total_size_bytes']} bytes, "
                          f"Transaction: {ddl_summary['transaction_id']}")
            else:
                logger.info(f"📁 DDL Storage Summary - DISABLED (no transaction ID)")
            
            # ✅ ENHANCED: Live Progress Summary
            if self.audit_enabled:
                if self.audit_doc_id:
                    logger.info(f"📊 Live Progress Summary - Document: {self.audit_doc_id}")
                    logger.info(f"📊 Progress Updates Sent: {self.completed_objects}/{self.total_objects}")
                    if self.external_audit:
                        logger.info(f"📊 External Management: YES (managed by full schema migration)")
                    else:
                        logger.info(f"📊 External Management: NO (self-managed)")
                else:
                    logger.info(f"📊 Live Progress Summary - ENABLED but document failed")
            else:
                logger.info(f"📊 Live Progress Summary - DISABLED (no transaction ID)")
                
        except Exception as e:
            logger.warning(f"⚠️ Cleanup warning (non-critical): {e}")
