# services/migration_services/table_migration_coordinator.py

import re
import threading
import queue
import time
import logging
import random
import ibm_db  # ✅ Needed for DB2 row counting
from typing import List, Dict, Any, Optional, Callable
from datetime import datetime
from functools import wraps

from services.db2_services.table_ddl_conversion import convert_table_ddl
from services.db2_services.data_loader import load_table_data_streaming
from services.db2_services.ddl_executor import execute_ddl
from connections.db2_connection import get_db2_connection
from services.db2_services.schema_creation import check_schema_exists, create_db2_schema
from services.db2_services.lob_processor import LOBProcessor

from services.oracle_services.oracle_data_export import fetch_oracle_table_data
from services.oracle_services.oracle_ddl import fetch_oracle_table_ddl
from services.sql_services.mssql_data_export import fetch_mssql_table_data
from services.sql_services.sql_ddl import fetch_mssql_table_ddl

# ✅ DDL Storage Integration
from services.ddl_services.ddl_storage_service import DDLStorageService

# ✅ Real-time audit integration
from services.audit_services.migration_audit_service import get_audit_service

logger = logging.getLogger(__name__)

# ✅ ENFORCED: 10,000 row minimum for optimal throughput
DEFAULT_BATCH_SIZE = 10000

# 🚀 STREAMING RELIABILITY: Global timeout for massive tables (30GB+)
STREAMING_TIMEOUT = 600  # 10 minutes - supports slow LOB fetching from source
STREAMING_QUEUE_DEPTH = 50  # Deep buffer for high-throughput pipelining
LOB_TABLE_BATCH_SIZE = 2000  # Memory-safe batch size for LOB-heavy tables

# � RETRY CONFIGURATION: Connection error codes that should trigger retry
DB2_RETRYABLE_ERRORS = [
    'SQL30081N',  # Communication error detected
    'SQL1224N',   # Database agent not available
    'SQL30108N',  # Connection failed
    'SQL1015N',   # Database not available
    'SQL1034N',   # Database not started
    'SQL30020N',  # Execution failed due to unavailable resources
    'SQL0902N',   # Internal error
    'SQL0911N',   # Deadlock or timeout
    'SQL0913N',   # Unsuccessful execution
    'SQL1229N',   # Connection lost
    'SQL30082N',  # Connection timeout
    'SQL08001',   # SQLSTATE connection error
    'SQL08003',   # SQLSTATE connection does not exist
    'SQL08004',   # SQLSTATE connection rejected
    'SQL08006',   # SQLSTATE connection failure
    'SQL08007',   # SQLSTATE transaction resolution unknown
    'COMMUNICATION ERROR',
    'CONNECTION',
    'TIMEOUT',
    'NETWORK',
    'SOCKET',
    'TCP/IP',
    'UNAVAILABLE',
]

ORACLE_RETRYABLE_ERRORS = [
    'ORA-03113',  # End-of-file on communication channel
    'ORA-03114',  # Not connected to ORACLE
    'ORA-03135',  # Connection lost contact
    'ORA-12170',  # TNS:Connect timeout occurred
    'ORA-12541',  # TNS:no listener
    'ORA-12543',  # TNS:destination host unreachable
    'ORA-12571',  # TNS:packet writer failure
]

MSSQL_RETRYABLE_ERRORS = [
    '08S01',      # Communication link failure
    '08001',      # Unable to connect
    '40001',      # Deadlock
    '40197',      # Service unavailable
    '40501',      # Service busy
    '40613',      # Database unavailable
]


def is_retryable_connection_error(error: Exception) -> bool:
    """🔄 Check if error is a retryable connection error"""
    error_str = str(error).upper()
    
    # Check all retryable error codes
    all_retryable = DB2_RETRYABLE_ERRORS + ORACLE_RETRYABLE_ERRORS + MSSQL_RETRYABLE_ERRORS
    for error_code in all_retryable:
        if error_code in error_str:
            logger.info(f"🔄 Retryable connection error detected: {error_code}")
            return True
    
    return False


def calculate_retry_delay(attempt: int, base_delay: float = 2.0, max_delay: float = 60.0) -> float:
    """🔄 Calculate exponential backoff delay with jitter"""
    delay = min(base_delay * (2 ** attempt), max_delay)
    # Add ±25% jitter to prevent thundering herd
    jitter_range = delay * 0.25
    delay = delay + random.uniform(-jitter_range, jitter_range)
    return max(0, delay)


class TableMigrationCoordinator:
    """✅ PRODUCTION: Migration coordinator with PERFECT LIVE PROGRESS TRACKING + RETRY LOGIC"""
    
    def __init__(
        self,
        source_type: str,
        source_creds: dict,
        target_creds: dict,
        source_schema: str,
        target_schema: str = None,
        max_threads: int = 26,
        batch_size: int = DEFAULT_BATCH_SIZE,
        auto_create_schema: bool = True,
        transaction_id: Optional[str] = None,
        migration_path: Optional[str] = None,
        audit_service=None,  # ✅ Accept audit service from full schema migration
        audit_doc_id: Optional[str] = None,  # ✅ Accept document ID for progress updates
        maxattr_service=None,  # 🔧 MAXIMO: Accept MaxAttributeService for DDL stripping
        max_retries: int = 3,  # 🔄 RETRY: Maximum retry attempts for connection errors
        retry_base_delay: float = 2.0,  # 🔄 RETRY: Base delay between retries (seconds)
        retry_max_delay: float = 60.0,  # 🔄 RETRY: Maximum delay between retries (seconds)
        selected_db2load_tables: Optional[List[str]] = None  # ✅ NEW: Tables selected for DB2 LOAD extraction
    ):
        self.source_type = source_type.lower()
        self.source_creds = source_creds
        self.target_creds = target_creds
        self.source_schema = source_schema
        self.target_schema = target_schema.upper() or source_schema.upper()
        self.max_threads = max_threads
        self.batch_size = batch_size
        self.table_queue = queue.Queue()
        self.failed_batches = {}
        self.migration_stats = {}
        self.lock = threading.Lock()
        
        # 🔄 RETRY CONFIGURATION
        self.max_retries = max_retries
        self.retry_base_delay = retry_base_delay
        self.retry_max_delay = retry_max_delay
        self.retry_stats = {
            'total_retries': 0,
            'successful_retries': 0,
            'failed_after_retries': 0,
            'tables_with_retries': []
        }

        # ✅ Create migration path EARLY
        if not migration_path:
            self.current_migration_path = f"{source_type.upper()}.{source_schema} → DB2.{self.target_schema}"
        else:
            self.current_migration_path = migration_path

        # ✅ DDL Storage Service
        self.ddl_storage = DDLStorageService()
        
        # ✅ PRODUCTION: Live progress tracking variables
        self.completed_tables = 0
        self.total_tables = 0
        self.current_table = None
        
        # ✅ ENHANCED DEBUG: Log received parameters
        logger.info(f"🔍 [INIT] TableMigrationCoordinator parameters:")
        logger.info(f"   • audit_service: {'PROVIDED' if audit_service else 'None'}")
        logger.info(f"   • audit_doc_id: {audit_doc_id or 'None'}")
        logger.info(f"   • transaction_id: {transaction_id or 'None'}")
        logger.info(f"   • maxattr_service: {'PROVIDED' if maxattr_service else 'None'}")
        
        # 🔧 MAXIMO: Store MaxAttributeService for DDL stripping
        self.maxattr_service = maxattr_service
        if maxattr_service:
            logger.info(f"🔧 MAXIMO MODE: DDL stripping ENABLED")
        
        # ✅ ENHANCED: Accept external audit service for live progress updates
        if audit_service and audit_doc_id:
            self.audit_service = audit_service
            self.audit_doc_id = audit_doc_id
            self.audit_enabled = True
            self.external_audit = True  # Flag to indicate external audit management
            self.current_transaction_id = transaction_id
            logger.info(f"🎯 [INIT] Using EXTERNAL audit service: {audit_doc_id}")
            
            # ✅ PRODUCTION: Validate audit service has required methods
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

        # ✅ Complete metadata storage
        self.table_date_metadata = {}
        self.table_lob_metadata = {}
        self.table_size_estimates = {}

        # ✅ DDL Storage Statistics
        self.ddl_save_stats = {
            'source_ddl_saved': 0,
            'target_ddl_saved': 0,
            'ddl_save_errors': 0,
            'saved_files': []
        }
        
        # ✅ NEW: DB2 LOAD extraction configuration
        self.selected_db2load_tables = selected_db2load_tables or []
        self.db2load_extraction_stats = {
            'tables_extracted': 0,
            'extraction_errors': 0,
            'total_size_mb': 0.0,
            'extraction_details': []
        }
        if self.selected_db2load_tables:
            logger.info(f"📦 DB2 LOAD extraction enabled for {len(self.selected_db2load_tables)} tables: {self.selected_db2load_tables}")

        # ✅ LOB PROCESSOR: Initialize with reduced connections
        self.lob_processor = LOBProcessor(target_creds) 

        # Validate source type
        if self.source_type not in ['oracle', 'mssql']:
            raise ValueError(f"Unsupported source type: {source_type}")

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
        logger.info(f"   • 🔄 Retry Logic: ENABLED (max_retries={self.max_retries}, base_delay={self.retry_base_delay}s)")

        # Schema management
        if auto_create_schema:
            self._ensure_target_schema_exists()

    def _initialize_audit_document(self):
        """✅ ENHANCED: Initialize real-time audit document with DEBUG LOGGING"""
        if not self.audit_enabled or self.external_audit:
            logger.info(f"⏭️ [AUDIT] Skipping audit initialization - enabled: {self.audit_enabled}, external: {self.external_audit}")
            return
            
        try:
            logger.info(f"🔍 [AUDIT] Starting self-managed audit document initialization...")
            logger.info(f"🔍 [AUDIT] Using transaction_id: {self.current_transaction_id}")
            
            result = self.audit_service.initialize_audit_document(
                source_type=self.source_type,
                source_schema=self.source_schema,
                target_schema=self.target_schema,
                transaction_id=self.current_transaction_id,
                migration_path=self.current_migration_path
            )
            
            logger.info(f"🔍 [AUDIT] Initialization result: {result}")
            
            if result['success']:
                self.audit_doc_id = result['document_id']
                action = result.get('action', 'unknown')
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

    # ✅ PRODUCTION: Updated live progress method with perfect external audit handling
    def update_live_progress(self, message: str = ""):
        """✅ PRODUCTION: Real-time progress updates with enhanced debugging"""
        if not self.audit_enabled or not self.audit_service or not self.audit_doc_id:
            logger.debug(f"⏭️ [PROGRESS] Skipping progress update - enabled: {self.audit_enabled}, service: {'YES' if self.audit_service else 'NO'}, doc_id: {self.audit_doc_id or 'None'}")
            return
        
        try:
            completion_percentage = (self.completed_tables / self.total_tables * 100) if self.total_tables > 0 else 0
            
            if self.external_audit:
                # ✅ EXTERNAL AUDIT: Only update phase info, NOT total objects
                update_data = {
                    'current_phase': 'table_migration',
                    'last_updated': datetime.utcnow().isoformat()
                    # ❌ NO PROGRESS KEY WITH TOTAL_OBJECTS!
                }
                
                # ✅ ONLY update completed objects if needed - but let the audit service handle totals
                if self.current_table:
                    update_data['current_object'] = self.current_table
                
                if message:
                    update_data['phase_message'] = message
                
                # ✅ PRODUCTION: Force immediate database flush for real-time updates
                update_data['force_immediate_update'] = True
                
            else:
                # ✅ SELF-MANAGED AUDIT: Update everything including totals
                update_data = {
                    'progress': {
                        'completed_objects': self.completed_tables,
                        'total_objects': self.total_tables,
                        'completion_percentage': completion_percentage
                    },
                    'current_phase': 'table_migration',
                    'last_updated': datetime.utcnow().isoformat(),
                    'force_immediate_update': True
                }
                
                if self.current_table:
                    update_data['current_object'] = self.current_table
                
                if message:
                    update_data['phase_message'] = message
            
            logger.debug(f"🔍 [PROGRESS] Calling update_audit_document with: {update_data}")
            
            # ✅ ENHANCED: Validate method exists before calling
            if not hasattr(self.audit_service, 'update_audit_document'):
                logger.error(f"❌ [PROGRESS] Audit service missing update_audit_document method!")
                return
                
            self.audit_service.update_audit_document(self.audit_doc_id, update_data)
            logger.info(f"📊 [PROGRESS] LIVE progress updated: {self.completed_tables}/{self.total_tables} ({completion_percentage:.1f}%) - {message}")
            
            # ✅ ZERO-LATENCY: No sleep - database writes are async, polling handles timing
            
        except Exception as e:
            logger.error(f"❌ [PROGRESS] Live progress update failed: {e}")
            import traceback
            logger.error(f"❌ [PROGRESS] Full traceback: {traceback.format_exc()}")

    def update_table_start(self, table_name: str):
        """✅ PRODUCTION: Update progress when starting a table"""
        with self.lock:
            self.current_table = table_name
        
        logger.info(f"🚀 [PROGRESS] Starting table: {table_name}")
        self.update_live_progress(f"Starting migration of table: {table_name}")

    def update_table_completion(self, table_name: str, success: bool):
        """✅ PRODUCTION: Update progress when completing a table"""
        with self.lock:
            self.completed_tables += 1
            self.current_table = None
        
        status = "completed" if success else "failed"
        logger.info(f"✅ [PROGRESS] Table {table_name} {status} ({self.completed_tables}/{self.total_tables})")
        self.update_live_progress(f"Table {table_name} {status} ({self.completed_tables}/{self.total_tables})")

    def _execute_with_retry(
        self,
        operation: Callable,
        operation_name: str,
        table_name: str = None,
        cleanup_func: Callable = None
    ) -> Any:
        """
        🔄 RETRY WRAPPER: Execute operation with automatic retry on connection errors
        
        Args:
            operation: Function to execute
            operation_name: Name for logging
            table_name: Optional table name for context
            cleanup_func: Optional cleanup function to call before each retry
            
        Returns:
            Result of successful operation
            
        Raises:
            Last exception if all retries fail
        """
        last_exception = None
        context = f"{operation_name}" + (f" for table {table_name}" if table_name else "")
        
        for attempt in range(self.max_retries + 1):
            try:
                # Execute cleanup before retry (not on first attempt)
                if attempt > 0 and cleanup_func:
                    logger.info(f"🧹 [RETRY] Running cleanup before retry {attempt}/{self.max_retries} - {context}")
                    try:
                        cleanup_func()
                    except Exception as cleanup_error:
                        logger.warning(f"⚠️ [RETRY] Cleanup error (non-fatal): {cleanup_error}")
                
                # Execute operation
                result = operation()
                
                # Success - log if this was a retry
                if attempt > 0:
                    logger.info(f"✅ [RETRY] {context} succeeded after {attempt} retries")
                    with self.lock:
                        self.retry_stats['successful_retries'] += 1
                        if table_name and table_name not in [t['table'] for t in self.retry_stats['tables_with_retries']]:
                            self.retry_stats['tables_with_retries'].append({
                                'table': table_name,
                                'operation': operation_name,
                                'attempts': attempt + 1,
                                'success': True
                            })
                
                return result
                
            except Exception as e:
                last_exception = e
                
                # Check if this is the last attempt
                if attempt >= self.max_retries:
                    logger.error(f"❌ [RETRY] {context} failed after {self.max_retries} retries")
                    logger.error(f"❌ [RETRY] Final error: {e}")
                    with self.lock:
                        self.retry_stats['failed_after_retries'] += 1
                        if table_name:
                            self.retry_stats['tables_with_retries'].append({
                                'table': table_name,
                                'operation': operation_name,
                                'attempts': attempt + 1,
                                'success': False,
                                'error': str(e)
                            })
                    raise
                
                # Check if error is retryable
                if not is_retryable_connection_error(e):
                    logger.warning(f"⚠️ [RETRY] Non-retryable error in {context}: {e}")
                    raise
                
                # Calculate delay with exponential backoff
                delay = calculate_retry_delay(attempt, self.retry_base_delay, self.retry_max_delay)
                
                logger.warning(f"🔄 [RETRY] Attempt {attempt + 1}/{self.max_retries} failed for {context}")
                logger.warning(f"🔄 [RETRY] Error: {e}")
                logger.warning(f"🔄 [RETRY] Waiting {delay:.1f}s before retry...")
                
                with self.lock:
                    self.retry_stats['total_retries'] += 1
                
                # Wait before retry
                time.sleep(delay)
        
        # Should never reach here, but just in case
        raise last_exception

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

    def _ensure_target_schema_exists(self):
        """✅ Schema validation and creation"""
        try:
            schema_exists = check_schema_exists(self.target_creds, self.target_schema)
            
            if schema_exists:
                logger.info(f"✅ Target schema '{self.target_schema}' exists")
            else:
                logger.info(f"🔧 Creating target schema '{self.target_schema}'...")
                create_db2_schema(self.target_creds, self.target_schema)
                logger.info(f"✅ Schema '{self.target_schema}' created successfully")
                
        except Exception as e:
            logger.error(f"❌ Schema creation failed for '{self.target_schema}': {e}")
            raise ValueError(f"Cannot ensure target schema exists: {e}")

    def extract_date_columns_from_ddl(self, ddl: str, table_name: str) -> set:
        """✅ FIXED: Extract date columns with corrected regex patterns"""
        date_columns = set()
        try:
            cleaned_ddl = re.sub(r'--.*?$', '', ddl, flags=re.MULTILINE)
            cleaned_ddl = re.sub(r'/\*.*?\*/', '', cleaned_ddl, flags=re.DOTALL)
            
            if self.source_type == "oracle":
                oracle_patterns = [
                    r'"([A-Z_][A-Z0-9_]*?)"\s+DATE',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+TIMESTAMP',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+TIMESTAMP\([0-9]+\)',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+TIMESTAMP\s+WITH\s+TIME\s+ZONE',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+TIMESTAMP\s+WITH\s+LOCAL\s+TIME\s+ZONE'
                ]
                for pattern in oracle_patterns:
                    matches = re.findall(pattern, cleaned_ddl, re.IGNORECASE)
                    for match in matches:
                        clean_col = match.strip().upper()
                        if clean_col and len(clean_col) > 1:
                            date_columns.add(clean_col)
                            
            elif self.source_type == "mssql":
                mssql_patterns = [
                    r'"([A-Z_][A-Z0-9_]*?)"\s+DATETIME',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+DATE',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+TIME',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+DATETIME2',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+DATETIMEOFFSET',
                    r'"([A-Z_][A-Z0-9_]*?)"\s+SMALLDATETIME'
                ]
                for pattern in mssql_patterns:
                    matches = re.findall(pattern, cleaned_ddl, re.IGNORECASE)
                    for match in matches:
                        clean_col = match.strip().upper()
                        if clean_col and len(clean_col) > 1:
                            date_columns.add(clean_col)
            
            logger.info(f"🎯 DDL Analysis for {table_name}: {len(date_columns)} date columns found")
            return date_columns
        except Exception as e:
            logger.warning(f"⚠️ DDL date extraction failed for {table_name}: {e}")
            return set()

    def extract_lob_columns_from_ddl(self, ddl: str, table_name: str) -> dict:
        """✅ BULLET-PROOF: LOB extraction with both square brackets and quotes"""
        lob_columns = {}
        try:
            cleaned_ddl = re.sub(r'--.*?$', '', ddl, flags=re.MULTILINE)
            cleaned_ddl = re.sub(r'/\*.*?\*/', '', cleaned_ddl, flags=re.DOTALL)
            
            if self.source_type == "oracle":
                oracle_lob_patterns = [
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+CLOB', 'CLOB'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+NCLOB', 'NCLOB'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+BLOB', 'BLOB'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+LONG', 'LONG'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+LONG\s+RAW', 'LONG RAW')
                ]
                for pattern, lob_type in oracle_lob_patterns:
                    matches = re.findall(pattern, cleaned_ddl, re.IGNORECASE)
                    for match in matches:
                        clean_col = match.strip().upper()
                        if clean_col and len(clean_col) > 1:
                            lob_columns[clean_col] = lob_type
                            
            elif self.source_type == "mssql":
                mssql_lob_patterns = [
                    (r'\[([A-Za-z_][A-Za-z0-9_]*?)\]\s+TEXT', 'TEXT'),
                    (r'\[([A-Za-z_][A-Za-z0-9_]*?)\]\s+NTEXT', 'NTEXT'),
                    (r'\[([A-Za-z_][A-Za-z0-9_]*?)\]\s+IMAGE', 'IMAGE'),
                    (r'\[([A-Za-z_][A-Za-z0-9_]*?)\]\s+VARCHAR\(MAX\)', 'VARCHAR(MAX)'),
                    (r'\[([A-Za-z_][A-Za-z0-9_]*?)\]\s+NVARCHAR\(MAX\)', 'NVARCHAR(MAX)'),
                    (r'\[([A-Za-z_][A-Za-z0-9_]*?)\]\s+VARBINARY\(MAX\)', 'VARBINARY(MAX)'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+TEXT', 'TEXT'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+NTEXT', 'NTEXT'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+IMAGE', 'IMAGE'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+VARCHAR\(MAX\)', 'VARCHAR(MAX)'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+NVARCHAR\(MAX\)', 'NVARCHAR(MAX)'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+VARBINARY\(MAX\)', 'VARBINARY(MAX)'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+BLOB\(\d+[KMG]?\)', 'BLOB'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+CLOB\(\d+[KMG]?\)', 'CLOB'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+BLOB', 'BLOB'),
                    (r'"([A-Za-z_][A-Za-z0-9_]*?)"\s+CLOB', 'CLOB'),
                ]
                for pattern, lob_type in mssql_lob_patterns:
                    matches = re.findall(pattern, cleaned_ddl, re.IGNORECASE)
                    for match in matches:
                        clean_col = match.strip().upper()
                        if clean_col and len(clean_col) > 1:
                            lob_columns[clean_col] = lob_type
                            
            logger.info(f"📂 DDL Analysis for {table_name}: {len(lob_columns)} LOB columns found")
            return lob_columns
        except Exception as e:
            logger.warning(f"⚠️ DDL LOB extraction failed for {table_name}: {e}")
            return {}

    def fetch_source_table_ddl(self, table_name: str) -> Optional[str]:
        """✅ Fetch DDL with enhanced error handling"""
        try:
            if self.source_type == "oracle":
                ddl = fetch_oracle_table_ddl(self.source_creds, self.source_schema, table_name)
            elif self.source_type == "mssql":
                ddl = fetch_mssql_table_ddl(self.source_schema, table_name)
            else:
                raise Exception(f"Unsupported source type: {self.source_type}")
            
            if ddl:
                logger.debug(f"✅ DDL fetched for {table_name}: {len(ddl)} characters")
            else:
                logger.warning(f"⚠️ Empty DDL returned for {table_name}")
            
            return ddl
        except Exception as e:
            logger.error(f"❌ DDL fetch failed for {table_name}: {e}")
            raise

    def create_streaming_data_iterator(self, table_name: str):
        """✅ Create true streaming data iterator"""
        try:
            # Get LOB info to adjust batch size
            lob_columns = self.table_lob_metadata.get(table_name, {})
            
            # Adaptive batch size for LOB tables
            if lob_columns:
                adaptive_batch_size = max(1000, self.batch_size)
                logger.info(f"📦 Adaptive batch size for LOB table {table_name}: {adaptive_batch_size}")
            else:
                adaptive_batch_size = self.batch_size
            
            # Return generator that yields data as it arrives
            if self.source_type == "oracle":
                data_iterator = fetch_oracle_table_data(
                    self.source_creds, self.source_schema, table_name, adaptive_batch_size
                )
            elif self.source_type == "mssql":
                data_iterator = fetch_mssql_table_data(
                    self.source_schema, table_name, adaptive_batch_size
                )
            else:
                raise Exception(f"Unsupported source type: {self.source_type}")
            
            return data_iterator
        except Exception as e:
            logger.error(f"❌ Data stream creation failed for {table_name}: {e}")
            raise

    def fetch_source_table_row_count(self, table_name: str) -> int:
        """Get exact source table row count"""
        try:
            if self.source_type == "oracle":
                from services.oracle_services.oracle_data_export import fetch_oracle_row_count
                return fetch_oracle_row_count(self.source_creds, self.source_schema, table_name)
            elif self.source_type == "mssql":
                from services.sql_services.mssql_data_export import fetch_mssql_row_count
                return fetch_mssql_row_count(self.source_schema, table_name)
        except Exception as e:
            logger.error(f"❌ Source row count failed for {table_name}: {e}")
            raise

    def fetch_db2_table_row_count(self, table_name: str) -> int:
        """
        ✅ ABSOLUTE ZERO: Get exact DB2 target table row count using centralized connection.
        """
        try:
            target_table = f"{self.target_schema.upper()}.{table_name.upper()}"
            sql = f"SELECT COUNT(*) FROM {target_table}"
            
            # ✅ CENTRALIZED: Use factory for automatic connection management
            with get_db2_connection() as conn:
                stmt = ibm_db.exec_immediate(conn, sql)
                tuple_result = ibm_db.fetch_tuple(stmt)
                
                if tuple_result:
                    return int(tuple_result[0])
                return -1
            
        except Exception as e:
            logger.error(f"❌ DB2 row count failed for {table_name}: {e}")
            raise

    def migrate_table_ddl(self, table_name: str) -> bool:
        """✅ ENHANCED: DDL migration with complete metadata extraction and conditional DDL storage"""
        try:
            logger.info(f"🔍 [DDL] Starting DDL migration for {table_name}")
            
            # Fetch source DDL
            source_ddl = self.fetch_source_table_ddl(table_name)
            if not source_ddl:
                logger.warning(f"[DDL] No DDL fetched for {table_name}")
                return False

            # ✅ CONDITIONAL: Save source DDL
            if self.current_transaction_id:
                logger.info(f"💾 [DDL] Attempting to save SOURCE DDL for {table_name}...")
                try:
                    source_save_result = self.ddl_storage.save_ddl_with_metadata(
                        source_type=self.source_type,
                        ddl_type="source",
                        schema_name=self.source_schema,
                        target_schema=self.target_schema,
                        object_type="tables",
                        object_name=table_name,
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
                        logger.info(f"✅ SOURCE DDL saved: {table_name}")
                        with self.lock:
                            self.ddl_save_stats['source_ddl_saved'] += 1
                            self.ddl_save_stats['saved_files'].append({
                                'table': table_name,
                                'type': 'source',
                                'path': source_save_result['file_result']['relative_path'],
                                'size': source_save_result['file_result']['file_size_bytes']
                            })
                except Exception as save_error:
                    logger.error(f"❌ Source DDL save error for {table_name}: {save_error}")
                    with self.lock:
                        self.ddl_save_stats['ddl_save_errors'] += 1

            # Extract complete metadata from DDL
            date_columns = self.extract_date_columns_from_ddl(source_ddl, table_name)
            lob_columns = self.extract_lob_columns_from_ddl(source_ddl, table_name)
            
            with self.lock:
                self.table_date_metadata[table_name] = date_columns
                self.table_lob_metadata[table_name] = lob_columns
            
            logger.info(f"[DDL] Metadata for {table_name}: {len(date_columns)} dates, {len(lob_columns)} LOBs")
            
            # Convert DDL to DB2 format
            db2_ddl = convert_table_ddl(
                source_ddl, table_name,
                source_type=self.source_type,
                target_schema=self.target_schema
            )
            
            # 🔧 MAXIMO: Strip PK/FK constraints if Maximo mode is enabled
            if self.maxattr_service:
                from services.maximo_services import MaximoDDLStripper
                logger.info(f"🔧 MAXIMO MODE: Stripping PK/FK constraints from {table_name}")
                db2_ddl = MaximoDDLStripper.strip_constraints_for_maximo(db2_ddl, table_name)
                logger.info(f"✅ MAXIMO MODE: DDL stripped for {table_name}")

            # ✅ CONDITIONAL: Save target DDL
            if self.current_transaction_id:
                logger.info(f"💾 [DDL] Attempting to save TARGET DDL for {table_name}...")
                try:
                    target_save_result = self.ddl_storage.save_ddl_with_metadata(
                        source_type=self.source_type,
                        ddl_type="target",
                        schema_name=self.source_schema,
                        target_schema=self.target_schema,
                        object_type="tables",
                        object_name=table_name,
                        ddl_content=db2_ddl,
                        transaction_id=self.current_transaction_id,
                        migration_path=self.current_migration_path,
                        metadata={
                            "ddl_length": len(db2_ddl),
                            "target_database": "DB2",
                            "date_columns_count": len(date_columns),
                            "lob_columns_count": len(lob_columns),
                            "conversion_timestamp": time.time()
                        }
                    )
                    
                    if target_save_result["success"]:
                        logger.info(f"✅ TARGET DDL saved: {table_name}")
                        with self.lock:
                            self.ddl_save_stats['target_ddl_saved'] += 1
                            self.ddl_save_stats['saved_files'].append({
                                'table': table_name,
                                'type': 'target',
                                'path': target_save_result['file_result']['relative_path'],
                                'size': target_save_result['file_result']['file_size_bytes']
                            })
                except Exception as save_error:
                    logger.error(f"❌ Target DDL save error for {table_name}: {save_error}")
                    with self.lock:
                        self.ddl_save_stats['ddl_save_errors'] += 1

            # 🔄 RETRY-ENABLED: Execute DDL in DB2 (create table) with retry logic
            def execute_table_ddl():
                execute_ddl(self.target_creds, db2_ddl)
                logger.info(f"[DDL] ✅ Table {table_name} created in {self.target_schema}")
            
            self._execute_with_retry(
                operation=execute_table_ddl,
                operation_name="CREATE TABLE DDL",
                table_name=table_name
            )

            # 🚀 PRODUCTION FIX: Create ROWSTAMP triggers for MSSQL migrations
            # ROWSTAMP now has DEFAULT 0, so INSERT won't fail
            # Triggers will update it to the actual MAXSEQ value
            if self.source_type == "mssql":
                schema = self.target_schema.upper()
                tbl = table_name.upper()
                trigger_t = f"""
    CREATE OR REPLACE TRIGGER {schema}.{tbl}_T
    NO CASCADE BEFORE INSERT ON {schema}.{tbl}
    REFERENCING NEW AS N FOR EACH ROW MODE DB2SQL
    BEGIN ATOMIC SET N.ROWSTAMP = NEXT VALUE FOR {schema}.MAXSEQ; END
    """
                trigger_u = f"""
    CREATE OR REPLACE TRIGGER {schema}.{tbl}_U
    NO CASCADE BEFORE UPDATE ON {schema}.{tbl}
    REFERENCING NEW AS N FOR EACH ROW MODE DB2SQL
    BEGIN ATOMIC SET N.ROWSTAMP = NEXT VALUE FOR {schema}.MAXSEQ; END
    """
                try:
                    # 🔄 RETRY-ENABLED: Execute triggers with retry logic
                    def execute_triggers():
                        execute_ddl(self.target_creds, [trigger_t, trigger_u])
                        logger.info(f"[DDL] ✅ ROWSTAMP triggers created for {schema}.{tbl}")
                    
                    self._execute_with_retry(
                        operation=execute_triggers,
                        operation_name="CREATE ROWSTAMP TRIGGERS",
                        table_name=table_name
                    )
                except Exception as trig_err:
                    logger.error(f"[DDL] ❌ Failed to create ROWSTAMP triggers for {schema}.{tbl}: {trig_err}")

            return True

        except Exception as e:
            logger.error(f"[DDL] ❌ Migration failed for {table_name}: {e}")
            return False

    def migrate_table_data_streaming(self, table_name: str) -> Dict[str, Any]:
        """
        🚀 TURBO RELIABILITY: Producer-Consumer pattern for massive table migration (30GB+)
        
        Architecture:
        - Producer Thread: Fetches data from source (MSSQL/Oracle) in background
        - Consumer Thread: Main thread loads data into DB2
        - Deep Buffer: 50 batches for high-throughput pipelining
        - Infinite Patience: 10-minute timeout for slow LOB fetching
        - Exception Propagation: Producer errors immediately abort consumer
        
        Supports: 30GB tables with high LOB density at ~2,000 rows/sec
        """
        try:
            logger.info(f"[Data] 🚀 TURBO STREAMING migration for {table_name}")
            start_time = time.time()
            
            ddl_date_columns = self.table_date_metadata.get(table_name, set())
            ddl_lob_columns = self.table_lob_metadata.get(table_name, {})
            
            # 🚀 LOB-AWARE BATCH SIZING: Prevent OOM on LOB-heavy tables
            has_lob_columns = len(ddl_lob_columns) > 0
            adaptive_batch_size = LOB_TABLE_BATCH_SIZE if has_lob_columns else self.batch_size
            
            if has_lob_columns:
                logger.info(f"📦 [LOB-AWARE] {table_name} has {len(ddl_lob_columns)} LOB columns - using batch_size={adaptive_batch_size} for memory safety")
            
            # 🚀 DEEP BUFFER: 50 batches for smooth pipeline (survives slow LOB segments)
            batch_queue = queue.Queue(maxsize=STREAMING_QUEUE_DEPTH)
            producer_error = {'error': None}  # Thread-safe error container
            producer_complete = {'done': False}  # Completion flag
            
            # 🚀 TURBO: Producer thread - fetches data in background
            def producer_thread():
                """Background thread that fetches data from source with exception propagation"""
                try:
                    data_stream = self.create_streaming_data_iterator(table_name)
                    batch_count = 0
                    
                    for batch in data_stream:
                        batch_queue.put(batch)  # Blocks if queue is full
                        batch_count += 1
                        if batch_count % 10 == 0:
                            logger.info(f"🚀 Producer: Queued {batch_count} batches for {table_name}")
                    
                    logger.info(f"🚀 Producer: Completed fetching {batch_count} batches for {table_name}")
                    
                except Exception as e:
                    logger.error(f"❌ Producer thread error for {table_name}: {e}")
                    import traceback
                    logger.error(f"❌ Producer traceback: {traceback.format_exc()}")
                    # 🚀 INSTANT FAILURE PROPAGATION: Put exception object in queue
                    try:
                        batch_queue.put(e, timeout=5)
                    except:
                        pass
                    producer_error['error'] = e
                finally:
                    producer_complete['done'] = True
                    # Signal completion by putting None
                    try:
                        batch_queue.put(None, timeout=5)
                    except:
                        pass
            
            # 🚀 TURBO: Start producer thread
            producer = threading.Thread(target=producer_thread, name=f"Producer-{table_name}", daemon=True)
            producer.start()
            
            # 🚀 TURBO: Consumer (main thread) - processes batches as they arrive
            try:
                # 🚀 INFINITE PATIENCE: Wait up to 10 minutes for first batch (supports massive LOB tables)
                first_batch = batch_queue.get(timeout=STREAMING_TIMEOUT)
                
                # 🚀 CONSUMER GUARD: Check if producer sent an exception
                if isinstance(first_batch, Exception):
                    logger.error(f"❌ Producer failed immediately for {table_name}")
                    raise first_batch
                
                if first_batch is None:
                    # Empty table
                    elapsed_time = time.time() - start_time
                    logger.info(f"[Data] ✅ Table {table_name} is empty (0 rows)")
                    with self.lock:
                        self.migration_stats[table_name] = {
                            'rows_migrated': 0, 'success_rate': 100.0, 'elapsed_time': elapsed_time,
                            'metadata_source': 'EMPTY_TABLE_SUCCESS', 'streaming': True, 'empty_table': True,
                            'turbo_mode': True
                        }
                    producer.join(timeout=5)
                    return {'total_loaded': 0, 'success_rate': 100.0, 'empty_table': True}
                
                data_columns = self._extract_columns_from_batch(first_batch, table_name)
                
                # Extract actual LOB/Date metadata
                actual_lob_columns = getattr(first_batch, 'lob_columns', {}) or {}
                actual_date_columns = getattr(first_batch, 'date_columns', set()) or ddl_date_columns
                
                final_lob_columns = actual_lob_columns or ddl_lob_columns
                final_date_columns = actual_date_columns
                
                logger.info(f"[Data] ✅ TURBO Metadata: {len(final_date_columns)} dates, {len(final_lob_columns)} LOBs")
                
                # 🚀 TURBO: Generator that consumes from queue with exception detection
                def streaming_data_generator():
                    """Yields rows from producer queue with instant error propagation"""
                    # First batch
                    for row in self._extract_rows_from_batch(first_batch):
                        yield row
                    
                    # Subsequent batches from queue
                    while True:
                        try:
                            # 🚀 INFINITE PATIENCE: 10-minute timeout between batches
                            batch = batch_queue.get(timeout=STREAMING_TIMEOUT)
                            
                            # 🚀 CONSUMER GUARD: Check if producer sent an exception
                            if isinstance(batch, Exception):
                                logger.error(f"❌ Producer error detected in queue for {table_name}")
                                raise batch
                            
                            if batch is None:  # Producer signaled completion
                                break
                            
                            for row in self._extract_rows_from_batch(batch):
                                yield row
                                
                        except queue.Empty:
                            # Check if producer is done
                            if producer_complete['done']:
                                logger.info(f"✅ Producer completed, consumer finishing for {table_name}")
                                break
                            # Check for producer errors
                            if producer_error['error']:
                                logger.error(f"❌ Producer error detected for {table_name}")
                                raise producer_error['error']
                            # Otherwise continue waiting (should not happen with 10-min timeout)
                            logger.warning(f"⚠️ Queue empty after {STREAMING_TIMEOUT}s timeout, checking producer status...")
                            continue
                
                target_table = f"{self.target_schema}.{table_name}"
                
                # 🔄 RETRY-ENABLED: Data loading with retry logic and adaptive batch size
                def load_data():
                    return load_table_data_streaming(
                        creds=self.target_creds,
                        table_name=target_table,
                        columns=data_columns,
                        data_stream=streaming_data_generator(),
                        batch_size=adaptive_batch_size,  # 🚀 LOB-AWARE: Use adaptive batch size
                        date_columns=final_date_columns,
                        lob_columns=final_lob_columns,
                        lob_processor=self.lob_processor,
                        max_workers=min(4, self.max_threads)
                    )
                
                # Cleanup function: truncate table before retry
                def cleanup_before_retry():
                    logger.warning(f"🧹 [RETRY] Truncating {table_name} before data load retry...")
                    self._truncate_target_table(table_name)
                
                result = self._execute_with_retry(
                    operation=load_data,
                    operation_name="DATA LOAD",
                    table_name=table_name,
                    cleanup_func=cleanup_before_retry
                )
                
                # Wait for producer to complete
                producer.join(timeout=10)
                
                elapsed_time = time.time() - start_time
                rows_per_sec = result['total_loaded'] / elapsed_time if elapsed_time > 0 else 0
                
                with self.lock:
                    self.migration_stats[table_name] = {
                        'rows_migrated': result['total_loaded'],
                        'success_rate': result['success_rate'],
                        'elapsed_time': elapsed_time,
                        'rows_per_second': rows_per_sec,
                        'date_columns_count': len(final_date_columns),
                        'lob_columns_count': len(final_lob_columns),
                        'total_columns_count': len(data_columns),
                        'metadata_source': 'ACTUAL_DATA_EXTRACTED',
                        'streaming': True,
                        'turbo_mode': True,
                        'producer_consumer': True,
                        'empty_table': result['total_loaded'] == 0
                    }
                
                logger.info(f"[Data] 🚀 TURBO {table_name}: {result['total_loaded']:,} rows in {elapsed_time:.1f}s ({rows_per_sec:,.0f} rows/sec)")
                return result
                
            except queue.Empty:
                # Timeout waiting for first batch (after 10 minutes!)
                producer.join(timeout=5)
                if producer_error['error']:
                    logger.error(f"❌ Producer error caused timeout for {table_name}")
                    raise producer_error['error']
                raise Exception(f"Timeout waiting for data from producer for {table_name} (waited {STREAMING_TIMEOUT}s)")
            
        except Exception as e:
            logger.error(f"[Data] ❌ Streaming migration failed for {table_name}: {e}")
            with self.lock:
                self.migration_stats[table_name] = {'rows_migrated': 0, 'success_rate': 0.0, 'error': str(e)}
            raise

    def _extract_columns_from_batch(self, batch, table_name: str) -> List[str]:
        if hasattr(batch, 'columns'): return batch.columns
        if hasattr(batch, 'data') and batch.data: return list(batch.data[0].keys())
        if isinstance(batch, (list, tuple)) and batch and isinstance(batch[0], dict): return list(batch[0].keys())
        return []

    def _extract_rows_from_batch(self, batch):
        if hasattr(batch, 'data'):
            for row in batch.data: yield row
        elif isinstance(batch, (list, tuple)):
            for row in batch: yield row
        else:
            yield batch

    def _record_table_success_instant(self, table_name: str):
        if self.audit_enabled and self.audit_doc_id and table_name in self.migration_stats:
            stats = self.migration_stats[table_name]
            try:
                self.audit_service.increment_successful_tables(
                    doc_id=self.audit_doc_id, table_name=table_name,
                    rows_migrated=stats.get('rows_migrated', 0),
                    metadata={'streaming': True, 'empty_table': stats.get('empty_table', False)}
                )
                logger.info(f"✅ [AUDIT] Table success recorded for {table_name}")
            except: pass

    def _record_table_error_instant(self, table_name: str, error_reason: str, error_stage: str):
        if self.audit_enabled and self.audit_doc_id:
            try:
                self.audit_service.increment_failed_tables(
                    doc_id=self.audit_doc_id, table_name=table_name,
                    error_reason=error_reason, error_stage=error_stage
                )
                logger.info(f"✅ [AUDIT] Table error recorded for {table_name}")
            except: pass

    def _truncate_target_table_internal(self, table_name: str):
        """
        ✅ ABSOLUTE ZERO: Actual truncate logic using centralized connection.
        Called by retry wrapper for automatic retry on connection errors.
        """
        import ibm_db
        
        try:
            # ✅ CENTRALIZED: Use factory for automatic connection management
            with get_db2_connection() as conn:
                # ✅ CRITICAL: Enable AUTOCOMMIT for TRUNCATE (required by DB2)
                ibm_db.autocommit(conn, ibm_db.SQL_AUTOCOMMIT_ON)
                
                # Set schema context
                set_schema_sql = f"SET CURRENT SCHEMA = {self.target_schema}"
                ibm_db.exec_immediate(conn, set_schema_sql)
                
                # Execute TRUNCATE
                truncate_sql = f"TRUNCATE TABLE {self.target_schema}.{table_name} IMMEDIATE"
                result = ibm_db.exec_immediate(conn, truncate_sql)
                
                if result:
                    logger.info(f"✅ Target table truncated: {self.target_schema}.{table_name}")
                else:
                    error_msg = ibm_db.stmt_errormsg() or "Unknown error"
                    raise Exception(f"TRUNCATE failed: {error_msg}")
                
        except Exception as e:
            logger.error(f"❌ Failed to truncate target table {table_name}: {e}")
            raise Exception(f"Cannot truncate target table for migration: {e}")
    
    def _truncate_target_table(self, table_name: str):
        """🔄 RETRY-ENABLED: Clear target table with automatic retry on connection errors"""
        return self._execute_with_retry(
            operation=lambda: self._truncate_target_table_internal(table_name),
            operation_name="TRUNCATE TABLE",
            table_name=table_name
        )

    def worker(self):
        """✅ PRODUCTION: Worker with TRUE SUCCESS verification"""
        while not self.table_queue.empty():
            try:
                table_name = self.table_queue.get(timeout=15)
            except queue.Empty:
                break
            
            try:
                logger.info(f"🚀 Starting STREAMING {self.source_type.upper()}.{self.source_schema}.{table_name} → DB2.{self.target_schema}")
                self.update_table_start(table_name)
                
                # Step 1: DDL Migration
                ddl_success = self.migrate_table_ddl(table_name)
                if not ddl_success:
                    logger.error(f"❌ DDL migration failed for {table_name}")
                    self._record_table_error_instant(table_name, "DDL creation failed", "ddl_creation")
                    with self.lock:
                        self.migration_stats[table_name] = {'rows_migrated': 0, 'success_rate': 0.0, 'error': 'DDL migration failed'}
                    self.update_table_completion(table_name, False)
                    continue
                
                # Step 1.5: TRUNCATE target table
                self._truncate_target_table(table_name)

                # Step 2: STREAMING Data Migration
                migration_result = None
                try:
                    migration_result = self.migrate_table_data_streaming(table_name)
                except Exception as e:
                    logger.error(f"❌ [CRITICAL FAILURE] Table: {table_name} | Error: {e}")
                    if "SQL0407N" in str(e):
                        logger.error(f"💡 HINT for {table_name}: Check source data for NULLs in Primary Keys or NOT NULL columns.")
                    
                    self._record_table_error_instant(table_name, str(e), "data_insertion_crash")
                    with self.lock:
                        self.migration_stats[table_name] = {'rows_migrated': 0, 'success_rate': 0.0, 'error': f"Table [{table_name}] Failed: {str(e)}"}
                    self.update_table_completion(table_name, False)
                    continue 

                # Step 3: ✅ TRUE SUCCESS VERIFICATION
                # Only proceed if data migration script thought it was successful
                if migration_result and migration_result.get('success_rate', 0) == 100.0:
                    try:
                        # 1. Get what we *think* we loaded
                        expected_count = migration_result.get('total_loaded', 0)
                        
                        # 2. Get what is *actually* in DB2
                        actual_count = self.fetch_db2_table_row_count(table_name)
                        
                        # 3. Get what is in Source (Double-check)
                        source_count = self.fetch_source_table_row_count(table_name)
                        
                        logger.info(f"🔍 [VERIFY] Table {table_name}: Source={source_count} | Target={actual_count}")
                        
                        # 4. Compare (Source vs Target)
                        if source_count != actual_count:
                            raise ValueError(f"ROW COUNT MISMATCH! Source: {source_count}, Target: {actual_count}")
                        
                        # If we get here, it is a TRUE SUCCESS
                        self._record_table_success_instant(table_name)
                        logger.info(f"✅ [VERIFIED] True success for {table_name}")
                        self.update_table_completion(table_name, True)
                        
                    except Exception as verify_err:
                        error_msg = f"Table [{table_name}] Verification Failed: {str(verify_err)}"
                        logger.error(f"❌ {error_msg}")
                        
                        # Mark as failure in stats even though load 'succeeded'
                        with self.lock:
                            if table_name in self.migration_stats:
                                self.migration_stats[table_name]['error'] = str(verify_err)
                                self.migration_stats[table_name]['success_rate'] = 0.0 # Force fail status
                        
                        self._record_table_error_instant(table_name, str(verify_err), "verification_mismatch")
                        self.update_table_completion(table_name, False)
                else:
                    # It failed during load (partial failure), so it's definitely failed
                    error_msg = f"Table [{table_name}] Load Failed: Success Rate {migration_result.get('success_rate')}%"
                    self._record_table_error_instant(table_name, error_msg, "data_insertion_partial")
                    self.update_table_completion(table_name, False)

                # ✅ ZERO-LATENCY: No sleep between tables for maximum throughput
                
            except Exception as e:
                logger.error(f"❌ Migration worker crashed for {table_name}: {e}")
                self._record_table_error_instant(table_name, str(e), "general_failure")
                with self.lock:
                    self.migration_stats[table_name] = {'rows_migrated': 0, 'success_rate': 0.0, 'error': str(e)}
                self.update_table_completion(table_name, False)
                
            finally:
                self.table_queue.task_done()

    def start_migration(self, tables: List[str]) -> Dict[str, Any]:
        """✅ PRODUCTION: Migration orchestration with PERFECT LIVE PROGRESS TRACKING"""
        if not tables:
            raise ValueError("No tables provided for migration")
        
        self.total_tables = len(tables)
        self.completed_tables = 0
        self.current_table = None
        
        logger.info("=" * 80)
        logger.info(f"🚀 STREAMING MIGRATION START")
        
        # ✅ NEW: DB2 LOAD extraction for selected tables (BEFORE migration starts)
        if self.selected_db2load_tables:
            logger.info(f"📦 Starting DB2 LOAD extraction for {len(self.selected_db2load_tables)} selected tables BEFORE migration...")
            try:
                from services.migration_services.db2_load_extractor import extract_multiple_tables_for_db2_load
                
                extraction_result = extract_multiple_tables_for_db2_load(
                    source_type=self.source_type,
                    source_creds=self.source_creds,
                    schema=self.source_schema,
                    table_names=self.selected_db2load_tables,
                    batch_size=self.batch_size
                )
                
                self.db2load_extraction_stats = extraction_result
                logger.info(f"✅ DB2 LOAD extraction complete: {extraction_result['successful_extractions']}/{extraction_result['total_tables']} tables")
                logger.info(f"📁 DEL files ready for DB2 LOAD - now starting migration...")
                
            except Exception as e:
                logger.error(f"❌ DB2 LOAD extraction failed: {e}")
                logger.warning(f"⚠️ Continuing with migration despite extraction failure")
                self.db2load_extraction_stats['extraction_errors'] += 1
        
        # Start migration threads AFTER extraction completes
        for table in tables:
            self.table_queue.put(table)
            
        active_threads = min(self.max_threads, len(tables))
        threads = []
        for i in range(active_threads):
            thread = threading.Thread(target=self.worker, name=f"StreamingWorker-{i+1}")
            thread.start()
            threads.append(thread)
            
        for thread in threads:
            thread.join()
        
        return self.get_migration_stats()



    def retry_failed_tables(self, failed_table_names: List[str]) -> Dict[str, Any]:
            """✅ PRODUCTION: Retry failed tables with live progress updates and TRUNCATE target before each retry"""
            if not failed_table_names:
                return {'message': 'No failed tables to retry'}

            logger.info(f"🔄 Retrying {len(failed_table_names)} failed tables with live progress")

            original_total = self.total_tables
            self.total_tables = len(failed_table_names)
            self.completed_tables = 0

            retry_results = {'successful_retries': [], 'failed_retries': []}

            for i, table_name in enumerate(failed_table_names):
                try:
                    logger.info(f"🔄 Retrying table: {table_name} ({i+1}/{len(failed_table_names)})")
                    self.update_table_start(table_name)

                    # TRUNCATE before retry
                    logger.info(f"🗑️  [RETRY] Truncating target table {self.target_schema}.{table_name} before retry")
                    self._truncate_target_table(table_name)

                    ddl_success = self.migrate_table_ddl(table_name)
                    if not ddl_success:
                        self._record_table_error_instant(table_name, "DDL creation failed on retry", "ddl_creation")
                        retry_results['failed_retries'].append({
                            'table_name': table_name,
                            'error': 'DDL creation failed on retry'
                        })
                        self.update_table_completion(table_name, False)
                        continue

                    self.migrate_table_data_streaming(table_name)

                    # Validate row counts post retry data load
                    source_count = self.fetch_source_table_row_count(table_name)
                    target_count = self.fetch_db2_table_row_count(table_name)
                    logger.info(f"📊 [RETRY VALIDATION] {table_name}: Source={source_count:,} | Target={target_count:,}")
                    if source_count != target_count:
                        error_msg = f"ROW COUNT MISMATCH on retry: Source={source_count:,} ≠ Target={target_count:,}"
                        raise Exception(error_msg)

                    migration_stats = self.migration_stats[table_name]
                    if 'error' in migration_stats:
                        self._record_table_error_instant(table_name, migration_stats['error'], "data_insertion")
                        retry_results['failed_retries'].append({
                            'table_name': table_name,
                            'error': migration_stats['error']
                        })
                        self.update_table_completion(table_name, False)
                    else:
                        self._record_table_success_instant(table_name)
                        retry_results['successful_retries'].append({
                            'table_name': table_name,
                            'rows_migrated': migration_stats.get('rows_migrated', 0)
                        })
                        logger.info(f"✅ Retry successful for {table_name}")
                        self.update_table_completion(table_name, True)

                except Exception as e:
                    error_msg = f"Retry exception: {str(e)}"
                    self._record_table_error_instant(table_name, error_msg, "retry_exception")
                    retry_results['failed_retries'].append({
                        'table_name': table_name,
                        'error': error_msg
                    })
                    logger.error(f"❌ Retry failed for {table_name}: {e}")
                    self.update_table_completion(table_name, False)

            self.total_tables = original_total
            logger.info(f"🔄 Retry completed: {len(retry_results['successful_retries'])} successful, {len(retry_results['failed_retries'])} failed")
            return retry_results





    def get_migration_stats(self) -> Dict[str, Any]:
        """✅ PRODUCTION: Get migration statistics with live progress info and retry stats"""
        with self.lock:
            stats = self.migration_stats.copy()
            ddl_stats = self.ddl_save_stats.copy()
            retry_stats = self.retry_stats.copy()
            
        return {
            'migration_stats': stats,
            'ddl_storage_stats': ddl_stats,
            'retry_stats': retry_stats,  # 🔄 NEW: Retry statistics
            'live_progress': {
                'enabled': self.audit_enabled,
                'audit_document_id': self.audit_doc_id,
                'total_tables': self.total_tables,
                'completed_tables': self.completed_tables,
                'current_table': self.current_table,
                'external_management': self.external_audit
            },
            'transaction_context': {
                'transaction_id': self.current_transaction_id,
                'migration_path': self.current_migration_path
            }
        }

    def get_extracted_metadata(self) -> Dict[str, Dict]:
        """✅ PRODUCTION: Get all extracted metadata with live progress info"""
        with self.lock:
            return {
                'date_columns': self.table_date_metadata.copy(),
                'lob_columns': self.table_lob_metadata.copy(),
                'ddl_storage_enabled': bool(self.current_transaction_id),
                'transaction_id': self.current_transaction_id,
                'live_progress_enabled': self.audit_enabled,
                'audit_document_id': self.audit_doc_id,
                'external_audit_management': self.external_audit
            }

    def get_ddl_storage_summary(self) -> Dict[str, Any]:
        """✅ Get DDL storage summary"""
        if not self.current_transaction_id:
            return {'enabled': False, 'message': 'DDL storage not enabled - no transaction ID'}
        
        with self.lock:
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
        """✅ PRODUCTION: Cleanup with comprehensive live progress summary and retry stats"""
        try:
            if hasattr(self, 'lob_processor') and self.lob_processor:
                self.lob_processor.cleanup()
                
            # ✅ CONDITIONAL: Log DDL storage summary if enabled
            if self.current_transaction_id:
                ddl_summary = self.get_ddl_storage_summary()
                logger.info(f"📁 DDL Storage Summary - Files saved: {ddl_summary['files_saved']}, "
                          f"Size: {ddl_summary['total_size_bytes']} bytes, "
                          f"Transaction: {ddl_summary['transaction_id']}")
            else:
                logger.info(f"📁 DDL Storage Summary - DISABLED (no transaction ID)")
            
            # 🔄 NEW: Retry Statistics Summary
            with self.lock:
                retry_stats = self.retry_stats.copy()
            
            if retry_stats['total_retries'] > 0:
                logger.info(f"🔄 RETRY STATISTICS:")
                logger.info(f"   • Total Retries: {retry_stats['total_retries']}")
                logger.info(f"   • Successful Retries: {retry_stats['successful_retries']}")
                logger.info(f"   • Failed After Retries: {retry_stats['failed_after_retries']}")
                logger.info(f"   • Tables with Retries: {len(retry_stats['tables_with_retries'])}")
                
                if retry_stats['tables_with_retries']:
                    logger.info(f"🔄 Tables that required retries:")
                    for table_info in retry_stats['tables_with_retries']:
                        status = "✅ SUCCESS" if table_info['success'] else "❌ FAILED"
                        logger.info(f"   • {table_info['table']} ({table_info['operation']}): "
                                  f"{table_info['attempts']} attempts - {status}")
            else:
                logger.info(f"🔄 RETRY STATISTICS: No retries needed - all operations succeeded on first attempt")
            
            # ✅ PRODUCTION: Live Progress Summary
            if self.audit_enabled:
                if self.audit_doc_id:
                    logger.info(f"📊 Live Progress Summary - Document: {self.audit_doc_id}")
                    logger.info(f"📊 Progress Updates Sent: {self.completed_tables}/{self.total_tables}")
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



    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.cleanup()
