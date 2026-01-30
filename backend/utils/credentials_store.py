# utils/credentials_store.py
"""
CouchDB-based credentials storage for secure credential management.
Migrated from JSON file storage to encrypted CouchDB storage.
"""

import logging
import os
from typing import Dict, Optional
from datetime import datetime
from connections.get_couchdb_connection import get_couchdb_connection
from utils.helper.decryption import decrypt_aes

logger = logging.getLogger(__name__)

# Get credentials database name from environment
CREDENTIALS_DATABASE = os.getenv('COUCHDB_CREDENTIALS_DATABASE', 'migration_credentials')


def get_credentials_database():
    """Get CouchDB credentials database connection"""
    return get_couchdb_connection(CREDENTIALS_DATABASE, create_if_not_exists=True)


def create_credentials_design_document(db):
    """Create design document for credentials views"""
    try:
        design_doc_id = '_design/credentials'
        
        # Check if design document already exists
        try:
            existing_doc = db[design_doc_id]
            logger.debug("✅ Credentials design document already exists")
            return
        except:
            logger.info("🏗️ Creating credentials design document...")
        
        design_doc = {
            "_id": design_doc_id,
            "language": "javascript",
            "views": {
                "by_key": {
                    "map": """
                    function(doc) {
                        if (doc.key && doc.doc_type === 'credentials') {
                            emit(doc.key, {
                                source_type: doc.source_type,
                                target_type: doc.target_type,
                                created_at: doc.created_at,
                                updated_at: doc.updated_at
                            });
                        }
                    }
                    """
                },
                "by_source_type": {
                    "map": """
                    function(doc) {
                        if (doc.source_type && doc.doc_type === 'credentials') {
                            emit(doc.source_type, {
                                key: doc.key,
                                target_type: doc.target_type,
                                created_at: doc.created_at
                            });
                        }
                    }
                    """
                },
                "all_credentials": {
                    "map": """
                    function(doc) {
                        if (doc.doc_type === 'credentials') {
                            emit(doc.created_at, {
                                key: doc.key,
                                source_type: doc.source_type,
                                target_type: doc.target_type
                            });
                        }
                    }
                    """
                }
            }
        }
        
        db.save(design_doc)
        logger.info(f"✅ Created credentials design document")
        
    except Exception as design_error:
        logger.error(f"❌ Failed to create credentials design document: {design_error}")


def save_credentials(source: str, target: str, source_creds: Dict, target_creds: Dict) -> None:
    """
    Save encrypted credentials to CouchDB.
    
    Args:
        source: Source database type (e.g., 'oracle', 'mssql')
        target: Target database type (e.g., 'db2')
        source_creds: Source database credentials (already encrypted)
        target_creds: Target database credentials (already encrypted, may include ssl_cert)
    
    Note:
        - Passwords are encrypted
        - SSL certificates are stored as-is (not encrypted) with filename and content
        - Certificate content overwrites any existing certificate
    """
    try:
        db = get_credentials_database()
        
        # Ensure design document exists
        create_credentials_design_document(db)
        
        key = f"{source}_to_{target}"
        doc_id = f"CREDS_{key}"
        
        # Check if document already exists
        try:
            existing_doc = db[doc_id]
            doc = existing_doc
            doc['updated_at'] = datetime.utcnow().isoformat()
            logger.info(f"📝 Updating existing credentials for {key}")
        except:
            doc = {
                "_id": doc_id,
                "doc_type": "credentials",
                "key": key,
                "created_at": datetime.utcnow().isoformat(),
                "updated_at": datetime.utcnow().isoformat()
            }
            logger.info(f"📝 Creating new credentials for {key}")
        
        # Store credentials (already encrypted from frontend)
        doc["source"] = source_creds
        doc["target"] = target_creds
        doc["source_type"] = source
        doc["target_type"] = target
        
        # Log certificate storage if present
        if target_creds.get("ssl_cert"):
            cert_info = target_creds["ssl_cert"]
            if isinstance(cert_info, dict) and "filename" in cert_info:
                logger.info(f"📜 Storing SSL certificate: {cert_info['filename']}")
        
        db.save(doc)
        logger.info(f"✅ Credentials saved successfully to CouchDB for {key}")
        
    except Exception as e:
        logger.error(f"❌ Failed to save credentials to CouchDB: {e}")
        raise Exception(f"Failed to save credentials: {str(e)}")


def load_all_credentials() -> Dict:
    """
    Load all credentials from CouchDB.
    
    Returns:
        Dictionary of all credentials keyed by migration path
    """
    try:
        db = get_credentials_database()
        
        # Ensure design document exists
        create_credentials_design_document(db)
        
        all_creds = {}
        
        # Query all credentials documents
        for row in db.view('_design/credentials/all_credentials', include_docs=True):
            doc = row.doc
            key = doc.get('key')
            if key:
                all_creds[key] = {
                    "source": doc.get('source', {}),
                    "target": doc.get('target', {}),
                    "source_type": doc.get('source_type'),
                    "target_type": doc.get('target_type')
                }
        
        logger.debug(f"📋 Loaded {len(all_creds)} credential sets from CouchDB")
        return all_creds
        
    except Exception as e:
        logger.error(f"❌ Failed to load credentials from CouchDB: {e}")
        return {}


def load_credentials(key: Optional[str] = None) -> Dict:
    """
    Load credentials for a specific key or all credentials.
    
    Args:
        key: Optional migration path key (e.g., 'oracle_to_db2')
    
    Returns:
        Credentials dictionary
    """
    data = load_all_credentials()
    if key:
        return data.get(key, {})
    return data


def decrypt_creds(creds_dict: Dict) -> Dict:
    """
    Decrypt all sensitive fields in a credentials dictionary.
    
    Args:
        creds_dict: Dictionary containing encrypted credentials
    
    Returns:
        Dictionary with decrypted credentials
    
    Note:
        - Only username and password are decrypted
        - SSL certificate content is NOT encrypted and is passed through as-is
    """
    decrypted = {}
    for k, v in creds_dict.items():
        if k in ("user", "username", "password") and isinstance(v, str):
            try:
                decrypted[k] = decrypt_aes(v)
            except Exception as e:
                logger.warning(f"⚠️ Failed to decrypt field '{k}': {e}")
                decrypted[k] = v
        else:
            # Pass through non-encrypted fields (including ssl_cert)
            decrypted[k] = v
    return decrypted


def get_credentials(key: str) -> Optional[Dict]:
    """
    Get credentials for a specific migration path with decryption.
    
    Args:
        key: Migration path key (e.g., 'oracle_to_db2')
    
    Returns:
        Decrypted credentials dictionary or None if not found
    """
    try:
        db = get_credentials_database()
        doc_id = f"CREDS_{key}"
        
        try:
            doc = db[doc_id]
        except:
            logger.debug(f"ℹ️ No credentials found for key: {key}")
            return None
        
        # Copy and decrypt credentials
        creds = {
            "source": decrypt_creds(doc.get('source', {})),
            "target": decrypt_creds(doc.get('target', {})),
            "source_type": doc.get('source_type'),
            "target_type": doc.get('target_type')
        }
        
        logger.debug(f"✅ Retrieved and decrypted credentials for {key}")
        return creds
        
    except Exception as e:
        logger.error(f"❌ Failed to get credentials for {key}: {e}")
        return None


def clear_credentials() -> None:
    """
    Clear all credentials from CouchDB.
    Deletes all credential documents.
    """
    try:
        db = get_credentials_database()
        
        deleted_count = 0
        errors = []
        
        # Get all credential documents
        for row in db.view('_all_docs', include_docs=True):
            if row.id.startswith('CREDS_'):
                try:
                    db.delete(row.doc)
                    deleted_count += 1
                except Exception as delete_error:
                    errors.append(f"Failed to delete {row.id}: {delete_error}")
        
        if errors:
            logger.warning(f"⚠️ Cleared {deleted_count} credentials with {len(errors)} errors")
            raise Exception(f"Partial clear: {len(errors)} errors occurred")
        else:
            logger.info(f"✅ Cleared all {deleted_count} credential sets from CouchDB")
            
    except Exception as e:
        logger.error(f"❌ Failed to clear credentials: {e}")
        raise


def get_migration_credentials(source_type: str) -> Optional[Dict]:
    """
    Get migration credentials for a specific source type.
    
    Args:
        source_type: Source database type (e.g., 'oracle', 'mssql')
    
    Returns:
        Decrypted credentials dictionary or None
    """
    key = f"{source_type}_to_db2"
    return get_credentials(key)


def get_validated_source_credentials(source_type: str) -> Dict:
    """
    Load and validate credentials for the given source type.
    
    Args:
        source_type: Source database type (e.g., 'oracle', 'mssql')
    
    Returns:
        Validated source credentials dictionary
    
    Raises:
        Exception: If credentials are missing or invalid
    """
    credentials_entry = get_migration_credentials(source_type)
    
    if not credentials_entry or "source" not in credentials_entry:
        raise Exception(
            f"No stored {source_type.title()} credentials found. Please configure them first."
        )
    
    actual_source_type = credentials_entry.get("source_type", "unknown")
    if actual_source_type.lower() != source_type.lower():
        raise Exception(
            f"Stored credentials are for {actual_source_type}, not {source_type.title()}. "
            f"Please provide valid {source_type.title()} credentials."
        )
    
    # Validate required parameters
    required_fields = {
        "oracle": ["user", "password", "host", "port"],
        "mssql": ["server", "database", "user", "password"]
    }
    
    required_params = required_fields.get(source_type, [])
    source_creds = credentials_entry["source"]
    missing = [param for param in required_params if not source_creds.get(param)]
    
    if missing:
        raise Exception(f"Missing required {source_type.title()} parameters: {missing}")
    
    return source_creds


# Initialize credentials database on import
try:
    db = get_credentials_database()
    create_credentials_design_document(db)
    logger.info("✅ Credentials store initialized with CouchDB")
except Exception as init_error:
    logger.error(f"❌ Failed to initialize credentials store: {init_error}")


if __name__ == "__main__":
    # Manual test
    print("Testing CouchDB credentials store...")
    print("Credentials database:", CREDENTIALS_DATABASE)
    
    try:
        creds = get_migration_credentials("mssql")
        print("DECRYPTED MSSQL MIGRATION CREDENTIALS:")
        print(creds)
    except Exception as e:
        print(f"Error loading MSSQL credentials: {e}")
    
    try:
        creds = get_migration_credentials("oracle")
        print("DECRYPTED ORACLE MIGRATION CREDENTIALS:")
        print(creds)
    except Exception as e:
        print(f"Error loading Oracle credentials: {e}")

# Made with Bob
