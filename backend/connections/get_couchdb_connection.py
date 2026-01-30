# connections/get_couchdb_connection.py

import couchdb
from couchdb.client import Database
import os
import logging
from dotenv import load_dotenv
from typing import Optional, Dict, Any, List
from datetime import datetime

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)

# ✅ DYNAMIC: All configuration from environment variables
COUCHDB_URL = os.getenv('COUCHDB_URL')
COUCHDB_USER = os.getenv('COUCHDB_USER') 
COUCHDB_PASSWORD = os.getenv('COUCHDB_PASSWORD')
TRANSACTION_DATABASE_NAME = os.getenv('COUCHDB_DATABASE_NAME', 'migration_transactions')
DDL_DATABASE_NAME = os.getenv('COUCHDB_DDL_DATABASE_NAME', 'migration_ddl_storage')
AUDIT_DATABASE_NAME = os.getenv('COUCHDB_AUDIT_DATABASE', 'migration_audits') 

# ✅ COMPREHENSIVE: Environment variable validation
def validate_environment_variables():
    """✅ Validate all required CouchDB environment variables"""
    missing_vars = []
    
    if not COUCHDB_URL:
        missing_vars.append("COUCHDB_URL")
    if not COUCHDB_USER:
        missing_vars.append("COUCHDB_USER")
    if not COUCHDB_PASSWORD:
        missing_vars.append("COUCHDB_PASSWORD")
    
    if missing_vars:
        error_msg = f"Missing required CouchDB environment variables: {', '.join(missing_vars)}"
        logger.error(f"❌ Configuration Error: {error_msg}")
        raise ValueError(error_msg)
    
    # Log configuration (without exposing password)
    logger.debug(f"🔧 CouchDB Configuration:")
    logger.debug(f"   • URL: {COUCHDB_URL.replace(COUCHDB_PASSWORD, '***')}")
    logger.debug(f"   • User: {COUCHDB_USER}")
    logger.debug(f"   • Transaction DB: {TRANSACTION_DATABASE_NAME}")
    logger.debug(f"   • DDL DB: {DDL_DATABASE_NAME}")
    logger.debug(f"   • Audit DB: {AUDIT_DATABASE_NAME}")  # ✅ NEW

# ✅ Validate on import
validate_environment_variables()

def get_couchdb_connection(database_name: Optional[str] = None, create_if_not_exists: bool = True):
    """
    ✅ ENHANCED: Get CouchDB connection with comprehensive error handling
    
    Args:
        database_name: Name of the database to connect to (defaults to transaction DB)
        create_if_not_exists: Whether to create database if it doesn't exist
    
    Returns:
        CouchDB database object
    
    Raises:
        ConnectionError: If connection fails
        ValueError: If database operations fail
    """
    try:
        # Default to transaction database if none specified
        db_name = database_name or TRANSACTION_DATABASE_NAME
        
        logger.debug(f"🔗 Connecting to CouchDB database: {db_name}")
        
        # ✅ DYNAMIC: Create server connection from environment variables
        server = couchdb.Server(COUCHDB_URL)
        
        # ✅ ROBUST: Test connection with detailed error reporting
        try:
            version_info = server.version()
            logger.debug(f"✅ CouchDB connection successful - Version: {version_info}")
        except Exception as conn_error:
            logger.error(f"❌ CouchDB connection test failed: {conn_error}")
            
            # Enhanced error messages for common issues
            error_str = str(conn_error).lower()
            if "connection refused" in error_str:
                raise ConnectionError(f"CouchDB server is not running or not accessible at {COUCHDB_URL.replace(COUCHDB_PASSWORD, '***')}")
            elif "unauthorized" in error_str or "401" in error_str:
                raise ConnectionError(f"CouchDB authentication failed for user '{COUCHDB_USER}'. Check credentials.")
            elif "timeout" in error_str:
                raise ConnectionError(f"CouchDB connection timeout. Check server availability.")
            else:
                raise ConnectionError(f"CouchDB connection failed: {conn_error}")
        
        # ✅ ENHANCED: Database creation/access with detailed logging
        try:
            if db_name in server:
                db = server[db_name]
                logger.debug(f"✅ Connected to existing CouchDB database: {db_name}")
            elif create_if_not_exists:
                logger.info(f"🏗️ Creating new CouchDB database: {db_name}")
                db = server.create(db_name)
                logger.info(f"✅ Created new CouchDB database: {db_name}")
                
                # ✅ SMART: Create appropriate design documents based on database type
                if db_name == TRANSACTION_DATABASE_NAME:
                    create_transaction_design_document(db)
                elif db_name == DDL_DATABASE_NAME:
                    create_ddl_design_document(db)
                elif db_name == AUDIT_DATABASE_NAME:  # ✅ NEW
                    create_audit_design_document(db)
                else:
                    logger.debug(f"ℹ️ No design document template for database: {db_name}")
                    
            else:
                raise ValueError(f"Database '{db_name}' does not exist and create_if_not_exists=False")
                
        except Exception as db_error:
            # Handle various database-related errors
            error_str = str(db_error).lower()
            
            if "already exists" in error_str or "file_exists" in error_str:
                # Database exists but initial access failed - retry
                try:
                    db = server[db_name]
                    logger.debug(f"✅ Connected to existing database after retry: {db_name}")
                except Exception as retry_error:
                    logger.error(f"❌ Failed to connect to database after retry: {retry_error}")
                    raise ConnectionError(f"Database access failed: {retry_error}")
                    
            elif "unauthorized" in error_str or "401" in error_str:
                raise ConnectionError(f"Insufficient permissions to access/create database '{db_name}' with user '{COUCHDB_USER}'")
                
            elif "forbidden" in error_str or "403" in error_str:
                raise ConnectionError(f"Access forbidden to database '{db_name}'. Check user permissions.")
                
            else:
                logger.error(f"❌ Database operation failed: {db_error}")
                raise ConnectionError(f"Database operation failed: {db_error}")
        
        # ✅ VALIDATION: Verify database access
        try:
            db_info = db.info()
            logger.debug(f"✅ Database info retrieved: {db_info.get('doc_count', 0)} documents")
        except Exception as info_error:
            logger.warning(f"⚠️ Could not retrieve database info: {info_error}")
        
        return db
        
    except ConnectionError:
        # Re-raise ConnectionError as-is
        raise
    except Exception as unexpected_error:
        logger.error(f"❌ Unexpected CouchDB error: {unexpected_error}")
        raise ConnectionError(f"Unexpected database error: {unexpected_error}")

def get_transaction_database() -> Database:
    """✅ Get transaction tracking database connection"""
    return get_couchdb_connection(TRANSACTION_DATABASE_NAME, create_if_not_exists=True)

def get_ddl_database() -> Database:
    """✅ Get DDL storage database connection"""
    return get_couchdb_connection(DDL_DATABASE_NAME, create_if_not_exists=True)

def get_audit_database() -> couchdb.Database:
    """✅ NEW: Get audit tracking database connection"""
    return get_couchdb_connection(AUDIT_DATABASE_NAME, create_if_not_exists=True)

def create_transaction_design_document(db: couchdb.Database):
    """✅ Create comprehensive design document for transaction management"""
    try:
        design_doc_id = '_design/transactions'
        
        # Check if design document already exists
        try:
            existing_doc = db[design_doc_id]
            logger.debug("✅ Transaction design document already exists")
            return
        except:
            logger.info("🏗️ Creating transaction design document...")
        
        design_doc = {
            "_id": design_doc_id,
            "language": "javascript",
            "views": {
                "by_transaction_id": {
                    "map": """
                    function(doc) {
                        if (doc.transaction_id) {
                            emit(doc.transaction_id, {
                                schema_name: doc.source_schema,
                                target_schema: doc.target_schema,
                                source_type: doc.source_type,
                                migration_path: doc.migration_path,
                                created_at: doc.created_at,
                                exists: doc.exists || false
                            });
                        }
                    }
                    """
                },
                "by_schema_source": {
                    "map": """
                    function(doc) {
                        if (doc.source_schema && doc.source_type) {
                            emit([doc.source_type, doc.source_schema], {
                                transaction_id: doc.transaction_id,
                                target_schema: doc.target_schema,
                                migration_path: doc.migration_path,
                                created_at: doc.created_at
                            });
                        }
                    }
                    """
                },
                "by_migration_path": {
                    "map": """
                    function(doc) {
                        if (doc.migration_path && doc.transaction_id) {
                            emit(doc.migration_path, {
                                transaction_id: doc.transaction_id,
                                source_type: doc.source_type,
                                source_schema: doc.source_schema,
                                target_schema: doc.target_schema,
                                created_at: doc.created_at
                            });
                        }
                    }
                    """
                },
                "by_target_schema": {
                    "map": """
                    function(doc) {
                        if (doc.target_schema && doc.transaction_id) {
                            emit([doc.target_schema, doc.source_type], {
                                transaction_id: doc.transaction_id,
                                source_schema: doc.source_schema,
                                migration_path: doc.migration_path,
                                created_at: doc.created_at
                            });
                        }
                    }
                    """
                },
                "by_date_created": {
                    "map": """
                    function(doc) {
                        if (doc.created_at && doc.transaction_id) {
                            emit(doc.created_at, {
                                transaction_id: doc.transaction_id,
                                migration_path: doc.migration_path,
                                source_type: doc.source_type
                            });
                        }
                    }
                    """
                },
                "active_transactions": {
                    "map": """
                    function(doc) {
                        if (doc.transaction_id && doc.migration_path) {
                            var now = new Date();
                            var created = new Date(doc.created_at);
                            var age_hours = (now - created) / (1000 * 60 * 60);
                            
                            if (age_hours <= 24) {
                                emit(doc.created_at, {
                                    transaction_id: doc.transaction_id,
                                    migration_path: doc.migration_path,
                                    age_hours: age_hours
                                });
                            }
                        }
                    }
                    """
                }
            }
        }
        
        # Save design document
        doc_id_saved, doc_rev_saved = db.save(design_doc)
        logger.info(f"✅ Created transaction design document: {doc_id_saved}")
        
    except Exception as design_error:
        logger.error(f"❌ Failed to create transaction design document: {design_error}")
        # Don't raise exception - design documents are for optimization, not critical functionality

def create_ddl_design_document(db: couchdb.Database):
    """✅ Create comprehensive design document for DDL storage"""
    try:
        design_doc_id = '_design/ddl'
        
        # Check if design document already exists
        try:
            existing_doc = db[design_doc_id]
            logger.debug("✅ DDL design document already exists")
            return
        except:
            logger.info("🏗️ Creating DDL design document...")
        
        design_doc = {
            "_id": design_doc_id,
            "language": "javascript", 
            "views": {
                "by_transaction_id": {
                    "map": """
                    function(doc) {
                        if (doc.transaction_id && doc.object_name) {
                            emit(doc.transaction_id, {
                                object_name: doc.object_name,
                                object_type: doc.object_type,
                                ddl_type: doc.ddl_type,
                                schema_name: doc.schema_name,
                                target_schema: doc.target_schema,
                                file_path: doc.file_path,
                                generated_at: doc.generated_at
                            });
                        }
                    }
                    """
                },
                "by_migration_path": {
                    "map": """
                    function(doc) {
                        if (doc.migration_path && doc.object_type) {
                            emit([doc.migration_path, doc.object_type], {
                                object_name: doc.object_name,
                                ddl_type: doc.ddl_type,
                                file_path: doc.file_path,
                                file_size_bytes: doc.file_size_bytes,
                                generated_at: doc.generated_at
                            });
                        }
                    }
                    """
                },
                "by_object_type": {
                    "map": """
                    function(doc) {
                        if (doc.object_type && doc.source_type && doc.schema_name) {
                            emit([doc.source_type, doc.schema_name, doc.object_type], {
                                object_name: doc.object_name,
                                ddl_type: doc.ddl_type,
                                target_schema: doc.target_schema,
                                file_path: doc.file_path,
                                transaction_id: doc.transaction_id
                            });
                        }
                    }
                    """
                },
                "by_schema_object": {
                    "map": """
                    function(doc) {
                        if (doc.schema_name && doc.object_name && doc.object_type) {
                            emit([doc.schema_name, doc.object_type, doc.object_name], {
                                ddl_type: doc.ddl_type,
                                source_type: doc.source_type,
                                target_schema: doc.target_schema,
                                file_path: doc.file_path,
                                transaction_id: doc.transaction_id,
                                generated_at: doc.generated_at
                            });
                        }
                    }
                    """
                },
                "by_date_generated": {
                    "map": """
                    function(doc) {
                        if (doc.generated_at) {
                            emit(doc.generated_at, {
                                object_name: doc.object_name,
                                object_type: doc.object_type,
                                migration_path: doc.migration_path,
                                transaction_id: doc.transaction_id
                            });
                        }
                    }
                    """
                },
                "source_ddl": {
                    "map": """
                    function(doc) {
                        if (doc.ddl_type === 'source' && doc.object_name) {
                            emit([doc.source_type, doc.schema_name, doc.object_type], {
                                object_name: doc.object_name,
                                file_path: doc.file_path,
                                transaction_id: doc.transaction_id,
                                generated_at: doc.generated_at
                            });
                        }
                    }
                    """
                },
                "target_ddl": {
                    "map": """
                    function(doc) {
                        if (doc.ddl_type === 'target' && doc.object_name) {
                            emit([doc.source_type, doc.target_schema, doc.object_type], {
                                object_name: doc.object_name,
                                file_path: doc.file_path,
                                transaction_id: doc.transaction_id,
                                generated_at: doc.generated_at
                            });
                        }
                    }
                    """
                }
            }
        }
        
        # Save design document
        doc_id_saved, doc_rev_saved = db.save(design_doc)
        logger.info(f"✅ Created DDL design document: {doc_id_saved}")
        
    except Exception as design_error:
        logger.error(f"❌ Failed to create DDL design document: {design_error}")
        # Don't raise exception - design documents are for optimization

def create_audit_design_document(db: couchdb.Database):
    """✅ NEW: Create comprehensive design document for audit tracking"""
    try:
        design_doc_id = '_design/audit'
        
        # Check if design document already exists
        try:
            existing_doc = db[design_doc_id]
            logger.debug("✅ Audit design document already exists")
            return
        except:
            logger.info("🏗️ Creating audit design document...")
        
        design_doc = {
            "_id": design_doc_id,
            "language": "javascript",
            "views": {
                "by_migration_path": {
                    "map": """
                    function(doc) {
                        if (doc._id && doc._id.startsWith('AUDIT_') && doc.migration_path) {
                            emit(doc.migration_path, {
                                status: doc.status,
                                transaction_id: doc.transaction_id,
                                progress: doc.progress,
                                created_at: doc.created_at,
                                last_updated: doc.last_updated
                            });
                        }
                    }
                    """
                },
                "by_transaction_id": {
                    "map": """
                    function(doc) {
                        if (doc._id && doc._id.startsWith('AUDIT_') && doc.transaction_id) {
                            emit(doc.transaction_id, {
                                migration_path: doc.migration_path,
                                status: doc.status,
                                progress: doc.progress,
                                source_type: doc.source_type,
                                source_schema: doc.source_schema,
                                target_schema: doc.target_schema,
                                last_updated: doc.last_updated
                            });
                        }
                    }
                    """
                },
                "by_status": {
                    "map": """
                    function(doc) {
                        if (doc._id && doc._id.startsWith('AUDIT_') && doc.status) {
                            emit([doc.status, doc.last_updated], {
                                migration_path: doc.migration_path,
                                transaction_id: doc.transaction_id,
                                progress: doc.progress,
                                source_type: doc.source_type
                            });
                        }
                    }
                    """
                },
                "by_source_schema": {
                    "map": """
                    function(doc) {
                        if (doc._id && doc._id.startsWith('AUDIT_') && doc.source_schema) {
                            emit([doc.source_type, doc.source_schema], {
                                migration_path: doc.migration_path,
                                transaction_id: doc.transaction_id,
                                status: doc.status,
                                target_schema: doc.target_schema,
                                last_updated: doc.last_updated
                            });
                        }
                    }
                    """
                },
                "active_migrations": {
                    "map": """
                    function(doc) {
                        if (doc._id && doc._id.startsWith('AUDIT_') && doc.status === 'in_progress') {
                            var now = new Date();
                            var lastUpdated = new Date(doc.last_updated);
                            var minutesSinceUpdate = (now - lastUpdated) / (1000 * 60);
                            
                            emit(doc.last_updated, {
                                migration_path: doc.migration_path,
                                transaction_id: doc.transaction_id,
                                progress: doc.progress,
                                minutes_since_update: minutesSinceUpdate
                            });
                        }
                    }
                    """
                }
            }
        }
        
        # Save design document
        doc_id_saved, doc_rev_saved = db.save(design_doc)
        logger.info(f"✅ Created audit design document: {doc_id_saved}")
        
    except Exception as design_error:
        logger.error(f"❌ Failed to create audit design document: {design_error}")
        # Don't raise exception - design documents are for optimization

def get_couchdb_server() -> couchdb.Server:
    """✅ Get CouchDB server connection (without database) with environment configuration"""
    try:
        server = couchdb.Server(COUCHDB_URL)
        
        # Test server connection
        version_info = server.version()
        logger.debug(f"✅ CouchDB server connected - Version: {version_info}")
        
        return server
        
    except Exception as server_error:
        logger.error(f"❌ CouchDB server connection failed: {server_error}")
        raise ConnectionError(f"CouchDB server connection failed: {server_error}")

def test_couchdb_connection(database_name: Optional[str] = None) -> Dict[str, Any]:
    """✅ ENHANCED: Test CouchDB connection with detailed diagnostics"""
    test_db = database_name or TRANSACTION_DATABASE_NAME
    
    try:
        # Test server connection first
        server = get_couchdb_server()
        server_version = server.version()
        
        # Test database connection
        db = get_couchdb_connection(test_db, create_if_not_exists=False)
        db_info = db.info()
        
        return {
            "status": "healthy",
            "database": db.name,
            "server_version": server_version,
            "document_count": db_info.get('doc_count', 0),
            "database_size_bytes": db_info.get('data_size', 0),
            "database_disk_size_bytes": db_info.get('disk_size', 0),
            "update_seq": db_info.get('update_seq', 0),
            "connection_url": COUCHDB_URL.replace(COUCHDB_PASSWORD, '***'),
            "username": COUCHDB_USER,
            "test_timestamp": datetime.utcnow().isoformat()
        }
        
    except Exception as test_error:
        return {
            "status": "unhealthy",
            "database": test_db,
            "error": str(test_error),
            "connection_url": COUCHDB_URL.replace(COUCHDB_PASSWORD, '***'),
            "username": COUCHDB_USER,
            "test_timestamp": datetime.utcnow().isoformat()
        }

def list_databases() -> List[str]:
    """✅ ENHANCED: List all databases with error handling"""
    try:
        server = get_couchdb_server()
        databases = list(server)
        
        logger.debug(f"📋 Found {len(databases)} databases")
        return databases
        
    except Exception as list_error:
        logger.error(f"❌ Failed to list databases: {list_error}")
        raise ConnectionError(f"Failed to list databases: {list_error}")

def test_all_databases() -> Dict[str, Dict[str, Any]]:
    """✅ COMPREHENSIVE: Test transaction, DDL, and audit databases"""
    return {
        "transaction_database": test_couchdb_connection(TRANSACTION_DATABASE_NAME),
        "ddl_database": test_couchdb_connection(DDL_DATABASE_NAME),
        "audit_database": test_couchdb_connection(AUDIT_DATABASE_NAME)  
    }

def get_database_info() -> Dict[str, Any]:
    """✅ NEW: Get comprehensive database information"""
    try:
        server = get_couchdb_server()
        all_databases = list_databases()
        
        info = {
            "server_info": {
                "version": server.version(),
                "url": COUCHDB_URL.replace(COUCHDB_PASSWORD, '***'),
                "username": COUCHDB_USER,
                "total_databases": len(all_databases)
            },
            "configured_databases": {
                "transaction_database": TRANSACTION_DATABASE_NAME,
                "ddl_database": DDL_DATABASE_NAME,
                "audit_database": AUDIT_DATABASE_NAME  # ✅ NEW
            },
            "database_status": test_all_databases(),
            "all_databases": all_databases,
            "timestamp": datetime.utcnow().isoformat()
        }
        
        return info
        
    except Exception as info_error:
        return {
            "error": str(info_error),
            "timestamp": datetime.utcnow().isoformat()
        }

def cleanup_old_documents(database_name: str, older_than_days: int = 30) -> Dict[str, Any]:
    """✅ NEW: Cleanup old documents in specified database"""
    try:
        from datetime import datetime, timedelta
        
        db = get_couchdb_connection(database_name, create_if_not_exists=False)
        cutoff_date = (datetime.utcnow() - timedelta(days=older_than_days)).isoformat()
        
        # Get old documents
        if database_name == TRANSACTION_DATABASE_NAME:
            results = db.view('_design/transactions/by_date_created', 
                            endkey=cutoff_date, include_docs=True)
        elif database_name == DDL_DATABASE_NAME:
            results = db.view('_design/ddl/by_date_generated',
                            endkey=cutoff_date, include_docs=True)
        elif database_name == AUDIT_DATABASE_NAME:  # ✅ NEW
            # Get old audit documents
            results = []
            for row in db.view('_all_docs', include_docs=True):
                if row.id.startswith('AUDIT_'):
                    doc = row.doc
                    if doc.get('created_at', '') < cutoff_date:
                        results.append(row)
        else:
            # Generic cleanup for other databases
            results = db.view('_all_docs', include_docs=True)
            
        deleted_count = 0
        errors = []
        
        for row in results:
            if row.id.startswith('_design/'):
                continue
                
            try:
                db.delete(row.doc)
                deleted_count += 1
            except Exception as delete_error:
                errors.append(f"Failed to delete {row.id}: {delete_error}")
        
        logger.info(f"🧹 Cleanup completed for {database_name}: {deleted_count} documents deleted")
        
        return {
            "database": database_name,
            "deleted_count": deleted_count,
            "cutoff_date": cutoff_date,
            "errors": errors,
            "timestamp": datetime.utcnow().isoformat()
        }
        
    except Exception as cleanup_error:
        logger.error(f"❌ Cleanup failed for {database_name}: {cleanup_error}")
        return {
            "error": str(cleanup_error),
            "database": database_name,
            "timestamp": datetime.utcnow().isoformat()
        }
