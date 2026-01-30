# routes/couchdb/transaction_management.py

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
import logging
import uuid
from datetime import datetime

# ✅ Use shared CouchDB connection
from connections.get_couchdb_connection import get_couchdb_connection, test_couchdb_connection

logger = logging.getLogger(__name__)
router = APIRouter()

class TransactionRequest(BaseModel):
    schema_name: str      # Source schema name
    source_type: str      # "oracle" or "mssql"
    target_schema: str    # ✅ FIXED: Target schema name (REQUIRED)

class TransactionResponse(BaseModel):
    transaction_id: str
    schema_name: str      # Source schema
    source_type: str
    target_schema: str    # ✅ FIXED: Target schema
    created_at: str
    exists: bool          # True if transaction ID already existed, False if newly created
    document_id: str
    migration_path: str   # ✅ NEW: Human-readable migration path

def validate_source_type(source_type: str) -> str:
    """✅ Validate and normalize source type"""
    if not source_type:
        raise HTTPException(status_code=400, detail="Source type cannot be empty")
    
    source_type_lower = source_type.strip().lower()
    if source_type_lower not in ['oracle', 'mssql']:
        raise HTTPException(status_code=400, detail=f"Unsupported source type '{source_type}'. Supported: oracle, mssql")
    return source_type_lower

def validate_schema_name(schema_name: str) -> str:
    """✅ Validate schema name"""
    if not schema_name or not schema_name.strip():
        raise HTTPException(status_code=400, detail="Schema name cannot be empty")
    
    schema_name = schema_name.strip()
    if not schema_name.replace('_', '').replace('-', '').isalnum():
        raise HTTPException(status_code=400, detail="Schema name can only contain letters, numbers, underscores, and hyphens")
    
    return schema_name

def generate_transaction_id(source_type: str, source_schema: str, target_schema: str) -> str:
    """✅ FIXED: Generate unique transaction ID including migration path"""
    timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    unique_id = str(uuid.uuid4()).replace('-', '').upper()[:8]
    
    # Create migration path identifier
    migration_path = f"{source_type.upper()}_{source_schema.upper()}_TO_{target_schema.upper()}"
    
    return f"MIGRATION_{migration_path}_{timestamp}_{unique_id}"

def create_document_id(source_type: str, source_schema: str, target_schema: str) -> str:
    """✅ FIXED: Create unique document ID including target schema"""
    # Format: oracle_maximo_to_max1, mssql_maximo_to_maximo
    safe_source = source_type.lower().replace(' ', '_')
    safe_source_schema = source_schema.lower().replace(' ', '_')
    safe_target_schema = target_schema.lower().replace(' ', '_')
    return f"{safe_source}_{safe_source_schema}_to_{safe_target_schema}"

def create_migration_path(source_type: str, source_schema: str, target_schema: str) -> str:
    """✅ NEW: Create human-readable migration path"""
    return f"{source_type.upper()}.{source_schema.upper()} → DB2.{target_schema.upper()}"

@router.post("/create-transaction", response_model=TransactionResponse)
async def create_schema_transaction(request: TransactionRequest):
    """
    🎯 CREATE OR GET TRANSACTION ID FOR SCHEMA MIGRATION
    
    ✅ FIXED: Now includes target schema to prevent conflicts
    """
    
    try:
        # Validate input
        source_type = validate_source_type(request.source_type)
        source_schema = validate_schema_name(request.schema_name)
        target_schema = validate_schema_name(request.target_schema)  # ✅ NEW
        
        migration_path = create_migration_path(source_type, source_schema, target_schema)
        logger.info(f"🎯 Transaction ID request: {migration_path}")
        
        # ✅ FIXED: Better CouchDB connection error handling
        try:
            db = get_couchdb_connection()
        except Exception as e:
            logger.error(f"❌ CouchDB connection failed: {e}")
            raise HTTPException(status_code=503, detail=f"Database connection failed: {e}")
        
        # ✅ FIXED: Create compound document ID including target schema
        doc_id = create_document_id(source_type, source_schema, target_schema)
        logger.debug(f"🔍 Looking for document ID: {doc_id}")
        
        # Check if transaction already exists
        existing_doc = None
        try:
            existing_doc = db[doc_id]
            logger.info(f"✅ Found existing transaction: {existing_doc['transaction_id']}")
        except Exception as doc_error:
            # ✅ FIXED: Better handling of CouchDB not found errors
            error_str = str(doc_error).lower()
            logger.debug(f"🔍 Document lookup error: {doc_error}")
            
            # Check if it's a "document not found" error (various formats CouchDB might return)
            is_not_found = (
                "not_found" in error_str or 
                "not found" in error_str or
                "missing" in error_str or
                "404" in error_str or
                doc_error.__class__.__name__ == "ResourceNotFound" or
                (isinstance(doc_error, tuple) and len(doc_error) == 2 and doc_error[0] == "not_found")
            )
            
            if not is_not_found:
                # Some other database error that's not "not found"
                logger.error(f"❌ Unexpected database error: {doc_error}")
                raise HTTPException(status_code=500, detail=f"Database operation failed: {doc_error}")
            
            # Document not found is expected for new transactions - continue to create new one
            logger.debug(f"🔍 Document not found (expected for new transaction): {doc_id}")
        
        if existing_doc:
            # ✅ EXISTING TRANSACTION FOUND
            # Update last accessed
            existing_doc['last_accessed'] = datetime.utcnow().isoformat()
            try:
                db.save(existing_doc)
                logger.debug(f"✅ Updated last_accessed for existing transaction")
            except Exception as save_error:
                logger.warning(f"⚠️ Failed to update last_accessed: {save_error}")
                # Don't fail the entire request if we can't update timestamp
            
            return TransactionResponse(
                transaction_id=existing_doc['transaction_id'],
                schema_name=existing_doc['source_schema'],      # ✅ FIXED: Renamed field
                source_type=existing_doc['source_type'],
                target_schema=existing_doc['target_schema'],    # ✅ NEW
                created_at=existing_doc['created_at'],
                exists=True,
                document_id=doc_id,
                migration_path=existing_doc.get('migration_path', migration_path)  # ✅ NEW
            )
        else:
            # ✅ CREATE NEW TRANSACTION
            transaction_id = generate_transaction_id(source_type, source_schema, target_schema)  # ✅ FIXED
            current_time = datetime.utcnow().isoformat()
            
            logger.info(f"🆕 Creating new transaction: {transaction_id}")
            
            # ✅ FIXED: Create document structure with target schema
            new_doc = {
                "_id": doc_id,
                "transaction_id": transaction_id,
                "source_schema": source_schema,    # ✅ RENAMED: More explicit
                "target_schema": target_schema,    # ✅ NEW
                "source_type": source_type,
                "migration_path": migration_path,  # ✅ NEW: Human-readable path
                "created_at": current_time,
                "last_accessed": current_time
            }
            
            try:
                # Save to CouchDB
                doc_id_saved, doc_rev = db.save(new_doc)
                logger.info(f"✅ Created new transaction: {transaction_id} for {migration_path}")
                logger.debug(f"✅ Document saved: ID={doc_id_saved}, Rev={doc_rev}")
                
                return TransactionResponse(
                    transaction_id=transaction_id,
                    schema_name=source_schema,
                    source_type=source_type,
                    target_schema=target_schema,    # ✅ NEW
                    created_at=current_time,
                    exists=False,
                    document_id=doc_id,
                    migration_path=migration_path   # ✅ NEW
                )
            except Exception as save_error:
                logger.error(f"❌ Failed to save new transaction: {save_error}")
                raise HTTPException(status_code=500, detail=f"Failed to save transaction: {save_error}")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Transaction creation failed: {e}")
        raise HTTPException(status_code=500, detail=f"Transaction creation failed: {e}")

@router.get("/transaction/{transaction_id}")
async def get_transaction_basic_info(transaction_id: str):
    """✅ FIXED: Get basic transaction info with target schema support"""
    try:
        if not transaction_id.strip():
            raise HTTPException(status_code=400, detail="Transaction ID cannot be empty")
        
        db = get_couchdb_connection()
        
        # Query by transaction ID using view
        try:
            results = db.view('_design/transactions/by_transaction_id', key=transaction_id, include_docs=True)
            
            if len(results) == 0:
                raise HTTPException(status_code=404, detail=f"Transaction not found: {transaction_id}")
            
            doc = results.rows[0].doc
            
            return {
                "transaction_id": doc['transaction_id'],
                "schema_name": doc.get('source_schema', doc.get('schema')),  # ✅ BACKWARD COMPATIBILITY
                "source_type": doc['source_type'],
                "target_schema": doc.get('target_schema'),                   # ✅ NEW
                "migration_path": doc.get('migration_path'),                 # ✅ NEW
                "created_at": doc['created_at'],
                "last_accessed": doc.get('last_accessed'),
                "exists": True
            }
        except Exception as view_error:
            # If view doesn't work, try direct document access
            logger.warning(f"⚠️ View query failed, trying direct access: {view_error}")
            
            # Try to find document by searching all docs
            all_results = db.view('_all_docs', include_docs=True)
            for row in all_results:
                if not row.id.startswith('_design/'):
                    doc = row.doc
                    if doc.get('transaction_id') == transaction_id:
                        return {
                            "transaction_id": doc['transaction_id'],
                            "schema_name": doc.get('source_schema', doc.get('schema')),
                            "source_type": doc['source_type'],
                            "target_schema": doc.get('target_schema'),
                            "migration_path": doc.get('migration_path'),
                            "created_at": doc['created_at'],
                            "last_accessed": doc.get('last_accessed'),
                            "exists": True
                        }
            
            raise HTTPException(status_code=404, detail=f"Transaction not found: {transaction_id}")
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to get transaction: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get transaction: {e}")

@router.get("/transaction-by-schema/{source_type}/{schema_name}/{target_schema}")
async def get_transaction_by_migration_path(source_type: str, schema_name: str, target_schema: str):
    """✅ FIXED: Get transaction by complete migration path"""
    try:
        source_type = validate_source_type(source_type)
        schema_name = validate_schema_name(schema_name)
        target_schema = validate_schema_name(target_schema)
        
        db = get_couchdb_connection()
        
        # ✅ FIXED: Use complete document ID with target schema
        doc_id = create_document_id(source_type, schema_name, target_schema)
        migration_path = create_migration_path(source_type, schema_name, target_schema)
        
        try:
            doc = db[doc_id]
            return {
                "exists": True,
                "transaction_id": doc['transaction_id'],
                "schema_name": doc.get('source_schema', doc.get('schema')),
                "source_type": doc['source_type'],
                "target_schema": doc.get('target_schema'),
                "migration_path": doc.get('migration_path', migration_path),
                "created_at": doc['created_at'],
                "last_accessed": doc.get('last_accessed')
            }
        except:
            return {
                "exists": False,
                "message": f"No transaction found for {migration_path}"
            }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to get transaction by migration path: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get transaction: {e}")

# ✅ BACKWARD COMPATIBILITY: Keep old endpoint but mark as deprecated
@router.get("/transaction-by-schema/{source_type}/{schema_name}")
async def get_transaction_by_schema_deprecated(source_type: str, schema_name: str):
    """✅ DEPRECATED: Get transaction by schema + source_type (may return multiple results)"""
    try:
        source_type = validate_source_type(source_type)
        schema_name = validate_schema_name(schema_name)
        
        db = get_couchdb_connection()
        
        # Search for all documents that match the source pattern
        all_results = db.view('_all_docs', include_docs=True)
        matching_transactions = []
        
        for row in all_results:
            if not row.id.startswith('_design/'):
                doc = row.doc
                if (doc.get('source_type') == source_type and 
                    doc.get('source_schema', doc.get('schema')) == schema_name):
                    matching_transactions.append({
                        "transaction_id": doc['transaction_id'],
                        "schema_name": doc.get('source_schema', doc.get('schema')),
                        "source_type": doc['source_type'],
                        "target_schema": doc.get('target_schema'),
                        "migration_path": doc.get('migration_path'),
                        "created_at": doc['created_at'],
                        "last_accessed": doc.get('last_accessed')
                    })
        
        if not matching_transactions:
            return {
                "exists": False,
                "message": f"No transactions found for {source_type.upper()}.{schema_name}",
                "deprecated_warning": "This endpoint is deprecated. Use /transaction-by-schema/{source_type}/{schema_name}/{target_schema} instead."
            }
        
        return {
            "exists": True,
            "count": len(matching_transactions),
            "transactions": matching_transactions,
            "deprecated_warning": "This endpoint is deprecated. Use /transaction-by-schema/{source_type}/{schema_name}/{target_schema} instead."
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to get transaction by schema: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get transaction: {e}")

@router.get("/transactions")
async def list_transactions(limit: int = 50):
    """✅ FIXED: List all transaction IDs with target schema support"""
    try:
        if limit <= 0 or limit > 1000:
            limit = 50
        
        db = get_couchdb_connection()
        
        # Get all documents (excluding design documents)
        results = db.view('_all_docs', include_docs=True, limit=limit)
        
        transactions = []
        for row in results:
            if not row.id.startswith('_design/'):
                doc = row.doc
                if 'transaction_id' in doc:
                    transactions.append({
                        "transaction_id": doc.get('transaction_id'),
                        "schema_name": doc.get('source_schema', doc.get('schema')),  # ✅ BACKWARD COMPATIBILITY
                        "source_type": doc.get('source_type'),
                        "target_schema": doc.get('target_schema'),                   # ✅ NEW
                        "migration_path": doc.get('migration_path'),                 # ✅ NEW
                        "created_at": doc.get('created_at'),
                        "last_accessed": doc.get('last_accessed')
                    })
        
        return {
            "total_transactions": len(transactions),
            "transactions": transactions
        }
        
    except Exception as e:
        logger.error(f"❌ Failed to list transactions: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list transactions: {e}")

@router.get("/health")
def transaction_health_check():
    """✅ Health check for transaction ID service"""
    try:
        connection_status = test_couchdb_connection()
        
        if connection_status["status"] == "healthy":
            return {
                "status": "healthy",
                "service": "transaction_id_creation",
                "database": connection_status["database"],
                "couchdb_status": "connected",
                "document_count": connection_status["document_count"],
                "database_size_bytes": connection_status["database_size_bytes"],
                "purpose": "Creates unique transaction IDs for schema migrations with target schema support",
                "version": "2.0_with_target_schema_support"  # ✅ NEW
            }
        else:
            return {
                "status": "unhealthy",
                "service": "transaction_id_creation", 
                "error": connection_status["error"]
            }
    except Exception as e:
        return {
            "status": "unhealthy",
            "service": "transaction_id_creation", 
            "error": str(e)
        }

@router.delete("/transaction/{transaction_id}")
async def delete_transaction(transaction_id: str):
    """✅ FIXED: Delete transaction with target schema support"""
    try:
        if not transaction_id.strip():
            raise HTTPException(status_code=400, detail="Transaction ID cannot be empty")
        
        db = get_couchdb_connection()
        
        # Find document first
        doc = None
        try:
            # Try view query first
            results = db.view('_design/transactions/by_transaction_id', key=transaction_id, include_docs=True)
            
            if len(results) == 0:
                raise HTTPException(status_code=404, detail=f"Transaction not found: {transaction_id}")
            
            doc = results.rows[0].doc
        except Exception as view_error:
            # If view doesn't work, search through all docs
            logger.warning(f"⚠️ View query failed for delete, trying direct search: {view_error}")
            
            all_results = db.view('_all_docs', include_docs=True)
            for row in all_results:
                if not row.id.startswith('_design/'):
                    temp_doc = row.doc
                    if temp_doc.get('transaction_id') == transaction_id:
                        doc = temp_doc
                        break
            
            if not doc:
                raise HTTPException(status_code=404, detail=f"Transaction not found: {transaction_id}")
        
        # Delete document
        db.delete(doc)
        
        logger.info(f"✅ Deleted transaction: {transaction_id}")
        
        return {
            "message": f"Transaction deleted: {transaction_id}",
            "deleted_transaction": {
                "transaction_id": doc['transaction_id'],
                "schema_name": doc.get('source_schema', doc.get('schema')),
                "source_type": doc['source_type'],
                "target_schema": doc.get('target_schema'),                # ✅ NEW
                "migration_path": doc.get('migration_path')               # ✅ NEW
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to delete transaction: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to delete transaction: {e}")
