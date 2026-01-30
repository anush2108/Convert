# services/db2_services/lob_processor.py

import logging
import threading
import time
import re
from typing import Any, Optional, Dict, List

logger = logging.getLogger(__name__)


class LOBProcessor:
    """
    ✅ ENHANCED: LOB processor with proper empty state preservation
    """
    def __init__(self, db2_creds: dict = None, max_workers: int = 3):
        self.max_workers = max_workers
        self.chunk_size = 64 * 1024  # 64KB chunks for optimal performance
        self.max_lob_size = 100 * 1024 * 1024  # 100MB limit
        self.lock = threading.Lock()
        self.stats = {
            'total_lobs_processed': 0,
            'total_bytes_processed': 0,
            'failed_lobs': 0,
            'processing_time': 0,
            'truncated_lobs': 0
        }
        
        logger.info(f"✅ LOB processor initialized (integrated mode, max size: {self.max_lob_size//1024//1024}MB)")
    
    def process_clob_value(self, value: Any, column_name: str) -> Optional[str]:
        """✅ FIXED: Process CLOB/TEXT values with proper empty state preservation"""
        if value is None:
            logger.debug(f"✅ [CLOB PROC] {column_name}: TRUE_NULL → NULL")
            return None
        
        start_time = time.time()
        
        try:
            text_content = None
            
            # ✅ ENHANCED: Handle different input types properly
            if isinstance(value, bytes):
                if len(value) == 0:
                    logger.debug(f"✅ [CLOB PROC] {column_name}: Empty bytes → Empty String")
                    return ""  # ✅ PRESERVE empty as empty string
                else:
                    text_content = value.decode('utf-8', errors='replace')
                    logger.debug(f"✅ [CLOB PROC] {column_name}: Decoded bytes ({len(text_content)} chars)")
            elif isinstance(value, str):
                if len(value) == 0:
                    logger.debug(f"✅ [CLOB PROC] {column_name}: Empty string → Empty String")
                    return ""  # ✅ PRESERVE empty as empty string
                else:
                    text_content = value
                    logger.debug(f"✅ [CLOB PROC] {column_name}: Direct string ({len(text_content)} chars)")
            elif hasattr(value, 'read'):
                # ✅ This should already be handled by Oracle export, but keep as fallback
                try:
                    read_content = value.read()
                    if read_content is None:
                        logger.debug(f"✅ [CLOB PROC] {column_name}: LOB read None → NULL")
                        return None
                    elif len(read_content) == 0:
                        logger.debug(f"✅ [CLOB PROC] {column_name}: LOB read empty → Empty String")
                        return ""
                    else:
                        text_content = read_content.decode('utf-8', errors='replace') if isinstance(read_content, bytes) else str(read_content)
                        logger.debug(f"✅ [CLOB PROC] {column_name}: LOB read success ({len(text_content)} chars)")
                except Exception as read_error:
                    logger.warning(f"⚠️ [CLOB PROC] {column_name}: LOB read failed: {read_error}, using string conversion")
                    text_content = str(value) if value else ""
            else:
                # Direct conversion
                text_content = str(value) if value else ""
                logger.debug(f"✅ [CLOB PROC] {column_name}: Converted to string ({len(text_content)} chars)")
            
            # ✅ CRITICAL: Handle the processed content properly
            if text_content is None:
                logger.debug(f"✅ [CLOB PROC] {column_name}: Processed content None → NULL")
                return None
            elif len(text_content) == 0:
                logger.debug(f"✅ [CLOB PROC] {column_name}: Processed content empty → Empty String")
                return ""  # ✅ PRESERVE empty content as empty string
            
            # ✅ SIZE VALIDATION: Check size but preserve non-empty content
            content_size = len(text_content.encode('utf-8'))
            if content_size > self.max_lob_size:
                logger.warning(f"⚠️ [CLOB PROC] {column_name}: Large content ({content_size:,} bytes), truncating to {self.max_lob_size//1024//1024}MB")
                # Smart truncation by character
                target_chars = self.max_lob_size // 4  # Assume avg 4 bytes per char
                text_content = text_content[:target_chars]
                
                # Double-check size after truncation
                while len(text_content.encode('utf-8')) > self.max_lob_size:
                    text_content = text_content[:len(text_content) * 9 // 10]
                
                with self.lock:
                    self.stats['truncated_lobs'] += 1
            
            # ✅ CLEAN: Enhanced cleaning for DB2 compatibility
            cleaned_content = self._clean_text_content(text_content)
            
            # Update statistics
            final_size = len(cleaned_content.encode('utf-8'))
            with self.lock:
                self.stats['total_lobs_processed'] += 1
                self.stats['total_bytes_processed'] += final_size
                self.stats['processing_time'] += time.time() - start_time
            
            logger.debug(f"✅ [CLOB PROC] {column_name}: Final result ({final_size:,} bytes)")
            return cleaned_content
            
        except Exception as e:
            logger.error(f"❌ [CLOB PROC] {column_name}: Processing failed: {e}")
            with self.lock:
                self.stats['failed_lobs'] += 1
            
            # ✅ ENHANCED FALLBACK: Try to preserve some content
            try:
                fallback = str(value)[:10000] if value else ""
                if len(fallback) == 0:
                    logger.warning(f"⚠️ [CLOB PROC] {column_name}: Fallback empty → Empty String")
                    return ""
                else:
                    logger.warning(f"⚠️ [CLOB PROC] {column_name}: Using fallback ({len(fallback)} chars)")
                    return fallback
            except:
                logger.error(f"❌ [CLOB PROC] {column_name}: All fallbacks failed → NULL")
                return None

    def process_blob_value(self, value: Any, column_name: str) -> Optional[bytes]:
        """✅ FIXED: Process BLOB/BINARY values with proper empty state preservation"""
        if value is None:
            logger.debug(f"✅ [BLOB PROC] {column_name}: TRUE_NULL → NULL")
            return None
        
        start_time = time.time()
        
        try:
            binary_content = None
            
            # ✅ ENHANCED: Handle different input types properly
            if isinstance(value, bytes):
                if len(value) == 0:
                    logger.debug(f"✅ [BLOB PROC] {column_name}: Empty bytes → Empty Bytes")
                    return b""  # ✅ PRESERVE empty as empty bytes
                else:
                    binary_content = value
                    logger.debug(f"✅ [BLOB PROC] {column_name}: Direct bytes ({len(binary_content)} bytes)")
            elif isinstance(value, str):
                if len(value) == 0:
                    logger.debug(f"✅ [BLOB PROC] {column_name}: Empty string → Empty Bytes")
                    return b""  # ✅ PRESERVE empty as empty bytes
                else:
                    binary_content = value.encode('utf-8')
                    logger.debug(f"✅ [BLOB PROC] {column_name}: Encoded string ({len(binary_content)} bytes)")
            elif hasattr(value, 'read'):
                # ✅ This should already be handled by Oracle export, but keep as fallback
                try:
                    read_content = value.read()
                    if read_content is None:
                        logger.debug(f"✅ [BLOB PROC] {column_name}: LOB read None → NULL")
                        return None
                    elif len(read_content) == 0:
                        logger.debug(f"✅ [BLOB PROC] {column_name}: LOB read empty → Empty Bytes")
                        return b""
                    else:
                        binary_content = read_content if isinstance(read_content, bytes) else read_content.encode('utf-8')
                        logger.debug(f"✅ [BLOB PROC] {column_name}: LOB read success ({len(binary_content)} bytes)")
                except Exception as read_error:
                    logger.warning(f"⚠️ [BLOB PROC] {column_name}: LOB read failed: {read_error}")
                    binary_content = bytes(str(value), 'utf-8') if value else b""
            else:
                binary_content = bytes(str(value), 'utf-8') if value else b""
                logger.debug(f"✅ [BLOB PROC] {column_name}: Converted to bytes ({len(binary_content)} bytes)")
            
            # ✅ CRITICAL: Handle the processed content properly
            if binary_content is None:
                logger.debug(f"✅ [BLOB PROC] {column_name}: Processed content None → NULL")
                return None
            elif len(binary_content) == 0:
                logger.debug(f"✅ [BLOB PROC] {column_name}: Processed content empty → Empty Bytes")
                return b""  # ✅ PRESERVE empty content as empty bytes
            
            # ✅ SIZE VALIDATION: Check size but preserve non-empty content
            content_size = len(binary_content)
            if content_size > self.max_lob_size:
                logger.warning(f"⚠️ [BLOB PROC] {column_name}: Large BLOB ({content_size:,} bytes), truncating to {self.max_lob_size//1024//1024}MB")
                binary_content = binary_content[:self.max_lob_size]
                content_size = len(binary_content)
                
                with self.lock:
                    self.stats['truncated_lobs'] += 1
            
            # Update statistics
            with self.lock:
                self.stats['total_lobs_processed'] += 1
                self.stats['total_bytes_processed'] += content_size
                self.stats['processing_time'] += time.time() - start_time
            
            logger.debug(f"✅ [BLOB PROC] {column_name}: Final result ({content_size:,} bytes)")
            return binary_content
            
        except Exception as e:
            logger.error(f"❌ [BLOB PROC] {column_name}: Processing failed: {e}")
            with self.lock:
                self.stats['failed_lobs'] += 1
            
            # ✅ ENHANCED FALLBACK: Try to preserve empty state
            try:
                if hasattr(value, '__len__') and len(value) == 0:
                    logger.warning(f"⚠️ [BLOB PROC] {column_name}: Fallback empty → Empty Bytes")
                    return b""
                else:
                    logger.error(f"❌ [BLOB PROC] {column_name}: Fallback failed → NULL")
                    return None
            except:
                logger.error(f"❌ [BLOB PROC] {column_name}: All fallbacks failed → NULL")
                return None
    
    def _clean_text_content(self, text: str) -> str:
        """✅ ENHANCED: Clean text content for DB2 with better handling"""
        if not text:
            return text
        
        try:
            # ✅ COMPREHENSIVE CLEANING for DB2
            # Remove null bytes (critical for DB2)
            text = text.replace('\x00', '')
            
            # Remove other problematic control characters but keep essential whitespace
            # Keep: \t (tab), \n (newline), \r (carriage return)
            text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]', '', text)
            
            # ✅ DB2 SPECIFIC: Handle quotes and special characters
            # Escape single quotes for DB2 (but don't double-escape)
            text = text.replace("'", "''")
            
            # Remove or replace any remaining problematic characters
            # Replace smart quotes with regular quotes
            text = text.replace('"', '"').replace('"', '"')
            text = text.replace(''', "'").replace(''', "'")
            
            return text
            
        except Exception as e:
            logger.warning(f"⚠️ Text cleaning failed: {e}, returning original")
            return text
    
    def process_lob_batch(self, lob_data: List[Dict[str, Any]], lob_columns: Dict[str, str]) -> List[Dict[str, Any]]:
        """✅ BATCH: Process multiple LOBs efficiently without connections"""
        if not lob_data or not lob_columns:
            return lob_data
        
        logger.debug(f"🔄 Processing LOB batch: {len(lob_data)} rows, {len(lob_columns)} LOB columns")
        
        processed_batch = []
        
        for row_idx, row in enumerate(lob_data):
            processed_row = row.copy()
            
            for col_name, lob_type in lob_columns.items():
                if col_name in processed_row:
                    raw_value = processed_row[col_name]
                    
                    # ✅ CATEGORIZE: Process by LOB type
                    if lob_type.upper() in ['CLOB', 'NCLOB', 'TEXT', 'NTEXT', 'LONG', 'VARCHAR(MAX)', 'NVARCHAR(MAX)']:
                        processed_value = self.process_clob_value(raw_value, f"{col_name}[{row_idx}]")
                    elif lob_type.upper() in ['BLOB', 'IMAGE', 'VARBINARY(MAX)', 'LONG RAW', 'RAW']:
                        processed_value = self.process_blob_value(raw_value, f"{col_name}[{row_idx}]")
                    else:
                        # Unknown LOB type, try CLOB processing
                        logger.warning(f"⚠️ Unknown LOB type {lob_type} for {col_name}, treating as CLOB")
                        processed_value = self.process_clob_value(raw_value, f"{col_name}[{row_idx}]")
                    
                    processed_row[col_name] = processed_value
            
            processed_batch.append(processed_row)
        
        logger.debug(f"✅ LOB batch processed: {len(processed_batch)} rows")
        return processed_batch
    
    def get_stats(self) -> Dict[str, Any]:
        """✅ STATS: Get processing statistics"""
        with self.lock:
            stats_copy = self.stats.copy()
        
        # Calculate additional metrics
        if stats_copy['processing_time'] > 0:
            stats_copy['avg_processing_speed_mbps'] = (
                stats_copy['total_bytes_processed'] / (1024 * 1024) / stats_copy['processing_time']
            )
        else:
            stats_copy['avg_processing_speed_mbps'] = 0
        
        if stats_copy['total_lobs_processed'] > 0:
            stats_copy['success_rate'] = (
                (stats_copy['total_lobs_processed'] - stats_copy['failed_lobs']) / 
                stats_copy['total_lobs_processed'] * 100
            )
            stats_copy['truncation_rate'] = (
                stats_copy['truncated_lobs'] / stats_copy['total_lobs_processed'] * 100
            )
        else:
            stats_copy['success_rate'] = 100
            stats_copy['truncation_rate'] = 0
        
        return stats_copy
    
    def cleanup(self):
        """✅ CLEANUP: Clean up resources (no connections to close)"""
        try:
            # Log final stats
            final_stats = self.get_stats()
            logger.info(f"📊 LOB Processing Final Stats:")
            logger.info(f"  Total LOBs: {final_stats['total_lobs_processed']:,}")
            logger.info(f"  Total Bytes: {final_stats['total_bytes_processed']:,} ({final_stats['total_bytes_processed']/1024/1024:.1f} MB)")
            logger.info(f"  Failed LOBs: {final_stats['failed_lobs']:,}")
            logger.info(f"  Truncated LOBs: {final_stats['truncated_lobs']:,}")
            logger.info(f"  Success Rate: {final_stats['success_rate']:.1f}%")
            logger.info(f"  Truncation Rate: {final_stats['truncation_rate']:.1f}%")
            logger.info(f"  Avg Speed: {final_stats['avg_processing_speed_mbps']:.1f} MB/s")
            
        except Exception as e:
            logger.error(f"❌ Error during LOB processor cleanup: {e}")


# ✅ UTILITY: Standalone LOB processing functions
def process_single_lob(value: Any, lob_type: str, column_name: str = "unknown") -> Any:
    """✅ UTILITY: Process single LOB value without processor instance"""
    if value is None:
        return None
    
    try:
        if lob_type.upper() in ['CLOB', 'NCLOB', 'TEXT', 'NTEXT', 'LONG', 'VARCHAR(MAX)', 'NVARCHAR(MAX)']:
            # Text LOB
            if isinstance(value, bytes):
                if len(value) == 0:
                    return ""
                result = value.decode('utf-8', errors='replace')
            elif isinstance(value, str):
                if len(value) == 0:
                    return ""
                result = value
            elif hasattr(value, 'read'):
                try:
                    content = value.read()
                    if content is None:
                        return None
                    elif len(content) == 0:
                        return ""
                    elif isinstance(content, bytes):
                        result = content.decode('utf-8', errors='replace')
                    else:
                        result = str(content)
                except:
                    result = str(value) if value else ""
            else:
                result = str(value) if value else ""
            
            # ✅ SIZE LIMIT: Apply reasonable size limit
            if result and len(result) > 1000000:  # 1M characters
                result = result[:1000000]
                logger.warning(f"⚠️ Single LOB {column_name} truncated to 1M characters")
            
            return result
                
        elif lob_type.upper() in ['BLOB', 'IMAGE', 'VARBINARY(MAX)', 'LONG RAW', 'RAW']:
            # Binary LOB
            if isinstance(value, bytes):
                result = value
            elif isinstance(value, str):
                if len(value) == 0:
                    return b""
                result = value.encode('utf-8')
            elif hasattr(value, 'read'):
                try:
                    content = value.read()
                    if content is None:
                        return None
                    elif len(content) == 0:
                        return b""
                    elif isinstance(content, str):
                        result = content.encode('utf-8')
                    else:
                        result = bytes(content)
                except:
                    result = bytes(str(value), 'utf-8') if value else b""
            else:
                result = bytes(str(value), 'utf-8') if value else b""
            
            # ✅ SIZE LIMIT: Apply reasonable size limit
            if result and len(result) > 10485760:  # 10MB
                result = result[:10485760]
                logger.warning(f"⚠️ Single LOB {column_name} truncated to 10MB")
            
            return result
        
        return value
        
    except Exception as e:
        logger.error(f"❌ Single LOB processing failed for {column_name}: {e}")
        return None


def estimate_lob_size(value: Any) -> int:
    """✅ UTILITY: Estimate LOB size in bytes"""
    if value is None:
        return 0
    
    try:
        if isinstance(value, str):
            return len(value.encode('utf-8'))
        elif isinstance(value, bytes):
            return len(value)
        elif hasattr(value, 'read'):
            # For LOB objects, we can't easily get size without reading
            # Return a conservative estimate
            return 1024  # 1KB estimate
        else:
            return len(str(value).encode('utf-8'))
    except:
        return 0
