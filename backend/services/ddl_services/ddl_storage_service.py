# services/ddl_services/ddl_storage_service.py

import logging
from datetime import datetime
from typing import Dict, Any, Optional, List, Union
import hashlib

from connections.get_couchdb_connection import get_ddl_database

logger = logging.getLogger(__name__)

class DDLStorageService:
    """
    ✅ DDL Storage Service - CouchDB Only
    Stores DDL content directly in CouchDB without filesystem storage
    """
    
    def __init__(self):
        logger.info(f"🗄️ DDL Storage Service initialized (CouchDB only)")
    
    def _generate_ddl_hash(self, ddl_content: Union[str, List[str]]) -> str:
        """✅ Generate hash for DDL content to detect changes"""
        if isinstance(ddl_content, list):
            content = "\n".join(ddl_content)
        else:
            content = ddl_content
        
        return hashlib.sha256(content.encode('utf-8')).hexdigest()[:16]
    
    def _format_ddl_content(self, ddl_content: Union[str, List[str]], object_name: str, 
                           source_type: str, ddl_type: str, transaction_id: Optional[str] = None) -> str:
        """✅ Format DDL content with header"""
        timestamp = datetime.utcnow().isoformat()
        
        if isinstance(ddl_content, list):
            # Multiple DDL statements (for triggers)
            header = f"""-- ================================================
-- {ddl_type.upper()} DDL for {object_name} (Multiple Statements)
-- Source: {source_type.upper()}
-- Generated: {timestamp}
{f"-- Transaction ID: {transaction_id}" if transaction_id else ""}
-- Statements: {len(ddl_content)}
-- ================================================


"""
            formatted_statements = []
            for i, ddl in enumerate(ddl_content, 1):
                statement_header = f"\n-- Statement {i} of {len(ddl_content)}\n-- {'-' * 40}\n"
                formatted_statements.append(statement_header + ddl.strip())
            
            return header + "\n\n".join(formatted_statements) + "\n"
        else:
            # Single DDL statement
            header = f"""-- ================================================
-- {ddl_type.upper()} DDL for {object_name}
-- Source: {source_type.upper()}
-- Generated: {timestamp}
{f"-- Transaction ID: {transaction_id}" if transaction_id else ""}
-- ================================================


"""
            return header + ddl_content.strip() + "\n"
    
    def save_ddl_with_metadata(self, 
                              source_type: str,
                              ddl_type: str,
                              schema_name: str,
                              target_schema: str,
                              object_type: str,
                              object_name: str,
                              ddl_content: Union[str, List[str]],
                              transaction_id: Optional[str] = None,
                              migration_path: Optional[str] = None,
                              metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        ✅ Save DDL content directly to CouchDB (no filesystem)
        
        Args:
            source_type: "oracle" or "mssql"
            ddl_type: "source" or "target"
            schema_name: Source schema name
            target_schema: Target schema name
            object_type: "tables", "sequences", "triggers", "indexes", "views"
            object_name: Name of the object
            ddl_content: DDL content (string or list of strings)
            transaction_id: Transaction ID for tracking
            migration_path: Human-readable migration path
            metadata: Additional metadata
            
        Returns:
            Dictionary with save results
        """
        try:
            db = get_ddl_database()
            
            # Create document ID: {source_type}_{ddl_type}_{schema}_{object_type}_{object_name}
            doc_id = f"{source_type}_{ddl_type}_{schema_name}_{object_type}_{object_name}".lower()
            
            # Check if document already exists
            try:
                existing_doc = db[doc_id]
                doc_rev = existing_doc['_rev']
                logger.debug(f"📝 Updating existing DDL: {doc_id}")
            except:
                doc_rev = None
                logger.debug(f"🆕 Creating new DDL: {doc_id}")
            
            # Format DDL content with header
            formatted_ddl = self._format_ddl_content(ddl_content, object_name, source_type, ddl_type, transaction_id)
            
            # Calculate content statistics
            ddl_length = len(formatted_ddl)
            statements_count = len(ddl_content) if isinstance(ddl_content, list) else 1
            
            # Create/update document with DDL content stored directly
            current_time = datetime.utcnow()
            ddl_doc = {
                "_id": doc_id,
                "transaction_id": transaction_id,
                "migration_path": migration_path,
                "source_type": source_type.lower(),
                "ddl_type": ddl_type.lower(),
                "schema_name": schema_name,
                "target_schema": target_schema,
                "object_type": object_type.lower(),
                "object_name": object_name,
                # ✅ NEW: Store DDL content directly in database
                "ddl_content": formatted_ddl,
                "ddl_raw_content": ddl_content,  # Store original unformatted content
                "ddl_length": ddl_length,
                "ddl_statements_count": statements_count,
                "ddl_hash": self._generate_ddl_hash(ddl_content),
                "generated_at": current_time.isoformat(),
                "updated_at": current_time.isoformat(),
                "metadata": metadata or {}
            }
            
            if doc_rev:
                ddl_doc["_rev"] = doc_rev
            
            # Save to CouchDB
            doc_id_saved, doc_rev_saved = db.save(ddl_doc)
            
            logger.info(f"✅ DDL saved to CouchDB: {object_name} ({ddl_type}) -> {doc_id_saved}")
            
            return {
                "success": True,
                "document_id": doc_id_saved,
                "document_rev": doc_rev_saved,
                "database": db.name,
                "ddl_info": {
                    "source_type": source_type,
                    "ddl_type": ddl_type,
                    "schema_name": schema_name,
                    "target_schema": target_schema,
                    "object_type": object_type,
                    "object_name": object_name,
                    "ddl_hash": self._generate_ddl_hash(ddl_content),
                    "statements_count": statements_count,
                    "content_length": ddl_length
                },
                # ✅ NEW: Provide file-like interface for compatibility
                "file_result": {
                    "success": True,
                    "relative_path": f"{source_type}_to_db2/{ddl_type}/{schema_name}/{object_type}/{object_name}.sql",
                    "file_size_bytes": ddl_length,
                    "ddl_statements_count": statements_count,
                    "created_at": current_time.isoformat(),
                    "modified_at": current_time.isoformat()
                }
            }
            
        except Exception as e:
            logger.error(f"❌ Failed to save DDL to CouchDB for {object_name}: {e}")
            return {
                "success": False,
                "error": str(e),
                "object_name": object_name,
                "transaction_id": transaction_id
            }
    
    def get_ddl_content(self, source_type: str, ddl_type: str, schema_name: str,
                       object_type: str, object_name: str) -> Optional[str]:
        """✅ Get DDL content from CouchDB"""
        try:
            db = get_ddl_database()
            doc_id = f"{source_type}_{ddl_type}_{schema_name}_{object_type}_{object_name}".lower()
            
            try:
                doc = db[doc_id]
                return doc.get("ddl_content", doc.get("ddl_raw_content"))
            except:
                logger.debug(f"📋 DDL not found: {doc_id}")
                return None
                
        except Exception as e:
            logger.error(f"❌ Failed to get DDL content: {e}")
            return None
    
    def get_ddl_metadata(self, source_type: str, ddl_type: str, schema_name: str,
                        object_type: str, object_name: str) -> Optional[Dict[str, Any]]:
        """✅ Get DDL metadata from CouchDB"""
        try:
            db = get_ddl_database()
            doc_id = f"{source_type}_{ddl_type}_{schema_name}_{object_type}_{object_name}".lower()
            
            try:
                doc = db[doc_id]
                # Remove DDL content from metadata response (keep it separate)
                metadata = dict(doc)
                if "ddl_content" in metadata:
                    metadata["has_ddl_content"] = True
                    metadata["ddl_content_length"] = len(doc["ddl_content"])
                    del metadata["ddl_content"]  # Don't include full content in metadata
                if "ddl_raw_content" in metadata:
                    del metadata["ddl_raw_content"]  # Don't include raw content in metadata
                
                return metadata
            except:
                logger.debug(f"📋 DDL metadata not found: {doc_id}")
                return None
                
        except Exception as e:
            logger.error(f"❌ Failed to get DDL metadata: {e}")
            return None
    
    def list_ddl_by_transaction(self, transaction_id: str) -> List[Dict[str, Any]]:
        """✅ List all DDL for a transaction"""
        try:
            db = get_ddl_database()
            
            # Query by transaction_id
            results = db.view('_all_docs', include_docs=True)
            
            ddl_list = []
            for row in results:
                if row.id.startswith('_design'):
                    continue
                
                doc = dict(row.doc)
                if doc.get("transaction_id") == transaction_id:
                    ddl_list.append({
                        "document_id": doc["_id"],
                        "source_type": doc["source_type"],
                        "ddl_type": doc["ddl_type"],
                        "schema_name": doc["schema_name"],
                        "target_schema": doc["target_schema"],
                        "object_type": doc["object_type"],
                        "object_name": doc["object_name"],
                        "ddl_length": doc.get("ddl_length", 0),
                        "ddl_statements_count": doc.get("ddl_statements_count", 1),
                        "generated_at": doc["generated_at"],
                        "ddl_hash": doc["ddl_hash"],
                        "has_content": "ddl_content" in doc
                    })
            
            logger.info(f"📋 Found {len(ddl_list)} DDL records for transaction {transaction_id}")
            return ddl_list
            
        except Exception as e:
            logger.error(f"❌ Failed to list DDL by transaction: {e}")
            return []
    
    def list_ddl_by_schema(self, source_type: str, schema_name: str, 
                          object_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """✅ List DDL for a schema"""
        try:
            db = get_ddl_database()
            
            results = db.view('_all_docs', include_docs=True)
            
            ddl_list = []
            for row in results:
                if row.id.startswith('_design'):
                    continue
                
                doc = dict(row.doc)
                if (doc.get("source_type") == source_type.lower() and 
                    doc.get("schema_name") == schema_name and
                    (not object_type or doc.get("object_type") == object_type.lower())):
                    
                    ddl_list.append({
                        "document_id": doc["_id"],
                        "source_type": doc["source_type"],
                        "ddl_type": doc["ddl_type"],
                        "schema_name": doc["schema_name"],
                        "target_schema": doc["target_schema"],
                        "object_type": doc["object_type"],
                        "object_name": doc["object_name"],
                        "ddl_length": doc.get("ddl_length", 0),
                        "generated_at": doc["generated_at"],
                        "transaction_id": doc.get("transaction_id"),
                        "has_content": "ddl_content" in doc
                    })
            
            logger.info(f"📋 Found {len(ddl_list)} DDL records for {source_type}.{schema_name}")
            return ddl_list
            
        except Exception as e:
            logger.error(f"❌ Failed to list DDL by schema: {e}")
            return []
    
    def get_ddl_statistics(self) -> Dict[str, Any]:
        """✅ Get DDL storage statistics"""
        try:
            db = get_ddl_database()
            db_info = db.info()
            
            # Get all DDL documents
            all_docs = db.view('_all_docs', include_docs=True)
            
            stats = {
                "total_ddl_records": 0,
                "total_ddl_content_size": 0,
                "database_info": {
                    "document_count": db_info.get('doc_count', 0),
                    "database_size_bytes": db_info.get('data_size', 0)
                },
                "by_source_type": {},
                "by_ddl_type": {"source": 0, "target": 0},
                "by_object_type": {},
                "recent_transactions": []
            }
            
            transactions = set()
            
            for row in all_docs:
                if row.id.startswith('_design'):
                    continue
                
                doc = row.doc
                stats["total_ddl_records"] += 1
                
                # Add to content size
                ddl_length = doc.get("ddl_length", 0)
                stats["total_ddl_content_size"] += ddl_length
                
                # Count by source type
                source_type = doc.get("source_type", "unknown")
                if source_type not in stats["by_source_type"]:
                    stats["by_source_type"][source_type] = {"count": 0, "total_size": 0}
                stats["by_source_type"][source_type]["count"] += 1
                stats["by_source_type"][source_type]["total_size"] += ddl_length
                
                # Count by DDL type
                ddl_type = doc.get("ddl_type", "unknown")
                if ddl_type in stats["by_ddl_type"]:
                    stats["by_ddl_type"][ddl_type] += 1
                
                # Count by object type
                object_type = doc.get("object_type", "unknown")
                if object_type not in stats["by_object_type"]:
                    stats["by_object_type"][object_type] = {"count": 0, "total_size": 0}
                stats["by_object_type"][object_type]["count"] += 1
                stats["by_object_type"][object_type]["total_size"] += ddl_length
                
                # Collect transactions
                if doc.get("transaction_id"):
                    transactions.add(doc["transaction_id"])
            
            stats["total_transactions"] = len(transactions)
            stats["recent_transactions"] = list(transactions)[-10:]  # Last 10
            
            return stats
            
        except Exception as e:
            logger.error(f"❌ Failed to get DDL statistics: {e}")
            return {"error": str(e)}
    
    def cleanup_ddl_by_transaction(self, transaction_id: str) -> Dict[str, Any]:
        """✅ Cleanup all DDL records for a transaction"""
        try:
            # Get all DDL for transaction
            ddl_list = self.list_ddl_by_transaction(transaction_id)
            
            if not ddl_list:
                return {"message": "No DDL records found for transaction", "deleted_count": 0}
            
            db = get_ddl_database()
            deleted_docs = []
            
            for ddl_info in ddl_list:
                try:
                    # Delete document from CouchDB
                    doc = db[ddl_info["document_id"]]
                    db.delete(doc)
                    deleted_docs.append(ddl_info["document_id"])
                    
                except Exception as item_error:
                    logger.error(f"❌ Failed to delete DDL record {ddl_info['object_name']}: {item_error}")
            
            logger.info(f"🧹 Cleanup completed for transaction {transaction_id}: {len(deleted_docs)} records deleted")
            
            return {
                "transaction_id": transaction_id,
                "deleted_documents": deleted_docs,
                "deleted_count": len(deleted_docs)
            }
            
        except Exception as e:
            logger.error(f"❌ DDL cleanup failed for transaction {transaction_id}: {e}")
            return {"error": str(e), "transaction_id": transaction_id}
    
    def export_ddl_as_files(self, transaction_id: str, export_path: str = "exported_ddl") -> Dict[str, Any]:
        """✅ OPTIONAL: Export DDL from CouchDB to files (for backup/download)"""
        try:
            from pathlib import Path
            
            ddl_list = self.list_ddl_by_transaction(transaction_id)
            export_base = Path(export_path)
            export_base.mkdir(exist_ok=True)
            
            exported_files = []
            db = get_ddl_database()
            
            for ddl_info in ddl_list:
                try:
                    # Get full document with content
                    doc = db[ddl_info["document_id"]]
                    ddl_content = doc.get("ddl_content", "")
                    
                    # Create export file path
                    file_path = (export_base / 
                                f"{ddl_info['source_type']}_to_db2" / 
                                ddl_info['ddl_type'] / 
                                ddl_info['schema_name'] / 
                                ddl_info['object_type'] / 
                                f"{ddl_info['object_name']}.sql")
                    
                    # Create directories
                    file_path.parent.mkdir(parents=True, exist_ok=True)
                    
                    # Write DDL content
                    with open(file_path, 'w', encoding='utf-8') as f:
                        f.write(ddl_content)
                    
                    exported_files.append(str(file_path))
                    
                except Exception as export_error:
                    logger.error(f"❌ Failed to export {ddl_info['object_name']}: {export_error}")
            
            return {
                "transaction_id": transaction_id,
                "export_path": export_path,
                "exported_files": exported_files,
                "exported_count": len(exported_files)
            }
            
        except Exception as e:
            logger.error(f"❌ DDL export failed: {e}")
            return {"error": str(e)}
