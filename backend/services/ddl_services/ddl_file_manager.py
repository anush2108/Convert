# services/ddl_services/ddl_file_manager.py

import os
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List, Union
from datetime import datetime

logger = logging.getLogger(__name__)

class DDLFileManager:
    """
    ✅ DDL File Management System
    Handles saving and retrieving DDL files with proper folder structure
    """
    
    def __init__(self, base_path: str = "generated_ddl"):
        self.base_path = Path(base_path)
        self.base_path.mkdir(exist_ok=True)
        logger.info(f"🗂️ DDL File Manager initialized: {self.base_path.absolute()}")
    
    def get_file_path(self, source_type: str, ddl_type: str, schema_name: str, 
                     object_type: str, object_name: str) -> Path:
        """
        ✅ Generate standardized file path
        
        Args:
            source_type: "oracle" or "mssql"
            ddl_type: "source" or "target"
            schema_name: Schema name
            object_type: "tables", "sequences", "triggers", "indexes", "views"
            object_name: Name of the object
            
        Returns:
            Path object for the DDL file
        """
        # Sanitize inputs
        source_type = source_type.lower()
        ddl_type = ddl_type.lower()
        schema_name = self._sanitize_filename(schema_name)
        object_type = object_type.lower()
        object_name = self._sanitize_filename(object_name)
        
        # Create path: generated_ddl/oracle_to_db2/source/schema_name/tables/table_name.sql
        file_path = (
            self.base_path / 
            f"{source_type}_to_db2" / 
            ddl_type / 
            schema_name / 
            object_type / 
            f"{object_name}.sql"
        )
        
        return file_path
    
    def _sanitize_filename(self, name: str) -> str:
        """✅ Sanitize filename to be filesystem-safe"""
        if not name:
            return "unnamed"
        
        # Replace invalid characters
        invalid_chars = '<>:"/\\|?*'
        sanitized = name
        for char in invalid_chars:
            sanitized = sanitized.replace(char, '_')
        
        # Remove leading/trailing dots and spaces
        sanitized = sanitized.strip('. ')
        
        # Ensure not empty
        return sanitized if sanitized else "unnamed"
    
    def save_ddl(self, source_type: str, ddl_type: str, schema_name: str, 
                 object_type: str, object_name: str, ddl_content: Union[str, List[str]], 
                 transaction_id: Optional[str] = None) -> Dict[str, Any]:
        """
        ✅ Save DDL to file system
        
        Args:
            source_type: "oracle" or "mssql"
            ddl_type: "source" or "target"
            schema_name: Schema name
            object_type: "tables", "sequences", "triggers", "indexes", "views"
            object_name: Name of the object
            ddl_content: DDL content (string or list of strings for triggers)
            transaction_id: Optional transaction ID for tracking
            
        Returns:
            Dictionary with file information
        """
        try:
            file_path = self.get_file_path(source_type, ddl_type, schema_name, object_type, object_name)
            
            # Create directories
            file_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Handle both single DDL and multiple DDL statements (for triggers)
            if isinstance(ddl_content, list):
                # Multiple DDL statements - join with separators
                content = self._format_multiple_ddl(ddl_content, object_name, source_type, ddl_type)
            else:
                # Single DDL statement
                content = self._format_single_ddl(ddl_content, object_name, source_type, ddl_type, transaction_id)
            
            # Write to file
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(content)
            
            # Get file stats
            file_stats = file_path.stat()
            
            logger.info(f"✅ DDL saved: {file_path} ({file_stats.st_size} bytes)")
            
            return {
                "success": True,
                "file_path": str(file_path),
                "absolute_path": str(file_path.absolute()),
                "relative_path": str(file_path.relative_to(self.base_path)),
                "file_size_bytes": file_stats.st_size,
                "created_at": datetime.fromtimestamp(file_stats.st_ctime).isoformat(),
                "modified_at": datetime.fromtimestamp(file_stats.st_mtime).isoformat(),
                "ddl_statements_count": len(ddl_content) if isinstance(ddl_content, list) else 1,
                "transaction_id": transaction_id
            }
            
        except Exception as e:
            logger.error(f"❌ Failed to save DDL for {object_name}: {e}")
            return {
                "success": False,
                "error": str(e),
                "object_name": object_name,
                "transaction_id": transaction_id
            }
    
    def _format_single_ddl(self, ddl_content: str, object_name: str, source_type: str, 
                          ddl_type: str, transaction_id: Optional[str] = None) -> str:
        """✅ Format single DDL with header"""
        timestamp = datetime.utcnow().isoformat()
        header = f"""-- ================================================
-- {ddl_type.upper()} DDL for {object_name}
-- Source: {source_type.upper()}
-- Generated: {timestamp}
{f"-- Transaction ID: {transaction_id}" if transaction_id else ""}
-- ================================================

"""
        return header + ddl_content.strip() + "\n"
    
    def _format_multiple_ddl(self, ddl_list: List[str], object_name: str, 
                           source_type: str, ddl_type: str) -> str:
        """✅ Format multiple DDL statements with separators"""
        timestamp = datetime.utcnow().isoformat()
        header = f"""-- ================================================
-- {ddl_type.upper()} DDL for {object_name} (Multiple Statements)
-- Source: {source_type.upper()}
-- Generated: {timestamp}
-- Statements: {len(ddl_list)}
-- ================================================

"""
        
        formatted_statements = []
        for i, ddl in enumerate(ddl_list, 1):
            statement_header = f"\n-- Statement {i} of {len(ddl_list)}\n-- {'-' * 40}\n"
            formatted_statements.append(statement_header + ddl.strip())
        
        return header + "\n\n".join(formatted_statements) + "\n"
    
    def load_ddl(self, source_type: str, ddl_type: str, schema_name: str, 
                 object_type: str, object_name: str) -> Optional[str]:
        """✅ Load DDL from file system"""
        try:
            file_path = self.get_file_path(source_type, ddl_type, schema_name, object_type, object_name)
            
            if not file_path.exists():
                logger.warning(f"⚠️ DDL file not found: {file_path}")
                return None
            
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            logger.debug(f"✅ DDL loaded: {file_path} ({len(content)} chars)")
            return content
            
        except Exception as e:
            logger.error(f"❌ Failed to load DDL for {object_name}: {e}")
            return None
    
    def file_exists(self, source_type: str, ddl_type: str, schema_name: str, 
                   object_type: str, object_name: str) -> bool:
        """✅ Check if DDL file exists"""
        file_path = self.get_file_path(source_type, ddl_type, schema_name, object_type, object_name)
        return file_path.exists()
    
    def list_schema_objects(self, source_type: str, ddl_type: str, schema_name: str, 
                           object_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """✅ List all objects in a schema"""
        try:
            if object_type:
                # List specific object type
                base_path = self.base_path / f"{source_type}_to_db2" / ddl_type / schema_name / object_type
                if not base_path.exists():
                    return []
                
                objects = []
                for file_path in base_path.glob("*.sql"):
                    objects.append({
                        "object_name": file_path.stem,
                        "object_type": object_type,
                        "file_path": str(file_path),
                        "file_size": file_path.stat().st_size,
                        "modified_at": datetime.fromtimestamp(file_path.stat().st_mtime).isoformat()
                    })
                
                return objects
            else:
                # List all object types
                schema_path = self.base_path / f"{source_type}_to_db2" / ddl_type / schema_name
                if not schema_path.exists():
                    return []
                
                all_objects = []
                for obj_type_dir in schema_path.iterdir():
                    if obj_type_dir.is_dir():
                        objects = self.list_schema_objects(source_type, ddl_type, schema_name, obj_type_dir.name)
                        all_objects.extend(objects)
                
                return all_objects
                
        except Exception as e:
            logger.error(f"❌ Failed to list objects: {e}")
            return []
    
    def get_directory_stats(self, source_type: str, schema_name: str) -> Dict[str, Any]:
        """✅ Get statistics for a schema directory"""
        try:
            schema_base = self.base_path / f"{source_type}_to_db2"
            
            stats = {
                "source_type": source_type,
                "schema_name": schema_name,
                "source_ddl": {"exists": False, "objects": 0, "total_size": 0},
                "target_ddl": {"exists": False, "objects": 0, "total_size": 0},
                "object_types": {}
            }
            
            for ddl_type in ["source", "target"]:
                type_path = schema_base / ddl_type / schema_name
                if type_path.exists():
                    stats[f"{ddl_type}_ddl"]["exists"] = True
                    
                    total_objects = 0
                    total_size = 0
                    type_breakdown = {}
                    
                    for obj_type_dir in type_path.iterdir():
                        if obj_type_dir.is_dir():
                            obj_count = len(list(obj_type_dir.glob("*.sql")))
                            obj_size = sum(f.stat().st_size for f in obj_type_dir.glob("*.sql"))
                            
                            total_objects += obj_count
                            total_size += obj_size
                            type_breakdown[obj_type_dir.name] = {
                                "count": obj_count,
                                "size_bytes": obj_size
                            }
                    
                    stats[f"{ddl_type}_ddl"]["objects"] = total_objects
                    stats[f"{ddl_type}_ddl"]["total_size"] = total_size
                    stats["object_types"][ddl_type] = type_breakdown
            
            return stats
            
        except Exception as e:
            logger.error(f"❌ Failed to get directory stats: {e}")
            return {"error": str(e)}
    
    def cleanup_schema(self, source_type: str, schema_name: str, 
                      older_than_days: Optional[int] = None) -> Dict[str, Any]:
        """✅ Cleanup DDL files for a schema"""
        try:
            schema_base = self.base_path / f"{source_type}_to_db2"
            deleted_files = []
            total_deleted = 0
            total_size_freed = 0
            
            for ddl_type in ["source", "target"]:
                type_path = schema_base / ddl_type / schema_name
                if type_path.exists():
                    for file_path in type_path.rglob("*.sql"):
                        should_delete = True
                        
                        if older_than_days:
                            file_age = datetime.now() - datetime.fromtimestamp(file_path.stat().st_mtime)
                            if file_age.days < older_than_days:
                                should_delete = False
                        
                        if should_delete:
                            file_size = file_path.stat().st_size
                            file_path.unlink()
                            deleted_files.append(str(file_path))
                            total_deleted += 1
                            total_size_freed += file_size
            
            logger.info(f"🧹 Cleanup completed: {total_deleted} files deleted, {total_size_freed} bytes freed")
            
            return {
                "deleted_files": deleted_files,
                "total_deleted": total_deleted,
                "total_size_freed_bytes": total_size_freed
            }
            
        except Exception as e:
            logger.error(f"❌ Cleanup failed: {e}")
            return {"error": str(e)}
