# # services/db2_services/high_performance_data_loader.py

# import ibm_db
# import logging
# import threading
# import time
# from typing import List, Dict, Any
# import queue

# logger = logging.getLogger(__name__)

# # ✅ PRODUCTION-SAFE SETTINGS
# DEFAULT_BATCH_SIZE = 5000
# MAX_CONNECTION_POOL_SIZE = 15
# CONNECTION_TIMEOUT = 300

# class DB2ConnectionPool:
#     """
#     ✅ BULLETPROOF: Thread-safe DB2 connection pool for high-performance operations
#     """
    
#     def __init__(self, credentials: dict, pool_size: int = MAX_CONNECTION_POOL_SIZE):
#         self.credentials = credentials
#         self.pool_size = min(pool_size, MAX_CONNECTION_POOL_SIZE)
#         self.connections = queue.Queue(maxsize=self.pool_size)
#         self.lock = threading.Lock()
#         self.created_connections = 0
        
#         # Pre-create initial connections
#         self._initialize_pool()
    
#     def _initialize_pool(self):
#         """Create initial DB2 connections."""
#         initial_connections = min(3, self.pool_size)
        
#         for i in range(initial_connections):
#             try:
#                 conn = self._create_connection()
#                 self.connections.put(conn, block=False)
#                 self.created_connections += 1
#                 logger.debug(f"Created HP DB2 connection {i+1}/{initial_connections}")
#             except Exception as e:
#                 logger.warning(f"Failed to create initial HP connection {i+1}: {e}")
    
#     def _create_connection(self):
#         """
#         ✅ ENHANCED: Create optimized DB2 connection with multiple patterns
#         """
#         conn_str = (
#             f"DATABASE={self.credentials['database']};"
#             f"HOSTNAME={self.credentials['host']};"
#             f"PORT={self.credentials['port']};"
#             f"PROTOCOL=TCPIP;"
#             f"UID={self.credentials['username']};"
#             f"PWD={self.credentials['password']};"
#             f"CONNECTTIMEOUT={CONNECTION_TIMEOUT};"
#         )
        
#         if self.credentials.get('security'):
# ✅ ABSOLUTE ZERO: Legacy manual connection code removed
# Now uses get_pooled_connection() from centralized DB2ConnectionPool
        
#         conn = None
#         for i, connect_func in enumerate(connection_patterns, 1):
#             try:
#                 conn = connect_func()
#                 logger.debug(f"✅ HP DB2 connection successful using pattern {i}")
#                 break
#             except Exception as e:
#                 logger.debug(f"HP connection pattern {i} failed: {e}")
#                 if i == len(connection_patterns):
#                     raise Exception(f"All HP DB2 connection patterns failed. Last error: {e}")
#                 continue
        
#         if not conn:
#             raise Exception("Failed to establish HP DB2 connection")
        
#         # ✅ OPTIMIZATION: Set connection options for bulk operations
#         try:
#             ibm_db.set_option(conn, {
#                 ibm_db.SQL_ATTR_AUTOCOMMIT: ibm_db.SQL_AUTOCOMMIT_ON
#             })
#         except Exception as e:
#             logger.warning(f"Failed to set HP connection options: {e}")
        
#         return conn
        
#     def get_connection(self, timeout: int = 30):
#         """Get connection from pool with timeout."""
#         try:
#             return self.connections.get(timeout=timeout)
#         except queue.Empty:
#             with self.lock:
#                 if self.created_connections < self.pool_size:
#                     try:
#                         conn = self._create_connection()
#                         self.created_connections += 1
#                         return conn
#                     except Exception as e:
#                         logger.error(f"Failed to create new HP DB2 connection: {e}")
#                         raise
#                 else:
#                     raise Exception("HP DB2 connection pool exhausted")
    
#     def return_connection(self, conn):
#         """Return connection to pool."""
#         try:
#             if ibm_db.active(conn):
#                 self.connections.put(conn, block=False)
#             else:
#                 with self.lock:
#                     self.created_connections -= 1
#         except queue.Full:
#             try:
#                 ibm_db.close(conn)
#                 with self.lock:
#                     self.created_connections -= 1
#             except:
#                 pass
    
#     def close_all(self):
#         """Close all connections."""
#         while not self.connections.empty():
#             try:
#                 conn = self.connections.get_nowait()
#                 ibm_db.close(conn)
#             except (queue.Empty, Exception):
#                 break

# class HighPerformanceDB2Loader:
#     """
#     ✅ BULLETPROOF: High-performance DB2 loader with proper date handling and connection pooling
#     """
    
#     def __init__(self, credentials: dict, pool_size: int = MAX_CONNECTION_POOL_SIZE):
#         self.credentials = credentials
#         self.connection_pool = DB2ConnectionPool(credentials, pool_size)
#         self.stats_lock = threading.Lock()
#         self.stats = {
#             "total_rows_inserted": 0,
#             "total_batches_processed": 0,
#             "total_errors": 0,
#             "start_time": time.time()
#         }
    
#     def _prepare_row_values(self, row: Dict[str, Any], columns: List[str], date_columns: set = None) -> tuple:
#         """
#         ✅ ENHANCED: Prepare row values with proper date handling and sanitization
#         """
#         values = []
#         date_columns = date_columns or set()
        
#         # Import sanitization functions
#         from services.db2_services.data_sanitizer import sanitize_value_for_db2
        
#         for col in columns:
#             raw_val = row.get(col)
            
#             # ✅ CRITICAL: Special handling for date columns
#             if col in date_columns:
#                 from services.db2_services.data_loader import validate_and_fix_date_value
#                 sanitized_val = validate_and_fix_date_value(raw_val, col)
#             else:
#                 sanitized_val = sanitize_value_for_db2(raw_val, col)
            
#             # ✅ TYPE HANDLING: Prepare for DB2 insertion
#             if sanitized_val is None:
#                 values.append(None)
#             elif isinstance(sanitized_val, (bytes, bytearray)):
#                 values.append(sanitized_val)
#             elif isinstance(sanitized_val, str):
#                 # Handle long text fields
#                 if len(sanitized_val.encode('utf-8')) > 32672:  # DB2 VARCHAR limit
#                     values.append(sanitized_val[:32672])
#                 else:
#                     values.append(sanitized_val)
#             elif isinstance(sanitized_val, (int, float)):
#                 values.append(sanitized_val)
#             elif isinstance(sanitized_val, bool):
#                 values.append(1 if sanitized_val else 0)
#             else:
#                 values.append(str(sanitized_val))
        
#         return tuple(values)
    
#     def insert_batch_optimized(self, table_name: str, columns: List[str], 
#                               rows: List[Dict[str, Any]], date_columns: set = None, retries: int = 3) -> Dict[str, Any]:
#         """
#         ✅ BULLETPROOF: Optimized batch insert with comprehensive error handling and date support
#         """
#         if not rows:
#             return {'successful_rows': 0, 'failed_rows': 0, 'success_rate': 100.0}
        
#         conn = None
#         stmt = None
#         date_columns = date_columns or set()
#         total_rows = len(rows)
        
#         for attempt in range(retries):
#             try:
#                 conn = self.connection_pool.get_connection()
                
#                 # Prepare optimized INSERT statement
#                 col_names_str = ", ".join([f'"{col}"' for col in columns])
#                 placeholders = ", ".join(["?" for _ in columns])
#                 insert_sql = f"INSERT INTO {table_name} ({col_names_str}) VALUES ({placeholders})"
                
#                 stmt = ibm_db.prepare(conn, insert_sql)
#                 if not stmt:
#                     raise Exception(f"Failed to prepare HP statement: {ibm_db.conn_errormsg(conn)}")
                
#                 # ✅ BATCH EXECUTION: Process all rows with proper error handling
#                 successful_rows = 0
#                 failed_rows = 0
                
#                 for row_idx, row in enumerate(rows):
#                     try:
#                         values = self._prepare_row_values(row, columns, date_columns)
                        
#                         if ibm_db.execute(stmt, values):
#                             successful_rows += 1
#                         else:
#                             error_msg = ibm_db.stmt_errormsg(stmt)
#                             if failed_rows < 5:  # Log first few failures
#                                 logger.warning(f"HP Row {row_idx} failed: {error_msg}")
#                             failed_rows += 1
                    
#                     except Exception as row_error:
#                         if failed_rows < 5:
#                             logger.warning(f"HP Row {row_idx} processing error: {row_error}")
#                         failed_rows += 1
#                         continue
                
#                 # Update statistics
#                 with self.stats_lock:
#                     self.stats["total_rows_inserted"] += successful_rows
#                     self.stats["total_batches_processed"] += 1
#                     if failed_rows > 0:
#                         self.stats["total_errors"] += failed_rows
                
#                 # Calculate success rate
#                 success_rate = (successful_rows / total_rows) * 100 if total_rows > 0 else 0
                
#                 result = {
#                     'successful_rows': successful_rows,
#                     'failed_rows': failed_rows,
#                     'success_rate': success_rate
#                 }
                
#                 # Success threshold: 95% of rows inserted
#                 if success_rate >= 95.0:
#                     if attempt > 0:
#                         logger.info(f"✅ HP batch successful on attempt {attempt + 1}: {successful_rows}/{total_rows} rows ({success_rate:.1f}%)")
#                     return result
#                 else:
#                     if attempt < retries - 1:
#                         logger.warning(f"⚠️ HP success rate {success_rate:.1f}% below 95%, retrying...")
#                         time.sleep(1)
#                         continue
#                     else:
#                         logger.error(f"❌ HP final attempt: {success_rate:.1f}% success rate")
#                         return result
                
#             except Exception as e:
#                 with self.stats_lock:
#                     self.stats["total_errors"] += 1
                
#                 logger.error(f"HP batch insert attempt {attempt + 1} failed: {e}")
                
#                 if attempt < retries - 1:
#                     time.sleep(2 ** attempt)  # Exponential backoff
#                     continue
#                 else:
#                     return {
#                         'successful_rows': 0,
#                         'failed_rows': total_rows,
#                         'success_rate': 0.0,
#                         'error': str(e)
#                     }
            
#             finally:
#                 if stmt:
#                     try:
#                         ibm_db.free_stmt(stmt)
#                     except:
#                         pass
                
#                 if conn:
#                     self.connection_pool.return_connection(conn)
        
#         return {
#             'successful_rows': 0,
#             'failed_rows': total_rows,
#             'success_rate': 0.0
#         }
    
#     def get_statistics(self) -> Dict[str, Any]:
#         """Get comprehensive loader performance statistics."""
#         with self.stats_lock:
#             stats = self.stats.copy()
            
#         # Add calculated metrics
#         elapsed_time = time.time() - stats['start_time']
#         stats['elapsed_time_seconds'] = elapsed_time
#         stats['rows_per_second'] = stats['total_rows_inserted'] / elapsed_time if elapsed_time > 0 else 0
        
#         return stats
    
#     def close(self):
#         """Cleanup resources."""
#         try:
#             self.connection_pool.close_all()
#             logger.debug("✅ HP loader resources cleaned up")
#         except Exception as e:
#             logger.warning(f"Error cleaning up HP loader: {e}")

# # ✅ SINGLETON MANAGEMENT: One loader per credential set
# _hp_loaders: Dict[str, HighPerformanceDB2Loader] = {}
# _hp_loaders_lock = threading.Lock()

# def get_hp_loader(credentials: dict, pool_size: int = MAX_CONNECTION_POOL_SIZE) -> HighPerformanceDB2Loader:
#     """Get or create high-performance loader instance."""
#     cred_key = f"{credentials['host']}:{credentials['port']}:{credentials['database']}:{credentials['username']}"
    
#     with _hp_loaders_lock:
#         if cred_key not in _hp_loaders:
#             _hp_loaders[cred_key] = HighPerformanceDB2Loader(credentials, pool_size)
#             logger.info(f"✅ Created HP DB2 loader: {cred_key}")
        
#         return _hp_loaders[cred_key]

# def insert_batch_db2_high_performance(credentials: dict, table_name: str, columns: List[str], 
#                                      rows: List[Dict[str, Any]], date_columns: set = None, retries: int = 3) -> Dict[str, Any]:
#     """
#     ✅ DROP-IN REPLACEMENT: High-performance batch insert with date support
    
#     Args:
#         credentials: DB2 connection credentials
#         table_name: Full table name (schema.table)
#         columns: Column names
#         rows: Row data
#         date_columns: Set of date column names
#         retries: Retry attempts
        
#     Returns:
#         Dict with successful_rows, failed_rows, success_rate
#     """
#     if not rows:
#         return {'successful_rows': 0, 'failed_rows': 0, 'success_rate': 100.0}
    
#     try:
#         loader = get_hp_loader(credentials)
#         result = loader.insert_batch_optimized(table_name, columns, rows, date_columns, retries)
        
#         if result['success_rate'] >= 95.0:
#             logger.debug(f"✅ HP batch insert: {result['successful_rows']}/{len(rows)} rows to {table_name}")
#         else:
#             logger.warning(f"⚠️ HP batch insert partial success: {result['success_rate']:.1f}% for {table_name}")
        
#         return result
            
#     except Exception as e:
#         logger.error(f"❌ HP batch insert error: {e}")
        
#         # ✅ FALLBACK: Use standard loader
#         try:
#             from services.db2_services.data_loader import insert_batch_db2
#             logger.info("🔄 Falling back to standard data loader")
            
#             fallback_result = insert_batch_db2(credentials, table_name, columns, rows, date_columns, retries)
#             return {
#                 'successful_rows': fallback_result.get('successful_inserts', 0),
#                 'failed_rows': fallback_result.get('failed_inserts', len(rows)),
#                 'success_rate': fallback_result.get('success_rate', 0.0),
#                 'fallback_used': True
#             }
#         except Exception as fallback_error:
#             logger.error(f"❌ Standard loader also failed: {fallback_error}")
#             return {
#                 'successful_rows': 0,
#                 'failed_rows': len(rows),
#                 'success_rate': 0.0,
#                 'error': str(fallback_error)
#             }

# def load_table_data_hp(credentials: dict, table_name: str, columns: List[str], data_iterable, 
#                        batch_size: int = DEFAULT_BATCH_SIZE, date_columns: set = None):
#     """
#     ✅ HIGH-PERFORMANCE: Table data loading with connection pooling and optimized batching
#     """
#     batch = []
#     total_loaded = 0
#     total_failed = 0
#     batch_count = 0
#     date_columns = date_columns or set()
    
#     logger.info(f"🚀 Starting HP data load for {table_name}")
#     logger.info(f"📊 HP Batch size: {batch_size:,}, Date columns: {len(date_columns)}")
    
#     start_time = time.time()
    
#     for row in data_iterable:
#         batch.append(row)
#         if len(batch) >= batch_size:
#             try:
#                 batch_count += 1
#                 result = insert_batch_db2_high_performance(credentials, table_name, columns, batch, date_columns)
                
#                 total_loaded += result['successful_rows']
#                 total_failed += result['failed_rows']
                
#                 elapsed = time.time() - start_time
#                 rows_per_sec = total_loaded / elapsed if elapsed > 0 else 0
                
#                 logger.info(f"✅ HP Batch {batch_count}: {result['successful_rows']:,}/{len(batch):,} rows loaded "
#                           f"({result['success_rate']:.1f}% success) - Total: {total_loaded:,} ({rows_per_sec:.0f} rows/sec)")
                
#             except Exception as e:
#                 logger.error(f"❌ HP Batch {batch_count} failed for {table_name}: {e}")
#                 total_failed += len(batch)
#                 raise
#             finally:
#                 batch.clear()

#     # Handle final batch
#     if batch:
#         try:
#             batch_count += 1
#             result = insert_batch_db2_high_performance(credentials, table_name, columns, batch, date_columns)
            
#             total_loaded += result['successful_rows']
#             total_failed += result['failed_rows']
            
#             logger.info(f"✅ HP Final batch {batch_count}: {result['successful_rows']:,}/{len(batch):,} rows loaded "
#                       f"({result['success_rate']:.1f}% success)")
            
#         except Exception as e:
#             logger.error(f"❌ HP Final batch failed for {table_name}: {e}")
#             total_failed += len(batch)
#             raise
    
#     elapsed_time = time.time() - start_time
#     overall_success_rate = (total_loaded / (total_loaded + total_failed)) * 100 if (total_loaded + total_failed) > 0 else 0
#     rows_per_sec = total_loaded / elapsed_time if elapsed_time > 0 else 0
    
#     logger.info(f"🏆 HP Data loading completed for {table_name}: {total_loaded:,} successful, {total_failed:,} failed "
#                f"({overall_success_rate:.1f}% success rate, {rows_per_sec:.0f} rows/sec)")
    
#     return {
#         'total_loaded': total_loaded,
#         'total_failed': total_failed,
#         'success_rate': overall_success_rate,
#         'batches_processed': batch_count,
#         'elapsed_time': elapsed_time,
#         'rows_per_second': rows_per_sec
#     }

# def get_hp_statistics(credentials: dict) -> Dict[str, Any]:
#     """Get statistics for high-performance loader."""
#     try:
#         loader = get_hp_loader(credentials)
#         return loader.get_statistics()
#     except Exception as e:
#         logger.error(f"Error getting HP statistics: {e}")
#         return {}

# def cleanup_hp_loaders():
#     """Cleanup function for application shutdown."""
#     with _hp_loaders_lock:
#         for cred_key, loader in _hp_loaders.items():
#             try:
#                 loader.close()
#                 logger.debug(f"✅ Closed HP loader: {cred_key}")
#             except Exception as e:
#                 logger.warning(f"Error closing HP loader {cred_key}: {e}")
        
#         _hp_loaders.clear()
#         logger.info("✅ All HP loaders cleaned up")

# # ✅ AUTOMATIC CLEANUP
# import atexit
# atexit.register(cleanup_hp_loaders)
