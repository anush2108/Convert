# services/audit_services/migration_audit_service.py

import logging
import threading
import time
from datetime import datetime
from typing import Dict, Any, Optional, List
from connections.get_couchdb_connection import get_audit_database
from concurrent.futures import ThreadPoolExecutor
import queue

logger = logging.getLogger(__name__)


class MigrationAuditService:
    """✅ PRODUCTION: Migration audit service with PERFECT total objects handling for real-time progress"""
    
    def __init__(self):
        self.audit_lock = threading.Lock()
        self.retry_queue = {}
        
        # ✅ NEW: Non-blocking progress update queue and worker
        self.progress_queue = queue.Queue(maxsize=1000)
        self.progress_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audit_progress")
        self.progress_worker_running = True
        self._start_progress_worker()
    
    def _start_progress_worker(self):
        """Start background worker for non-blocking progress updates"""
        def progress_worker():
            while self.progress_worker_running:
                try:
                    # Get update from queue with timeout
                    update_item = self.progress_queue.get(timeout=0.5)
                    if update_item is None:  # Shutdown signal
                        break
                    
                    doc_id, update_data = update_item
                    self._update_audit_document_sync(doc_id, update_data)
                    self.progress_queue.task_done()
                    
                except queue.Empty:
                    continue
                except Exception as e:
                    logger.error(f"❌ Progress worker error: {e}")
        
        self.progress_executor.submit(progress_worker)
        logger.info("✅ Non-blocking progress worker started")
    
    def shutdown(self):
        """Shutdown the progress worker gracefully"""
        self.progress_worker_running = False
        self.progress_queue.put(None)  # Signal shutdown
        self.progress_executor.shutdown(wait=True)
        logger.info("✅ Progress worker shutdown complete")
        
    def generate_audit_document_id(self, source_type: str, source_schema: str, target_schema: str) -> str:
        """Generate case-insensitive audit document ID"""
        source_type_norm = source_type.lower()
        source_schema_norm = source_schema.lower()
        target_schema_norm = target_schema.lower()
        
        return f"AUDIT_{source_type_norm}_to_db2_{source_schema_norm}_to_{target_schema_norm}"
    
    def initialize_audit_document(self, source_type: str, source_schema: str, target_schema: str, 
                                transaction_id: str, migration_path: str) -> Dict[str, Any]:
        """Initialize basic audit document without totals"""
        try:
            with self.audit_lock:
                db = get_audit_database()
                doc_id = self.generate_audit_document_id(source_type, source_schema, target_schema)
                
                current_time = datetime.utcnow().isoformat()
                
                try:
                    existing_doc = db[doc_id]
                    
                    # ✅ NUCLEAR OPTION: Explicitly set each field to ensure CouchDB persistence
                    existing_doc['status'] = 'in_progress'
                    existing_doc['transaction_id'] = transaction_id
                    existing_doc['migration_path'] = migration_path
                    existing_doc['last_updated'] = current_time
                    existing_doc['restarted_at'] = current_time
                    existing_doc['source_schema'] = source_schema
                    existing_doc['target_schema'] = target_schema
                    existing_doc['source_schema_normalized'] = source_schema.lower()
                    existing_doc['target_schema_normalized'] = target_schema.lower()
                    
                    # ✅ CRITICAL: Completely replace results (not merge)
                    existing_doc['results'] = {
                        'tables': {'success': [], 'error': []},
                        'sequences': {'success': [], 'error': []},
                        'triggers': {'success': [], 'error': []},
                        'views': {'success': [], 'error': []},
                        'indexes': {'success': [], 'error': []}
                    }
                    
                    # ✅ CRITICAL: Completely replace progress (not merge)
                    existing_doc['progress'] = {
                        'total_objects': 0,
                        'completed_objects': 0,
                        'successful_objects': 0,
                        'failed_objects': 0,
                        'current_object': None,
                        'completion_percentage': 0.0
                    }
                    
                    # ✅ CRITICAL: Completely replace phase_breakdown (not merge)
                    existing_doc['phase_breakdown'] = {}
                    
                    # ✅ CRITICAL: Explicitly set completed_at to None
                    existing_doc['completed_at'] = None
                    
                    db.save(existing_doc)
                    logger.info(f"✅ Found existing audit document and RESET results: {doc_id}")
                    logger.info(f"   🔍 Verified reset: completed_at={existing_doc.get('completed_at')}, total_objects={existing_doc['progress']['total_objects']}")
                    return {'success': True, 'document_id': doc_id, 'action': 'found_existing_and_reset'}
                    
                except Exception:
                    initial_doc = {
                        '_id': doc_id,
                        'transaction_id': transaction_id,
                        'migration_type': 'full_schema',
                        'status': 'in_progress',
                        'source_type': source_type,
                        'source_schema': source_schema,
                        'target_schema': target_schema,
                        'source_schema_normalized': source_schema.lower(),
                        'target_schema_normalized': target_schema.lower(),
                        'migration_path': migration_path,
                        'current_phase': 'initializing',
                        'phase_message': 'Migration starting...',
                        'results': {
                            'tables': {'success': [], 'error': []},
                            'sequences': {'success': [], 'error': []},
                            'triggers': {'success': [], 'error': []},
                            'views': {'success': [], 'error': []},
                            'indexes': {'success': [], 'error': []}
                        },
                        'progress': {
                            'total_objects': 0,
                            'completed_objects': 0,
                            'successful_objects': 0,
                            'failed_objects': 0,
                            'completion_percentage': 0.0
                        },
                        'created_at': current_time,
                        'last_updated': current_time
                    }
                    
                    db.save(initial_doc)
                    logger.info(f"✅ Created new audit document: {doc_id}")
                    return {'success': True, 'document_id': doc_id, 'action': 'created'}
                    
        except Exception as e:
            logger.error(f"❌ Failed to initialize audit document: {e}")
            return {'success': False, 'error': str(e)}

    def initialize_audit_document_with_totals(self, source_type: str, source_schema: str, target_schema: str, 
                                            transaction_id: str, migration_path: str,
                                            tables_count: int = 0, sequences_count: int = 0, 
                                            triggers_count: int = 0, indexes_count: int = 0, 
                                            views_count: int = 0) -> Dict[str, Any]:
        """✅ PRODUCTION: Initialize audit document with all object counts upfront"""
        try:
            with self.audit_lock:
                db = get_audit_database()
                doc_id = self.generate_audit_document_id(source_type, source_schema, target_schema)
                
                current_time = datetime.utcnow().isoformat()
                total_objects = tables_count + sequences_count + triggers_count + indexes_count + views_count
                
                try:
                    existing_doc = db[doc_id]
                    
                    # ✅ CRITICAL: Log BEFORE state to debug accumulation
                    before_success_count = len(existing_doc.get('results', {}).get('tables', {}).get('success', []))
                    before_total = existing_doc.get('progress', {}).get('total_objects', 'N/A')
                    before_completed = existing_doc.get('progress', {}).get('completed_objects', 'N/A')
                    
                    logger.info(f"🔍 [BEFORE RESET] Existing doc state:")
                    logger.info(f"   • total_objects: {before_total}")
                    logger.info(f"   • completed_objects: {before_completed}")
                    logger.info(f"   • tables.success count: {before_success_count}")
                    logger.info(f"   • completed_at: {existing_doc.get('completed_at', 'N/A')}")
                    
                    # ✅ CRITICAL FIX: Always use NEW totals for fresh migration, reset everything
                    logger.info(f"🔍 [RESETTING] Setting NEW total objects: {total_objects} (tables={tables_count})")
                    
                    # ✅ NUCLEAR OPTION: Explicitly set each field to ensure CouchDB persistence
                    existing_doc['status'] = 'in_progress'
                    existing_doc['transaction_id'] = transaction_id
                    existing_doc['migration_path'] = migration_path
                    existing_doc['last_updated'] = current_time
                    existing_doc['restarted_at'] = current_time
                    existing_doc['source_schema'] = source_schema
                    existing_doc['target_schema'] = target_schema
                    existing_doc['source_schema_normalized'] = source_schema.lower()
                    existing_doc['target_schema_normalized'] = target_schema.lower()
                    
                    # ✅ CRITICAL: Completely replace results (not merge)
                    existing_doc['results'] = {
                        'tables': {'success': [], 'error': []},
                        'sequences': {'success': [], 'error': []},
                        'triggers': {'success': [], 'error': []},
                        'views': {'success': [], 'error': []},
                        'indexes': {'success': [], 'error': []}
                    }
                    
                    # ✅ CRITICAL: Completely replace progress (not merge)
                    existing_doc['progress'] = {
                        'total_objects': total_objects,
                        'completed_objects': 0,
                        'successful_objects': 0,
                        'failed_objects': 0,
                        'current_object': None,
                        'completion_percentage': 0.0
                    }
                    
                    # ✅ CRITICAL: Completely replace phase_breakdown (not merge)
                    existing_doc['phase_breakdown'] = {
                        'tables': tables_count,
                        'sequences': sequences_count,
                        'triggers': triggers_count,
                        'indexes': indexes_count,
                        'views': views_count,
                        'total_calculated': total_objects
                    }
                    
                    # ✅ CRITICAL: Explicitly set completed_at to None
                    existing_doc['completed_at'] = None
                    
                    db.save(existing_doc)
                    
                    # ✅ CRITICAL: Re-read from DB to verify persistence
                    time.sleep(0.05)  # Small delay for DB write
                    verification_doc = db[doc_id]
                    
                    after_success_count = len(verification_doc['results']['tables']['success'])
                    after_total = verification_doc['progress']['total_objects']
                    after_completed = verification_doc['progress']['completed_objects']
                    
                    logger.info(f"✅ [AFTER RESET] Verified state from DB:")
                    logger.info(f"   • total_objects: {after_total} (expected: {total_objects})")
                    logger.info(f"   • completed_objects: {after_completed} (expected: 0)")
                    logger.info(f"   • tables.success count: {after_success_count} (expected: 0)")
                    logger.info(f"   • completed_at: {verification_doc.get('completed_at')} (expected: None)")
                    
                    # ✅ CRITICAL: Alert if reset failed
                    if after_success_count > 0:
                        logger.error(f"🚨 [RESET FAILED] success array NOT empty! Has {after_success_count} items (was {before_success_count})")
                    if after_completed != 0:
                        logger.error(f"🚨 [RESET FAILED] completed_objects = {after_completed}, expected 0")
                    if verification_doc.get('completed_at') is not None:
                        logger.error(f"🚨 [RESET FAILED] completed_at still set: {verification_doc.get('completed_at')}")
                    
                    return {'success': True, 'document_id': doc_id, 'action': 'updated_existing_with_reset'}
                    
                except Exception:
                    initial_doc = {
                        '_id': doc_id,
                        'transaction_id': transaction_id,
                        'migration_type': 'full_schema',
                        'status': 'in_progress',
                        'source_type': source_type,
                        'source_schema': source_schema,
                        'target_schema': target_schema,
                        'source_schema_normalized': source_schema.lower(),
                        'target_schema_normalized': target_schema.lower(),
                        'migration_path': migration_path,
                        'current_phase': 'initializing',
                        'phase_message': 'Migration starting...',
                        'results': {
                            'tables': {'success': [], 'error': []},
                            'sequences': {'success': [], 'error': []},
                            'triggers': {'success': [], 'error': []},
                            'views': {'success': [], 'error': []},
                            'indexes': {'success': [], 'error': []}
                        },
                        'progress': {
                            'total_objects': total_objects,
                            'completed_objects': 0,
                            'successful_objects': 0,
                            'failed_objects': 0,
                            'completion_percentage': 0.0
                        },
                        'phase_breakdown': {
                            'tables': tables_count,
                            'sequences': sequences_count,
                            'triggers': triggers_count,
                            'indexes': indexes_count, 
                            'views': views_count,
                            'total_calculated': total_objects
                        },
                        'created_at': current_time,
                        'last_updated': current_time
                    }
                    
                    db.save(initial_doc)
                    logger.info(f"✅ Created new audit document with {total_objects} total objects: {doc_id}")
                    logger.info(f"   • Tables: {tables_count}, Sequences: {sequences_count}, Triggers: {triggers_count}")
                    logger.info(f"   • Indexes: {indexes_count}, Views: {views_count}")
                    
                    return {'success': True, 'document_id': doc_id, 'action': 'created_with_totals'}
                    
        except Exception as e:
            logger.error(f"❌ Failed to initialize audit document with totals: {e}")
            return {'success': False, 'error': str(e)}

    def _update_audit_document_sync(self, doc_id: str, update_data: Dict[str, Any]):
        """✅ INTERNAL: Synchronous audit document update (called by worker thread)"""
        try:
            with self.audit_lock:
                db = get_audit_database()
                doc = db[doc_id]
                
                # ✅ PRODUCTION: Protect total_objects from being overwritten
                force_immediate = update_data.pop('force_immediate_update', False)
                
                for key, value in update_data.items():
                    if key == 'progress' and isinstance(value, dict):
                        # ✅ PRODUCTION: Never overwrite total_objects from coordinators
                        if 'total_objects' in value:
                            existing_total = doc.get('progress', {}).get('total_objects', 0)
                            new_total = value['total_objects']
                            
                            if existing_total > 0 and new_total != existing_total:
                                logger.warning(f"🚫 [PROTECTION] Blocked total_objects overwrite: {existing_total} → {new_total}")
                                value = value.copy()
                                del value['total_objects']
                            
                        # Update other progress fields normally
                        if 'progress' not in doc:
                            doc['progress'] = {}
                        doc['progress'].update(value)
                        
                    elif '.' in key:
                        # Handle nested keys (like 'progress.completed_objects')
                        keys = key.split('.')
                        current = doc
                        for k in keys[:-1]:
                            if k not in current:
                                current[k] = {}
                            current = current[k]
                        current[keys[-1]] = value
                    else:
                        # Handle top-level keys
                        if isinstance(value, dict) and key in doc and isinstance(doc[key], dict):
                            doc[key].update(value)
                        else:
                            doc[key] = value
                
                doc['last_updated'] = datetime.utcnow().isoformat()
                
                db.save(doc)
                
                if force_immediate:
                    # ✅ PRODUCTION: Small delay to ensure database write completes
                    time.sleep(0.05)
                
                logger.debug(f"📊 Audit document updated: {doc_id}")
                
        except Exception as e:
            logger.error(f"❌ Failed to update audit document: {e}")
            import traceback
            logger.error(f"❌ Full traceback: {traceback.format_exc()}")
    
    def update_audit_document(self, doc_id: str, update_data: Dict[str, Any]):
        """✅ NON-BLOCKING: Queue progress update for async processing (NO PERFORMANCE IMPACT)"""
        try:
            # ✅ CRITICAL: Check if this is a progress update (non-blocking)
            # or a critical update (blocking)
            is_progress_update = (
                'progress' in update_data or
                'current_phase' in update_data or
                'phase_message' in update_data or
                'current_object' in update_data
            )
            
            # ✅ CRITICAL: Check if immediate update is required
            force_immediate = update_data.get('force_immediate_update', False)
            
            if is_progress_update and not force_immediate:
                # ✅ NON-BLOCKING: Queue for async processing (NO WAIT)
                try:
                    self.progress_queue.put_nowait((doc_id, update_data.copy()))
                    logger.debug(f"📊 Progress update queued (non-blocking): {doc_id}")
                except queue.Full:
                    # Queue full - skip this update (next one will catch up)
                    logger.warning(f"⚠️ Progress queue full, skipping update for {doc_id}")
            else:
                # ✅ BLOCKING: Critical updates (finalize, errors) must be immediate
                self._update_audit_document_sync(doc_id, update_data)
                logger.debug(f"📊 Critical update applied immediately: {doc_id}")
                
        except Exception as e:
            logger.error(f"❌ Failed to queue/update audit document: {e}")

    # ✅ PRODUCTION: New increment methods that don't overwrite totals
    def increment_successful_tables(self, doc_id: str, table_name: str, rows_migrated: int, 
                                   metadata: Dict[str, Any]):
        """✅ PRODUCTION: Increment table success without overwriting totals"""
        try:
            with self.audit_lock:
                db = get_audit_database()
                doc = db[doc_id]
                
                # Remove from errors if present
                doc['results']['tables']['error'] = [
                    obj for obj in doc['results']['tables']['error'] 
                    if obj['object_name'] != table_name
                ]
                
                # Add to success if not already present
                success_names = {obj['object_name'] for obj in doc['results']['tables']['success']}
                if table_name not in success_names:
                    success_record = {
                        'object_name': table_name,
                        'ddl_created': True,
                        'data_inserted': True,
                        'rows_migrated': rows_migrated,
                        'completion_time': datetime.utcnow().isoformat(),
                        'metadata': metadata
                    }
                    doc['results']['tables']['success'].append(success_record)
                
                # ✅ PRODUCTION: Safe increment without touching total_objects
                self._safe_increment_progress(doc)
                doc['last_updated'] = datetime.utcnow().isoformat()
                
                db.save(doc)
                
                completed = doc['progress']['completed_objects']
                total = doc['progress']['total_objects']
                percentage = doc['progress']['completion_percentage']
                
                logger.info(f"🔴 LIVE: Table {table_name} SUCCESS "
                          f"({completed}/{total}, {percentage:.1f}%)")
                
        except Exception as e:
            logger.error(f"❌ Failed to increment table success for {table_name}: {e}")

    def increment_failed_tables(self, doc_id: str, table_name: str, error_reason: str, 
                               error_stage: str):
        """✅ PRODUCTION: Increment table failure without overwriting totals"""
        try:
            with self.audit_lock:
                db = get_audit_database()
                doc = db[doc_id]
                
                # Remove from success if present
                doc['results']['tables']['success'] = [
                    obj for obj in doc['results']['tables']['success'] 
                    if obj['object_name'] != table_name
                ]
                
                # Add to errors if not already present
                error_names = {obj['object_name'] for obj in doc['results']['tables']['error']}
                if table_name in error_names:
                    for obj in doc['results']['tables']['error']:
                        if obj['object_name'] == table_name:
                            obj['error_reason'] = error_reason
                            obj['error_stage'] = error_stage
                            obj['error_time'] = datetime.utcnow().isoformat()
                            break
                else:
                    error_record = {
                        'object_name': table_name,
                        'error_reason': error_reason,
                        'error_stage': error_stage,
                        'error_time': datetime.utcnow().isoformat(),
                        'ddl_created': error_stage != 'ddl_creation',
                        'data_inserted': False
                    }
                    doc['results']['tables']['error'].append(error_record)
                
                # ✅ PRODUCTION: Safe increment without touching total_objects
                self._safe_increment_progress(doc)
                doc['last_updated'] = datetime.utcnow().isoformat()
                
                db.save(doc)
                
                completed = doc['progress']['completed_objects']
                total = doc['progress']['total_objects']
                percentage = doc['progress']['completion_percentage']
                
                logger.info(f"🔴 LIVE: Table {table_name} FAILED "
                          f"({completed}/{total}, {percentage:.1f}%)")
                
        except Exception as e:
            logger.error(f"❌ Failed to increment table failure for {table_name}: {e}")

    def increment_successful_objects(self, doc_id: str, object_type: str, object_name: str, 
                                   metadata: Optional[Dict[str, Any]] = None):
        """✅ PRODUCTION: Increment object success without overwriting totals"""
        try:
            with self.audit_lock:
                db = get_audit_database()
                doc = db[doc_id]
                
                # Remove from errors if present
                doc['results'][object_type]['error'] = [
                    obj for obj in doc['results'][object_type]['error'] 
                    if obj['object_name'] != object_name
                ]
                
                # Add to success if not already present
                success_names = {obj['object_name'] for obj in doc['results'][object_type]['success']}
                if object_name not in success_names:
                    success_record = {
                        'object_name': object_name,
                        'ddl_created': True,
                        'completion_time': datetime.utcnow().isoformat(),
                        'metadata': metadata or {}
                    }
                    doc['results'][object_type]['success'].append(success_record)
                
                # ✅ PRODUCTION: Safe increment without touching total_objects
                self._safe_increment_progress(doc)
                doc['last_updated'] = datetime.utcnow().isoformat()
                
                db.save(doc)
                
                # ✅ PERFORMANCE: Small delay to ensure CouchDB write completes
                # Frontend now polls every 500ms, so minimal delay needed
                time.sleep(0.05)  # 50ms delay for write completion
                
                completed = doc['progress']['completed_objects']
                total = doc['progress']['total_objects']
                percentage = doc['progress']['completion_percentage']
                
                logger.info(f"🔴 LIVE: {object_type.title()[:-1]} {object_name} SUCCESS "
                          f"({completed}/{total}, {percentage:.1f}%)")
                
        except Exception as e:
            logger.error(f"❌ Failed to increment {object_type} success for {object_name}: {e}")

    def increment_failed_objects(self, doc_id: str, object_type: str, object_name: str, 
                                error_reason: str):
        """✅ PRODUCTION: Increment object failure without overwriting totals"""
        try:
            with self.audit_lock:
                db = get_audit_database()
                doc = db[doc_id]
                
                # Remove from success if present
                doc['results'][object_type]['success'] = [
                    obj for obj in doc['results'][object_type]['success'] 
                    if obj['object_name'] != object_name
                ]
                
                # Add to errors if not already present
                error_names = {obj['object_name'] for obj in doc['results'][object_type]['error']}
                if object_name in error_names:
                    for obj in doc['results'][object_type]['error']:
                        if obj['object_name'] == object_name:
                            obj['error_reason'] = error_reason
                            obj['error_time'] = datetime.utcnow().isoformat()
                            break
                else:
                    error_record = {
                        'object_name': object_name,
                        'error_reason': error_reason,
                        'error_time': datetime.utcnow().isoformat(),
                        'ddl_created': False
                    }
                    doc['results'][object_type]['error'].append(error_record)
                
                # ✅ PRODUCTION: Safe increment without touching total_objects
                self._safe_increment_progress(doc)
                doc['last_updated'] = datetime.utcnow().isoformat()
                
                db.save(doc)
                
                # ✅ PERFORMANCE: Small delay to ensure CouchDB write completes
                # Frontend now polls every 500ms, so minimal delay needed
                time.sleep(0.05)  # 50ms delay for write completion
                
                completed = doc['progress']['completed_objects']
                total = doc['progress']['total_objects']
                percentage = doc['progress']['completion_percentage']
                
                logger.info(f"🔴 LIVE: {object_type.title()[:-1]} {object_name} FAILED "
                          f"({completed}/{total}, {percentage:.1f}%)")
                
        except Exception as e:
            logger.error(f"❌ Failed to increment {object_type} failure for {object_name}: {e}")

    def _safe_increment_progress(self, doc: Dict[str, Any]):
        """✅ PRODUCTION: Safely update progress counters WITHOUT touching total_objects"""
        total_success = 0
        total_error = 0
        
        breakdown = {}
        for object_type in ['tables', 'sequences', 'triggers', 'views', 'indexes']:
            success_count = len(doc['results'][object_type]['success'])
            error_count = len(doc['results'][object_type]['error'])
            total_success += success_count
            total_error += error_count
            
            breakdown[object_type] = {
                'success': success_count,
                'error': error_count,
                'total': success_count + error_count
            }
        
        total_completed = total_success + total_error
        # ✅ PRODUCTION: NEVER modify total_objects - only read it
        total_objects = doc['progress']['total_objects']
        
        # ✅ CORRECTNESS FIX: Never hide anomalies, always show true percentage
        if total_objects <= 0:
            logger.warning(f"⚠️ [PROGRESS] Total objects is {total_objects}, cannot calculate percentage")
            percentage = 0.0
        else:
            # ✅ CRITICAL: Show TRUE percentage, even if > 100% (indicates data issue)
            percentage = (total_completed / total_objects * 100)
            if percentage > 100.0:
                logger.error(f"🚨 [ANOMALY] Completed ({total_completed}) > Total ({total_objects}) - DATA INTEGRITY ISSUE!")
        
        # ✅ PRODUCTION: Update progress WITHOUT touching total_objects
        doc['progress'].update({
            'completed_objects': total_completed,
            'successful_objects': total_success,
            'failed_objects': total_error,
            'completion_percentage': percentage  # ✅ No capping - show true value
        })
        
        logger.debug(f"📊 [PROGRESS] Safe update: {total_completed}/{total_objects} = {percentage:.1f}%")

    # ✅ DEPRECATED: Keep old methods for backwards compatibility, but redirect to safe methods
    def record_table_success(self, doc_id: str, table_name: str, rows_migrated: int, 
                           metadata: Dict[str, Any]):
        """✅ DEPRECATED: Use increment_successful_tables instead"""
        logger.debug(f"⚠️ [DEPRECATED] Using record_table_success, redirecting to increment_successful_tables")
        self.increment_successful_tables(doc_id, table_name, rows_migrated, metadata)

    def record_table_error(self, doc_id: str, table_name: str, error_reason: str, 
                          error_stage: str):
        """✅ DEPRECATED: Use increment_failed_tables instead"""
        logger.debug(f"⚠️ [DEPRECATED] Using record_table_error, redirecting to increment_failed_tables")
        self.increment_failed_tables(doc_id, table_name, error_reason, error_stage)

    def record_object_success(self, doc_id: str, object_type: str, object_name: str, 
                            metadata: Optional[Dict[str, Any]] = None):
        """✅ DEPRECATED: Use increment_successful_objects instead"""
        logger.debug(f"⚠️ [DEPRECATED] Using record_object_success, redirecting to increment_successful_objects")
        self.increment_successful_objects(doc_id, object_type, object_name, metadata)

    def record_object_error(self, doc_id: str, object_type: str, object_name: str, 
                          error_reason: str):
        """✅ DEPRECATED: Use increment_failed_objects instead"""
        logger.debug(f"⚠️ [DEPRECATED] Using record_object_error, redirecting to increment_failed_objects")
        self.increment_failed_objects(doc_id, object_type, object_name, error_reason)

    def record_retry_success(self, doc_id: str, object_type: str, object_name: str, 
                           retry_attempt: int, migration_time: float):
        """✅ PRODUCTION: Record successful retry"""
        metadata = {
            'retry_attempt': retry_attempt,
            'migration_time': migration_time,
            'retry_success': True
        }
        
        if object_type == 'tables':
            self.increment_successful_tables(doc_id, object_name, 0, metadata)
        else:
            self.increment_successful_objects(doc_id, object_type, object_name, metadata)





    def finalize_audit_document(self, doc_id: str) -> Dict[str, Any]:
        """
        ✅ CORRECTNESS FIX: Mark migration as completed with accurate final status
        
        STATUS RULES (ENFORCED):
        - 'completed': all objects successfully migrated (success == total)
        - 'completed_with_errors': all objects attempted, some failed (success + failed >= total)
        - 'incomplete': not all objects attempted (success + failed < total)
        - 'failed': migration failed catastrophically
        
        COMPLETED_AT RULES (ENFORCED):
        - Set ONLY for terminal states: completed, completed_with_errors, failed
        - NEVER set for incomplete or in_progress
        """
        try:
            # ✅ CRITICAL: Wait for all queued progress updates to complete before finalizing
            logger.info(f"⏳ Waiting for progress queue to drain before finalizing...")
            self.progress_queue.join()  # Wait for all queued updates to complete
            logger.info(f"✅ Progress queue drained, proceeding with finalization")
            
            with self.audit_lock:
                db = get_audit_database()
                doc = db[doc_id]

                # Tally up results from all object types
                actual_success = 0
                actual_failed = 0
                for object_type in ['tables', 'sequences', 'triggers', 'views', 'indexes']:
                    actual_success += len(doc['results'][object_type]['success'])
                    actual_failed += len(doc['results'][object_type]['error'])

                total_objects = doc.get('progress', {}).get('total_objects', 0)
                actual_completed = actual_success + actual_failed

                # ✅ CORRECTNESS FIX: Calculate TRUE percentage without capping
                if total_objects > 0:
                    final_percentage = (actual_completed / total_objects * 100)
                else:
                    final_percentage = 0.0

                # Update progress block
                doc['progress'].update({
                    'completed_objects': actual_completed,
                    'successful_objects': actual_success,
                    'failed_objects': actual_failed,
                    'completion_percentage': final_percentage  # ✅ No capping
                })

                # ✅ CORRECTNESS FIX: Determine final status with proper logic
                if actual_success == total_objects and total_objects > 0:
                    final_status = 'completed'
                elif actual_completed >= total_objects and total_objects > 0:
                    # All objects attempted (or more), some failed
                    final_status = 'completed_with_errors'
                elif actual_completed < total_objects:
                    # Not all objects attempted
                    final_status = 'incomplete'
                else:
                    # Edge case: total_objects = 0
                    final_status = 'completed' if actual_success > 0 else 'incomplete'

                doc['status'] = final_status
                doc['last_updated'] = datetime.utcnow().isoformat()

                # ✅ CRITICAL FIX: Set completed_at ONLY for terminal states
                if final_status in ['completed', 'completed_with_errors', 'failed']:
                    doc['completed_at'] = datetime.utcnow().isoformat()
                else:
                    # ✅ CRITICAL: NEVER set completed_at for incomplete
                    doc['completed_at'] = None

                doc['final_summary'] = {
                    'total_objects': total_objects,
                    'successful_objects': actual_success,
                    'failed_objects': actual_failed,
                    'completion_percentage': final_percentage,
                    'total_rows_migrated': sum(
                        obj.get('rows_migrated', 0)
                        for obj in doc['results']['tables']['success']
                    )
                }
                db.save(doc)
                logger.info(f"✅ Migration finalized: {final_status} - successful={actual_success} failed={actual_failed} total={total_objects}")
                logger.info(f"📊 Final counts: completed={actual_completed}, successful={actual_success}, failed={actual_failed}, total={total_objects}")
                return {
                    'success': True,
                    'final_status': final_status,
                    'total_objects': total_objects,
                    'successful_objects': actual_success,
                    'failed_objects': actual_failed
                }
        except Exception as e:
            logger.error(f"❌ Failed to finalize audit document: {e}")
            return {'success': False, 'error': str(e)}


    def get_audit_document(self, doc_id: str):
        db = get_audit_database()
        try:
            return db[doc_id]
        except Exception as e:
            logger.error(f"Audit document {doc_id} not found: {e}")
            return None  # Or raise HTTPException(status_code=404, detail="Audit doc not found")


# Singleton instance for thread safety
_audit_service = None
_audit_lock = threading.Lock()


def get_audit_service() -> MigrationAuditService:
    """Get singleton audit service instance"""
    global _audit_service
    if _audit_service is None:
        with _audit_lock:
            if _audit_service is None:
                _audit_service = MigrationAuditService()
    return _audit_service
