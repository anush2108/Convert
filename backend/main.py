# main.py 
from fastapi import FastAPI, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from dotenv import load_dotenv
from contextlib import asynccontextmanager
import os
import logging
import asyncio

# Load environment variables
load_dotenv()

# Import security middleware
from middleware.auth import verify_api_key
from middleware.rate_limiter import rate_limiter, rate_limit_middleware

# Logging configuration
log_level = os.getenv('LOG_LEVEL', 'INFO').upper()
logging.basicConfig(
    level=getattr(logging, log_level),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

debug_triggers = os.getenv('DEBUG_TRIGGERS', 'false').lower() == 'true'
debug_migration = os.getenv('DEBUG_MIGRATION', 'false').lower() == 'true'

# Enable specific debug loggers
if debug_triggers:
    logging.getLogger('services.db2_services.triggers_ddl_conversion').setLevel(logging.DEBUG)
    logging.getLogger('services.db2_services.views_ddl_conversion').setLevel(logging.DEBUG)
    logging.getLogger('services.db2_services.index_ddl_conversion').setLevel(logging.DEBUG)
    logging.getLogger('services.db2_services.sequences_ddl_conversion').setLevel(logging.DEBUG)

if debug_migration:
    logging.getLogger('services.migration_services.other_object_coordinator').setLevel(logging.DEBUG)
    logging.getLogger('services.db2_services.ddl_executor').setLevel(logging.DEBUG)
    logging.getLogger('services.db2_services.db2_helper').setLevel(logging.DEBUG)
    logging.getLogger('routes.migration.full_schema_migration').setLevel(logging.DEBUG)
    logging.getLogger('routes.couchdb.transaction_management').setLevel(logging.DEBUG)

# Routers
from routes.test_connection import router as test_connection_router
from routes.mssql.fetch_mssql_objects import router as mssql_schema_router
from routes.oracle.fetch_oracle_objects import router as oracle_schema_router
from routes.migration.schema_migration import router as schema_migration_router
from routes.migration.table_migration import router as table_migration_router
from routes.migration.sequences_migration import router as sequences_migration_router
from routes.migration.views_migration import router as views_migration_router
from routes.migration.index_migration import router as index_migration_router
from routes.migration.triggers_migration import router as triggers_migration_router
from routes.migration.full_schema_migration import router as full_schema_migration_router
from routes.couchdb.transaction_management import router as transaction_management_router
from routes.helpers.ddl_from_couchdb import router as ddl_retrieval_router
from routes.embedded_sql_conversion.embedded_sql import router as embedded_sql_router
from routes.complex_compute.ai_complexity import router as ai_complexity_router
from routes.complex_compute.complex_source_test import router as complexity_connection_router  # NEW
from routes.stored_procedures.stored_procedures import router as stored_procedures_router
from routes.migration_progress import router as migration_progress_router
from routes.helpers import report as report_routes

# Lifespan context
@asynccontextmanager
async def lifespan(app: FastAPI):
    print("🚀 Conversion App Backend starting up...")
    print("🔒 API Authentication enabled (X-API-Key required)")
    print("⏱️  Rate limiting enabled (intelligent per-endpoint limits)")
    print("📊 Real-time migration progress tracking enabled")
    print("🔄 CouchDB audit service initialized")
    print("🔧 Embedded SQL conversion with AI integration ready")
    print("🤖 AI migration complexity analysis ready")
    print("🔌 Complexity connection testing service ready")
    
    # Start rate limiter cleanup task
    cleanup_task = asyncio.create_task(rate_limiter.cleanup_old_entries())
    
    yield
    
    # Cleanup on shutdown
    cleanup_task.cancel()
    print("🔄 Conversion App Backend shutting down...")

# FastAPI app
app = FastAPI(
    title="Advanced Database Migration Platform",
    version="3.4.0",  # Updated version with security enhancements
    lifespan=lifespan,
    dependencies=[Depends(verify_api_key)],  # Global API key authentication
    description="""
    Enterprise-grade Database Migration Platform with AI-powered complexity analysis.
    
    Core Features:
    • AI-powered migration complexity prediction using IBM Watson ML
    • One-click full schema migration with real-time progress tracking
    • Server-Sent Events for live migration monitoring
    • CouchDB transaction auditing and live updates
    • Embedded SQL conversion with AI integration
    • Complexity analysis connection testing with credential management
    • Production-ready error handling and logging
    
    AI Complexity Analysis:
    • /migration_complexity/health - Service health check
    • /migration_complexity/predict-oracle-complexity/{schema} - Oracle AI prediction
    • /migration_complexity/predict-mssql-complexity/{schema} - MSSQL AI prediction
    • /migration_complexity/fetch-oracle-metrics/{schema} - Oracle metrics
    • /migration_complexity/fetch-mssql-metrics/{schema} - MSSQL metrics
    
    Complexity Connection Testing:
    • /complexity/complexity-source-test - Test Oracle/MSSQL connections
    • /complexity/stored-credentials - View stored credentials
    • /complexity/clear-all-credentials - Clear all stored credentials
    • /complexity/health - Connection service health check
    
    Live Progress Monitoring:
    • /progress/health - Progress service health
    • /progress/stream/schema/{source_type}/{schema} - Live SSE stream
    • /progress/current/schema/{source_type}/{schema} - Current status
    
    Embedded SQL Conversion:
    • /embedded_sql_conversion/schema - Oracle schemas
    • /embedded_sql_conversion/embedded_sqltable - Table columns
    • /embedded_sql_conversion/embedded_sqltable/convert - SQL conversion
    """
)

# CORS - Restricted to specific origins only
origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:8000",   # Swagger UI / docs
    "http://localhost:8000",
    "http://9.30.193.10:3000",
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,  # Only allow specified origins
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],  # Explicit methods
    allow_headers=["Content-Type", "Authorization", "X-API-Key"],  # Explicit headers
)

# Add rate limiting middleware
app.middleware("http")(rate_limit_middleware)


# Root endpoint
@app.get("/")
def root():
    return {
        "message": "Advanced Database Migration Platform",
        "status": "healthy",
        "version": "3.3.0",  # Updated version
        "features": [
            "ai_complexity_analysis",
            "complexity_connection_testing",  # NEW
            "database_migration", 
            "real_time_progress_tracking",
            "embedded_sql_conversion",
            "server_sent_events",
            "couchdb_auditing",
            "production_logging"
        ],
        "ai_complexity_endpoints": {
            "health": "/migration_complexity/health",
            "oracle_prediction": "/migration_complexity/predict-oracle-complexity/{schema}",
            "mssql_prediction": "/migration_complexity/predict-mssql-complexity/{schema}",
            "oracle_metrics": "/migration_complexity/fetch-oracle-metrics/{schema}",
            "mssql_metrics": "/migration_complexity/fetch-mssql-metrics/{schema}"
        },
        "complexity_connection_endpoints": {  # NEW
            "connection_test": "/complexity/complexity-source-test",
            "stored_credentials": "/complexity/stored-credentials",
            "clear_credentials": "/complexity/clear-all-credentials",
            "health": "/complexity/health"
        },
        "progress_endpoints": {
            "health": "/progress/health",
            "live_stream": "/progress/stream/schema/{source_type}/{schema}",
            "current_status": "/progress/current/schema/{source_type}/{schema}"
        },
        "embedded_sql_endpoints": {
            "schemas": "/embedded_sql_conversion/schema",
            "table_columns": "/embedded_sql_conversion/embedded_sqltable", 
            "sql_conversion": "/embedded_sql_conversion/embedded_sqltable/convert"
        }
    }

# Enhanced health check
@app.get("/health")
async def health_check():
    """Comprehensive health check for all services"""
    health_status = {
        "status": "healthy",
        "service": "advanced-database-migration-platform",
        "version": "3.3.0",  
        "timestamp": "2025-10-07T13:13:00Z",  
        "components": {
            "main_api": "healthy",
            "cors_middleware": "enabled",
            "database_connections": "available"
        }
    }
    
    # Test AI complexity service
    try:
        from routes.complex_compute.ai_complexity import ORACLE_AVAILABLE, MSSQL_AVAILABLE
        health_status["components"]["ai_complexity_service"] = "healthy"
        health_status["ai_complexity"] = {
            "status": "operational",
            "oracle_available": ORACLE_AVAILABLE,
            "mssql_available": MSSQL_AVAILABLE,
            "features": [
                "ml_prediction",
                "metrics_analysis",
                "ibm_watson_integration"
            ]
        }
    except Exception as e:
        health_status["components"]["ai_complexity_service"] = "error"
        health_status["ai_complexity"] = {
            "status": "error",
            "error": str(e)
        }
        health_status["status"] = "degraded"
    
    # NEW: Test complexity connection service
    try:
        from routes.complex_compute.complex_source_test import CREDENTIALS_FILE
        import os
        health_status["components"]["complexity_connection_service"] = "healthy"
        health_status["complexity_connection"] = {
            "status": "operational",
            "credentials_file_exists": os.path.exists(CREDENTIALS_FILE),
            "credentials_file_location": CREDENTIALS_FILE,
            "features": [
                "oracle_connection_testing",
                "mssql_connection_testing",
                "credential_management",
                "auto_credential_update"
            ]
        }
    except Exception as e:
        health_status["components"]["complexity_connection_service"] = "error"
        health_status["complexity_connection"] = {
            "status": "error",
            "error": str(e)
        }
        if health_status["status"] != "degraded":
            health_status["status"] = "degraded"
    

    
    # Test embedded SQL service
    try:
        from services.embedded_sql_services.embedded_services import fetch_all_schemas
        schemas = fetch_all_schemas()
        health_status["components"]["embedded_sql_service"] = "healthy"
        health_status["embedded_sql"] = {
            "status": "operational",
            "oracle_schemas_count": len(schemas),
            "features": ["sql_conversion", "ai_integration"]
        }
    except Exception as e:
        health_status["components"]["embedded_sql_service"] = "error"
        health_status["embedded_sql"] = {
            "status": "error",
            "error": str(e)
        }
        if health_status["status"] != "degraded":
            health_status["status"] = "degraded"
    
    return health_status

# Debug endpoints
@app.get("/debug/services")
def debug_services():
    """Debug information for all services"""
    return {
        "ai_complexity": {
            "endpoint": "/migration_complexity/health",
            "description": "AI-powered migration complexity analysis"
        },
        "complexity_connection": {  # NEW
            "endpoint": "/complexity/health",
            "description": "Database connection testing for complexity analysis"
        },
        "progress_tracking": {
            "endpoint": "/progress/health", 
            "description": "Real-time migration progress monitoring"
        },
        "embedded_sql": {
            "endpoint": "/embedded_sql_conversion/schema",
            "description": "SQL conversion with AI integration"
        },
        "migration": {
            "endpoint": "/migration/full-schema-migration",
            "description": "Complete database schema migration"
        }
    }

# Router registrations - CLEAN, NO DUPLICATE TAGS
app.include_router(test_connection_router, tags=["Connection Testing"])
app.include_router(mssql_schema_router, prefix="/mssql", tags=["MSSQL Objects"])
app.include_router(oracle_schema_router, prefix="/oracle", tags=["Oracle Objects"])
app.include_router(transaction_management_router, prefix="/couchdb", tags=["CouchDB Transaction Management"])
app.include_router(migration_progress_router, tags=["Real-Time Migration Progress"])
app.include_router(schema_migration_router, prefix="/migration", tags=["Schema Migration"])
app.include_router(table_migration_router, prefix="/migration/table", tags=["Table Migration"])
app.include_router(full_schema_migration_router, prefix="/migration", tags=["Full Schema Migration"])
app.include_router(sequences_migration_router, prefix="/migration", tags=["Sequences Migration"])
app.include_router(views_migration_router, prefix="/migration", tags=["Views Migration"])
app.include_router(index_migration_router, prefix="/migration", tags=["Indexes Migration"])
app.include_router(triggers_migration_router, prefix="/migration", tags=["Triggers Migration"])
app.include_router(ddl_retrieval_router, prefix="/ddl", tags=["DDL Storage & Retrieval"])
app.include_router(embedded_sql_router, tags=["Embedded SQL Conversion"])
app.include_router(ai_complexity_router)
app.include_router(complexity_connection_router, tags=["Complexity Connection Testing"])  # NEW
app.include_router(stored_procedures_router, tags=["Stored Procedures"])
app.include_router(migration_progress_router)
app.include_router(report_routes.router)




from fastapi import APIRouter
@app.get("/running-apis")
def get_running_apis():
    """Return list of all meaningful registered API routes (excluding docs and openapi)."""
    exclude_paths = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
    routes_info = []
    for route in app.routes:
        if hasattr(route, "methods") and hasattr(route, "path"):
            if route.path not in exclude_paths:
                methods = list(route.methods)
                filtered_methods = [m for m in methods if m not in ("OPTIONS", "HEAD")]
                routes_info.append({
                    "path": route.path,
                    "methods": filtered_methods,
                    "name": route.name
                })
    return {"running_apis": routes_info}


# Entry point
if __name__ == "__main__":
    import uvicorn
    print("🚀 Starting Advanced Database Migration Platform")
    print("🤖 AI complexity analysis available at /migration_complexity/*")
    print("🔌 Complexity connection testing available at /complexity/*")  # NEW
    print("📊 Progress tracking available at /progress/*")
    print("🔧 SQL conversion available at /embedded_sql_conversion/*")
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
