# services/db2_services/data_loader.py
"""
✅ ABSOLUTE ZERO: High-Performance DB2 Data Loader with Connection Pooling
Uses centralized DB2ConnectionPool for maximum performance:
- 32 reusable connections (no TCP overhead)
- Thread-safe SSL handling
- Automatic credential management
- Zero connection leaks
"""

import ibm_db
import logging
import threading
import time
from typing import List, Dict, Any, Optional, Iterator
from queue import Queue, Empty

logger = logging.getLogger(__name__)

# 🚀 PERFORMANCE TUNING SETTINGS
DEFAULT_BATCH_SIZE = 10000  
MAX_PARALLEL_WORKERS = 16

def normalize_column_names(columns: List[str], source_columns: List[str]) -> List[str]:
    """Match column names to DDL case"""
    normalized = []
    source_lower = {col.lower(): col for col in source_columns}
    for col in columns:
        col_lower = col.lower()
        if col_lower in source_lower:
            normalized.append(source_lower[col_lower])
        else:
            normalized.append(col)
    return normalized

def validate_date_value(value: Any, column_name: str) -> Optional[str]:
    """Fast date validation"""
    if value is None: return None
    if isinstance(value, str):
        if len(value) >= 10 and value[4] == '-' and value[7] == '-':
             return value.replace('T', ' ')
        try:
            return str(value).split('.')[0].replace('T', ' ')
        except:
            return None
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value).split('.')[0]

def prepare_db2_value_fast(value: Any, is_date: bool = False, is_lob: bool = False) -> Any:
    """
    🚀 PRODUCTION FIX: Handles binary data and string clean-up to prevent CLI0102E errors.
    """
    if value is None:
        return None
        
    # 1. Handle LOBs
    if is_lob:
        if isinstance(value, str):
            return value[:10485760]
        if isinstance(value, bytes):
            return value[:104857600]
        return str(value)

    # 2. ✅ BINARY FIX (CLI0102E): Pass bytes directly for BIT DATA columns
    if isinstance(value, bytes):
        # Specific fix for MSSQL Timestamp bytes -> DB2 BigInt conversion
        if len(value) == 8:
            try:
                return int.from_bytes(value, byteorder='big')
            except:
                return value
        return value 

    # 3. Fast path for primitives
    if isinstance(value, (int, float)):
        return value

    # 4. Handle Dates
    if is_date:
        return validate_date_value(value, "")
    
    # 5. ✅ STRING CLEANUP: Remove null terminators which crash DB2 CLI
    if isinstance(value, str):
        val_str = value.replace('\x00', '')
        return val_str[:32000]

    return str(value)[:32000]

def insert_batch_db2_enhanced(creds: dict, table_name: str, columns: List[str], rows: List[Dict[str, Any]], 
                             date_columns: Optional[set] = None, lob_columns: Optional[dict] = None, 
                             lob_processor = None, retries: int = 2) -> Dict[str, Any]:
    """
    ✅ ABSOLUTE ZERO: High-performance batch insert using connection pool.
    Uses ibm_db.execute_many + ROWSTAMP DEFAULT keyword injection.
    
    Performance: Reuses pooled connections to eliminate TCP/SSL overhead.
    """
    if not rows:
        return {'successful_inserts': 0, 'failed_inserts': 0, 'success_rate': 100.0}
    
    total_rows = len(rows)
    date_columns = date_columns or set()
    lob_columns = lob_columns or {}
    conn = None
    stmt = None
    
    try:
        # ✅ CENTRALIZED: Get connection from global pool (32 connections, thread-safe)
        from connections.db2_connection import get_pooled_connection
        conn = get_pooled_connection(creds, timeout=10)
        ibm_db.autocommit(conn, ibm_db.SQL_AUTOCOMMIT_OFF)

        # --- 1. Column Preparation with ROWSTAMP Special Handling ---
        valid_columns = []
        rowstamp_pos = None
        
        for col in columns:
            if col and isinstance(col, str) and col.strip():
                if col.strip().lower() == 'rowstamp':
                    rowstamp_pos = len(valid_columns)
                valid_columns.append(col)

        # 🚀 PRODUCTION FIX: Use DEFAULT keyword for ROWSTAMP in the SQL string
        sql_cols = [c.upper() for c in valid_columns]
        placeholders = ["DEFAULT" if i == rowstamp_pos else "?" for i in range(len(valid_columns))]
        insert_sql = f"INSERT INTO {table_name} ({', '.join(sql_cols)}) VALUES ({', '.join(placeholders)})"
        
        stmt = ibm_db.prepare(conn, insert_sql)
        if not stmt:
            raise Exception(f"Prepare failed: {ibm_db.conn_errormsg(conn)}")

        # --- 2. Data Transformation (Excluding ROWSTAMP from parameters) ---
        params_batch = []
        col_is_date = [col in date_columns for col in valid_columns]
        col_is_lob = [col in lob_columns for col in valid_columns]
        
        if lob_processor and lob_columns:
            rows = lob_processor.process_lob_batch(rows, lob_columns)

        for row in rows:
            row_values = []
            for i, col in enumerate(valid_columns):
                if i == rowstamp_pos:
                    continue # The SQL handles this with 'DEFAULT'
                val = row[i] if isinstance(row, (list, tuple)) else row.get(col)
                row_values.append(prepare_db2_value_fast(val, col_is_date[i], col_is_lob[i]))
            params_batch.append(tuple(row_values))

        # --- 3. BULK EXECUTION ---
        try:
            result = ibm_db.execute_many(stmt, tuple(params_batch))
            if result is False:
                raise Exception(f"Bulk execute failed: {ibm_db.stmt_errormsg(stmt)}")
            ibm_db.commit(conn)
            return {'successful_inserts': total_rows, 'failed_inserts': 0, 'success_rate': 100.0}

        except Exception as bulk_error:
            logger.warning(f"⚠️ Bulk insert failed for {table_name}, falling back: {bulk_error}")
            ibm_db.rollback(conn)
            
            # --- 4. FALLBACK: Fix HY010 by re-preparing statement ---
            successful, failed = 0, 0
            ibm_db.free_stmt(stmt) # Essential cleanup
            stmt = ibm_db.prepare(conn, insert_sql)
            
            for row_tuple in params_batch:
                try:
                    if ibm_db.execute(stmt, row_tuple):
                        successful += 1
                    else:
                        failed += 1
                except:
                    failed += 1
            
            ibm_db.commit(conn)
            return {
                'successful_inserts': successful, 'failed_inserts': failed,
                'success_rate': (successful/total_rows)*100 if total_rows > 0 else 0
            }

    except Exception as e:
        logger.error(f"❌ Critical batch insert error: {e}")
        if conn: 
            try:
                ibm_db.rollback(conn)
            except:
                pass
        return {'successful_inserts': 0, 'failed_inserts': total_rows, 'success_rate': 0.0}
    finally:
        if stmt: 
            try:
                ibm_db.free_stmt(stmt)
            except:
                pass
        if conn:
            # ✅ CENTRALIZED: Return connection to pool (not close!)
            from connections.db2_connection import return_pooled_connection
            return_pooled_connection(conn, creds)

def insert_batch_db2(creds: dict, table_name: str, columns: List[str], rows: List[Dict[str, Any]], 
                     date_columns: Optional[set] = None, lob_columns: Optional[dict] = None, 
                     lob_processor = None, retries: int = 2) -> Dict[str, Any]:
    """Wrapper for backward compatibility"""
    return insert_batch_db2_enhanced(creds, table_name, columns, rows, date_columns, lob_columns, lob_processor, retries)

def load_small_dataset_direct(creds: dict, table_name: str, columns: List[str],
                            data_list: List, date_columns: Optional[set] = None,
                            lob_columns: Optional[dict] = None, lob_processor = None) -> Dict[str, Any]:
    """
    ✅ ABSOLUTE ZERO: Load small dataset directly using connection pool.
    """
    start_time = time.time()
    result = insert_batch_db2_enhanced(creds, table_name, columns, data_list, date_columns, lob_columns, lob_processor, retries=1)
    elapsed = time.time() - start_time
    return {
        'total_loaded': result['successful_inserts'], 'total_failed': result['failed_inserts'],
        'success_rate': result['success_rate'], 'elapsed_time': elapsed,
        'throughput': result['successful_inserts'] / elapsed if elapsed > 0 else 0, 'mode': 'direct_bulk'
    }

def load_large_dataset_streaming(creds: dict, table_name: str, columns: List[str], 
                               data_stream: Iterator, batch_size: int = DEFAULT_BATCH_SIZE, 
                               date_columns: Optional[set] = None, lob_columns: Optional[dict] = None,
                               lob_processor = None, max_workers: int = MAX_PARALLEL_WORKERS) -> Dict[str, Any]:
    """
    ✅ ABSOLUTE ZERO: High-performance streaming load with connection pool.
    Uses producer-consumer pattern with pooled connections for maximum throughput.
    """
    batch_queue = Queue(maxsize=8) 
    results_queue = Queue()
    start_time = time.time()
    
    def producer():
        current_batch = []
        try:
            for row in data_stream:
                current_batch.append(row)
                if len(current_batch) >= batch_size:
                    batch_queue.put(current_batch)
                    current_batch = []
            if current_batch: batch_queue.put(current_batch)
        finally:
            for _ in range(max_workers): batch_queue.put(None)
    
    def consumer():
        s, f = 0, 0
        while True:
            batch = batch_queue.get()
            if batch is None: break
            res = insert_batch_db2_enhanced(creds, table_name, columns, batch, date_columns, lob_columns, lob_processor)
            s += res['successful_inserts']
            f += res['failed_inserts']
        results_queue.put((s, f))

    threading.Thread(target=producer).start()
    threads = [threading.Thread(target=consumer) for _ in range(max_workers)]
    for t in threads: t.start()
    for t in threads: t.join()
    
    total_s, total_f = 0, 0
    while not results_queue.empty():
        ts, tf = results_queue.get()
        total_s += ts
        total_f += tf
        
    elapsed = time.time() - start_time
    return {
        'total_loaded': total_s, 'total_failed': total_f,
        'success_rate': (total_s / (total_s + total_f) * 100) if (total_s + total_f) > 0 else 100,
        'elapsed_time': elapsed, 'throughput': total_s / elapsed if elapsed > 0 else 0, 'streaming': True
    }

def load_table_data_streaming(creds: dict, table_name: str, columns: List[str], 
                            data_stream: Iterator, batch_size: int = DEFAULT_BATCH_SIZE, 
                            date_columns: Optional[set] = None, lob_columns: Optional[dict] = None,
                            lob_processor = None, max_workers: int = MAX_PARALLEL_WORKERS) -> Dict[str, Any]:
    """
    ✅ ABSOLUTE ZERO: Stream table data using connection pool.
    """
    try:
        first = next(data_stream)
        import itertools
        data_stream = itertools.chain([first], data_stream)
        return load_large_dataset_streaming(creds, table_name, columns, data_stream, batch_size, date_columns, lob_columns, lob_processor, max_workers)
    except StopIteration:
        return {'total_loaded': 0, 'success_rate': 100.0}

def load_table_data(creds: dict, table_name: str, columns: List[str], data_iterable, 
                   batch_size: int = DEFAULT_BATCH_SIZE, date_columns: Optional[set] = None,
                   lob_columns: Optional[dict] = None, lob_processor = None, 
                   use_parallel: bool = True, max_workers: int = MAX_PARALLEL_WORKERS):
    """
    ✅ ABSOLUTE ZERO: Main entry point for table data loading using connection pool.
    """
    return load_table_data_streaming(creds, table_name, columns, data_iterable, batch_size, date_columns, lob_columns, lob_processor, max_workers)

# Made with Bob
