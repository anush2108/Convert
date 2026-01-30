# routes/helpers/ddl_from_couchdb.py
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import List, Dict, Any, Optional, Union
import logging
from datetime import datetime

logger = logging.getLogger(__name__)
router = APIRouter()

class DDLRetrievalRequest(BaseModel):
    source_type: str  # "oracle" or "mssql"
    source_schema: str
    target_schema: Optional[str] = None
    object_type: Optional[str] = None  # "tables", "sequences", "triggers", "indexes", "views"
    object_name: Optional[str] = None  # Specific object name
    ddl_type: Optional[str] = None  # "source", "target", or "both"

class DDLContentResponse(BaseModel):
    document_id: str
    source_type: str
    ddl_type: str  # "source" or "target"
    schema_name: str
    target_schema: str
    object_type: str
    object_name: str
    ddl_content: str
    ddl_raw_content: Optional[Union[str, List[str]]] = None
    ddl_length: int
    ddl_statements_count: int
    ddl_hash: str
    transaction_id: Optional[str] = None
    generated_at: str
    metadata: Optional[Dict[str, Any]] = None

def validate_source_type(source_type: str) -> str:
    """✅ Validate source type"""
    if source_type.lower() not in ['oracle', 'mssql']:
        raise HTTPException(status_code=400, detail=f"Invalid source_type '{source_type}'. Must be 'oracle' or 'mssql'")
    return source_type.lower()

def validate_object_type(object_type: str) -> str:
    """✅ Validate object type"""
    valid_types = ['tables', 'sequences', 'triggers', 'indexes', 'views']
    if object_type.lower() not in valid_types:
        raise HTTPException(status_code=400, detail=f"Invalid object_type '{object_type}'. Must be one of: {valid_types}")
    return object_type.lower()

def validate_ddl_type(ddl_type: str) -> str:
    """✅ Validate DDL type"""
    if ddl_type.lower() not in ['source', 'target', 'both']:
        raise HTTPException(status_code=400, detail=f"Invalid ddl_type '{ddl_type}'. Must be 'source', 'target', or 'both'")
    return ddl_type.lower()

def get_couchdb_connection():
    """✅ Get CouchDB connection"""
    try:
        from connections.get_couchdb_connection import get_ddl_database
        return get_ddl_database()
    except Exception as e:
        logger.error(f"❌ Failed to connect to CouchDB: {e}")
        raise HTTPException(status_code=500, detail="CouchDB connection failed")

def discover_transactions_by_schema(source_type: str, source_schema: str, target_schema: Optional[str] = None) -> List[Dict[str, Any]]:
    """✅ Auto-discover transaction IDs based on schema criteria"""
    try:
        db = get_couchdb_connection()
        
        # Get all DDL documents
        all_docs = db.view('_all_docs', include_docs=True)
        transaction_info = {}
        
        # ✅ Normalize schema names for case-insensitive comparison
        source_schema_normalized = source_schema.upper()
        target_schema_normalized = target_schema.upper() if target_schema else None
        
        for row in all_docs:
            if row.id.startswith('_design'):
                continue
                
            doc = dict(row.doc)
            
            # Filter by source criteria
            if doc.get("source_type") != source_type.lower():
                continue
                
            # ✅ Case-insensitive schema comparison
            if doc.get("schema_name", "").upper() != source_schema_normalized:
                continue
                
            # ✅ Case-insensitive target schema comparison
            if target_schema_normalized and doc.get("target_schema", "").upper() != target_schema_normalized:
                continue
            
            # Collect transaction information
            tx_id = doc.get("transaction_id")
            if tx_id:
                if tx_id not in transaction_info:
                    transaction_info[tx_id] = {
                        "transaction_id": tx_id,
                        "source_type": doc.get("source_type"),
                        "source_schema": doc.get("schema_name"),
                        "target_schema": doc.get("target_schema"),
                        "object_count": 0,
                        "object_types": set(),
                        "ddl_types": set(),
                        "first_generated": doc.get("generated_at"),
                        "last_generated": doc.get("generated_at")
                    }
                
                # Update transaction info
                transaction_info[tx_id]["object_count"] += 1
                transaction_info[tx_id]["object_types"].add(doc.get("object_type"))
                transaction_info[tx_id]["ddl_types"].add(doc.get("ddl_type"))
                
                # Update timestamps
                current_time = doc.get("generated_at", "")
                if current_time < transaction_info[tx_id]["first_generated"]:
                    transaction_info[tx_id]["first_generated"] = current_time
                if current_time > transaction_info[tx_id]["last_generated"]:
                    transaction_info[tx_id]["last_generated"] = current_time
        
        # Convert sets to lists for JSON serialization
        for tx_info in transaction_info.values():
            tx_info["object_types"] = list(tx_info["object_types"])
            tx_info["ddl_types"] = list(tx_info["ddl_types"])
        
        # Sort by last generated (most recent first)
        transactions = list(transaction_info.values())
        transactions.sort(key=lambda x: x["last_generated"], reverse=True)
        
        logger.info(f"✅ Discovered {len(transactions)} transactions for {source_type}.{source_schema}")
        return transactions
        
    except Exception as e:
        logger.error(f"❌ Failed to discover transactions: {e}")
        return []

def format_ddl_response(doc: Dict[str, Any]) -> DDLContentResponse:
    """✅ Format CouchDB document to DDL response"""
    return DDLContentResponse(
        document_id=doc.get("_id", ""),
        source_type=doc.get("source_type", ""),
        ddl_type=doc.get("ddl_type", ""),
        schema_name=doc.get("schema_name", ""),
        target_schema=doc.get("target_schema", ""),
        object_type=doc.get("object_type", ""),
        object_name=doc.get("object_name", ""),
        ddl_content=doc.get("ddl_content", ""),
        ddl_raw_content=doc.get("ddl_raw_content"),
        ddl_length=doc.get("ddl_length", 0),
        ddl_statements_count=doc.get("ddl_statements_count", 1),
        ddl_hash=doc.get("ddl_hash", ""),
        transaction_id=doc.get("transaction_id"),
        generated_at=doc.get("generated_at", ""),
        metadata=doc.get("metadata", {})
    )

@router.post("/get-specific-ddl", response_model=List[DDLContentResponse])
def get_specific_ddl(request: DDLRetrievalRequest):
    """
    🎯 GET SPECIFIC DDL: Retrieve DDL for specific object (transaction auto-discovered)
    
    ✅ USER-FRIENDLY: No transaction ID needed! System finds it automatically.
    
    ✅ SUPPORTS:
    - Single object DDL retrieval
    - Source and/or target DDL
    - Schema filtering
    - Auto transaction discovery
    """
    try:
        # Validate inputs
        source_type = validate_source_type(request.source_type)
        
        if request.object_type:
            object_type = validate_object_type(request.object_type)
        else:
            raise HTTPException(status_code=400, detail="object_type is required for specific DDL retrieval")
        
        if not request.object_name:
            raise HTTPException(status_code=400, detail="object_name is required for specific DDL retrieval")
        
        ddl_type = validate_ddl_type(request.ddl_type) if request.ddl_type else "both"
        
        # ✅ Normalize schema names
        source_schema_normalized = request.source_schema.upper()
        target_schema_normalized = request.target_schema.upper() if request.target_schema else None
        
        logger.info(f"🔍 Getting specific DDL: {source_type}.{request.source_schema}.{object_type}.{request.object_name}")
        
        # Step 1: Auto-discover transactions for this schema
        transactions = discover_transactions_by_schema(source_type, request.source_schema, request.target_schema)
        
        if not transactions:
            raise HTTPException(
                status_code=404,
                detail=f"No DDL transactions found for {source_type}.{request.source_schema}"
            )
        
        # Step 2: Search for the specific object across all discovered transactions
        db = get_couchdb_connection()
        all_docs = db.view('_all_docs', include_docs=True)
        results = []
        
        # Determine which DDL types to retrieve
        ddl_types_to_get = ["source", "target"] if ddl_type == "both" else [ddl_type]
        
        for row in all_docs:
            if row.id.startswith('_design'):
                continue
                
            doc = dict(row.doc)
            
            # ✅ Apply case-insensitive filters
            if doc.get("source_type") != source_type:
                continue
            
            # ✅ Case-insensitive schema comparison
            if doc.get("schema_name", "").upper() != source_schema_normalized:
                continue
            
            # ✅ Case-insensitive target schema comparison
            if target_schema_normalized and doc.get("target_schema", "").upper() != target_schema_normalized:
                continue
            
            if doc.get("object_type") != object_type:
                continue
                
            if doc.get("object_name") != request.object_name:
                continue
            
            if doc.get("ddl_type") not in ddl_types_to_get:
                continue
            
            # Must be from one of our discovered transactions
            if doc.get("transaction_id") not in [tx["transaction_id"] for tx in transactions]:
                continue
            
            results.append(format_ddl_response(doc))
        
        if not results:
            raise HTTPException(
                status_code=404, 
                detail=f"No DDL found for {source_type}.{request.source_schema}.{object_type}.{request.object_name}"
            )
        
        logger.info(f"✅ Retrieved {len(results)} DDL record(s) for {request.object_name}")
        return results
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to get specific DDL: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to retrieve DDL: {e}")

@router.get("/get-object-ddl/{source_type}/{source_schema}/{object_type}")
def get_object_type_ddl(
    source_type: str,
    source_schema: str,
    object_type: str,
    target_schema: Optional[str] = Query(None, description="Filter by target schema"),
    ddl_type: Optional[str] = Query("both", description="source, target, or both"),
    limit: Optional[int] = Query(50, description="Maximum results to return"),
    latest_only: Optional[bool] = Query(True, description="Use latest transaction only")
):
    """
    📋 GET OBJECT TYPE DDL: Get all DDL for a specific object type (transaction auto-discovered)
    
    ✅ USER-FRIENDLY: No transaction ID needed!
    
    Examples:
    - /get-object-ddl/oracle/maximo/tables
    - /get-object-ddl/mssql/maximo/sequences?ddl_type=target
    - /get-object-ddl/oracle/maximo/triggers?latest_only=false
    """
    try:
        # ✅ Validate parameters properly  
        source_type = validate_source_type(source_type)
        object_type = validate_object_type(object_type)
        ddl_type_validated = validate_ddl_type(ddl_type) if ddl_type else "both"
        
        # ✅ Normalize schema names
        source_schema_normalized = source_schema.upper()
        target_schema_normalized = target_schema.upper() if target_schema else None
        
        logger.info(f"🔍 Getting {object_type} DDL for {source_type}.{source_schema}")
        
        # Step 1: Discover available transactions
        transactions = discover_transactions_by_schema(source_type, source_schema, target_schema)
        
        if not transactions:
            raise HTTPException(
                status_code=404,
                detail=f"No DDL found for {source_type}.{source_schema}" + 
                       (f" -> {target_schema}" if target_schema else "")
            )
        
        # Step 2: Select transactions to use
        if latest_only:
            selected_transactions = [transactions[0]["transaction_id"]]  # Most recent
            logger.info(f"🎯 Using latest transaction: {selected_transactions[0]}")
        else:
            selected_transactions = [tx["transaction_id"] for tx in transactions]
            logger.info(f"🎯 Using all {len(selected_transactions)} transactions")
        
        # Step 3: Get all DDL from CouchDB
        db = get_couchdb_connection()
        all_docs = db.view('_all_docs', include_docs=True)
        results = []
        
        for row in all_docs:
            if row.id.startswith('_design'):
                continue
                
            doc = dict(row.doc)
            
            # ✅ Apply case-insensitive filters
            if doc.get("source_type") != source_type:
                continue
            
            # ✅ Case-insensitive schema comparison
            if doc.get("schema_name", "").upper() != source_schema_normalized:
                continue
            
            # ✅ Case-insensitive target schema comparison
            if target_schema_normalized and doc.get("target_schema", "").upper() != target_schema_normalized:
                continue
            
            if doc.get("object_type") != object_type:
                continue
            
            if ddl_type_validated != "both" and doc.get("ddl_type") != ddl_type_validated:
                continue
            
            # Filter by selected transactions
            if doc.get("transaction_id") not in selected_transactions:
                continue
            
            results.append(format_ddl_response(doc))
            
            if len(results) >= (limit or 50):
                break
        
        # Group results by object type for better organization
        grouped_results = {}
        for result in results:
            obj_type = result.object_type
            if obj_type not in grouped_results:
                grouped_results[obj_type] = []
            grouped_results[obj_type].append(result)
        
        logger.info(f"✅ Retrieved {len(results)} DDL records using {len(selected_transactions)} transaction(s)")
        
        return {
            "status": "success",
            "source_type": source_type,
            "source_schema": source_schema,
            "object_type": object_type,
            "ddl_type": ddl_type_validated,
            "auto_discovery": {
                "discovered_transactions": len(transactions),
                "used_transactions": selected_transactions,
                "latest_only": latest_only,
                "transaction_details": [
                    {
                        "transaction_id": tx["transaction_id"], 
                        "object_count": tx["object_count"],
                        "generated_at": tx["last_generated"]
                    } for tx in transactions if tx["transaction_id"] in selected_transactions
                ]
            },
            "total_objects": len(results),
            "object_type_breakdown": {
                obj_type: len(objects) for obj_type, objects in grouped_results.items()
            },
            "results_by_object_type": grouped_results,
            "all_results": results,
            "timestamp": datetime.utcnow().isoformat()
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to get {object_type} DDL: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get {object_type} DDL: {e}")

@router.get("/download-schema-ddl-zip/{source_type}/{source_schema}")
def download_schema_ddl_as_zip(
    source_type: str,
    source_schema: str,
    target_schema: Optional[str] = Query(None, description="Filter by target schema"),
    ddl_type: Optional[str] = Query("both", description="source, target, or both"),
    latest_only: Optional[bool] = Query(True, description="Use latest transaction only")
):
    """
    📦 DOWNLOAD SCHEMA DDL: Download all DDL for a schema as ZIP file (transaction auto-discovered)
    
    ✅ USER-FRIENDLY: No transaction ID needed! System finds the best transactions automatically.
    
    Creates a ZIP file with organized folder structure:
    - source/schema/object_type/object_name.sql
    - target/schema/object_type/object_name.sql
    """
    try:
        import zipfile
        import io
        from fastapi.responses import StreamingResponse
        
        # ✅ Validate parameters properly
        source_type = validate_source_type(source_type)
        ddl_type_validated = validate_ddl_type(ddl_type) if ddl_type else "both"
        
        # ✅ Normalize schema names
        source_schema_normalized = source_schema.upper()
        target_schema_normalized = target_schema.upper() if target_schema else None
        
        logger.info(f"📦 Creating ZIP download for schema: {source_type}.{source_schema}")
        
        # Step 1: Discover available transactions
        transactions = discover_transactions_by_schema(source_type, source_schema, target_schema)
        
        if not transactions:
            raise HTTPException(
                status_code=404,
                detail=f"No DDL found for {source_type}.{source_schema}" + 
                       (f" -> {target_schema}" if target_schema else "")
            )
        
        # Step 2: Select transactions to use
        if latest_only:
            selected_transactions = [transactions[0]["transaction_id"]]  # Most recent
            logger.info(f"🎯 Using latest transaction: {selected_transactions[0]}")
        else:
            selected_transactions = [tx["transaction_id"] for tx in transactions]
            logger.info(f"🎯 Using all {len(selected_transactions)} transactions")
        
        # Step 3: Get all DDL from CouchDB
        db = get_couchdb_connection()
        all_docs = db.view('_all_docs', include_docs=True)
        results = []
        
        for row in all_docs:
            if row.id.startswith('_design'):
                continue
                
            doc = dict(row.doc)
            
            # ✅ Apply case-insensitive filters
            if doc.get("source_type") != source_type:
                continue
            
            # ✅ Case-insensitive schema comparison
            if doc.get("schema_name", "").upper() != source_schema_normalized:
                continue
            
            # ✅ Case-insensitive target schema comparison
            if target_schema_normalized and doc.get("target_schema", "").upper() != target_schema_normalized:
                continue
            
            if ddl_type_validated != "both" and doc.get("ddl_type") != ddl_type_validated:
                continue
            
            # Filter by selected transactions
            if doc.get("transaction_id") not in selected_transactions:
                continue
            
            results.append(format_ddl_response(doc))
            
            # High limit for ZIP
            if len(results) >= 1000:
                break
        
        if not results:
            raise HTTPException(
                status_code=404,
                detail=f"No DDL found for {source_type}.{source_schema}"
            )
        
        # Create ZIP file in memory
        zip_buffer = io.BytesIO()
        
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            for result in results:
                try:
                    # Create organized file path
                    file_path = (
                        f"{result.ddl_type}/"
                        f"{result.schema_name}/"
                        f"{result.object_type}/"
                        f"{result.object_name}.sql"
                    )
                    
                    zip_file.writestr(file_path, result.ddl_content)
                    
                except Exception as e:
                    logger.warning(f"⚠️ Failed to add {result.object_name} to ZIP: {e}")
                    continue
        
        zip_buffer.seek(0)
        
        # Generate filename
        filename = f"{source_type}_{source_schema}"
        if target_schema:
            filename += f"_to_{target_schema}"
        filename += f"_ddl.zip"
        
        logger.info(f"✅ Created ZIP file for schema {source_type}.{source_schema} with {len(results)} DDL files")
        
        return StreamingResponse(
            io.BytesIO(zip_buffer.read()),
            media_type="application/zip",
            headers={"Content-Disposition": f"attachment; filename=\"{filename}\""}
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to create ZIP download: {e}")
        raise HTTPException(status_code=500, detail=f"ZIP creation failed: {e}")
