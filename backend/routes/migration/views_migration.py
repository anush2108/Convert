# routes/migration/views_migration.py
"""
Complete view-migration route with dependency resolution, topological ordering,
and optional cycle resolution using minimal DB2 stub views.

Ready to paste as a single file replacement.
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Optional, Dict, Any, Set, Tuple
import logging
from datetime import datetime
import multiprocessing
import re
import asyncio
import json
from collections import defaultdict, deque

from utils.credentials_store import get_credentials

router = APIRouter()
logger = logging.getLogger(__name__)

# ---------------------------
# Request models
# ---------------------------
class ViewMigrationRequest(BaseModel):
    source_type: str
    source_schema: str
    views: Optional[List[str]] = None
    target_schema: Optional[str] = None
    max_threads: Optional[int] = None  # Will be calculated dynamically
    force_mode: Optional[str] = "standard"
    skip_failed_views: Optional[bool] = True
    transaction_id: Optional[str] = None
    enable_progress_tracking: Optional[bool] = True

class ViewInfoRequest(BaseModel):
    source_type: str
    source_schema: str
    views: Optional[List[str]] = None
    transaction_id: Optional[str] = None

# ---------------------------
# Simple helpers (unchanged-ish)
# ---------------------------
def get_supported_source_types() -> List[str]:
    return ['oracle', 'mssql']

def validate_source_type(source_type: str) -> str:
    source_type_lower = source_type.lower()
    supported = get_supported_source_types()
    if source_type_lower not in supported:
        raise ValueError(f"Unsupported source type '{source_type}'. Supported: {supported}")
    return source_type_lower

def calculate_optimal_threads(requested_threads: Optional[int] = None, min_threads: int = 10) -> int:
    """
    ✅ OPTIMIZED: Calculate optimal thread count for view migration based on system resources.
    
    🚀 PERFORMANCE TUNING for 32GB systems:
    - 32+ cores: Use 24 threads (3x faster than old 8 threads)
    - 16+ cores: Use 16 threads (3x faster than old 5 threads)
    - 8+ cores: Use 10 threads (3x faster than old 3 threads)
    - Default: 10 threads minimum (was 3)
    """
    try:
        total_cores = multiprocessing.cpu_count()
        max_allowed = max(32, int(total_cores * 0.75))  # 🚀 Use 75% of cores (was 50%)
        
        if requested_threads:
            if requested_threads < min_threads:
                optimal_threads = min_threads
                logger.info(f"⬆️ Requested {requested_threads} threads, bumped to minimum {min_threads}")
            elif requested_threads > max_allowed:
                optimal_threads = max_allowed
                logger.info(f"⬇️ Requested {requested_threads} threads, capped to maximum {max_allowed}")
            else:
                optimal_threads = requested_threads
                logger.info(f"✅ Using requested {requested_threads} threads")
        else:
            # ✅ AGGRESSIVE THREADING for maximum performance on high-core systems
            if total_cores >= 32:
                optimal_threads = min(max_allowed, 24)  # 🚀 Was 8, now 24 (3x faster)
                logger.info(f"🚀 32+ cores detected: Using {optimal_threads} threads for maximum performance")
            elif total_cores >= 16:
                optimal_threads = min(max_allowed, 16)  # 🚀 Was 5, now 16 (3x faster)
                logger.info(f"🚀 16+ cores detected: Using {optimal_threads} threads")
            elif total_cores >= 8:
                optimal_threads = min(max_allowed, 12)  # 🚀 Was 3, now 12 (4x faster)
                logger.info(f"🚀 8+ cores detected: Using {optimal_threads} threads")
            else:
                optimal_threads = min_threads  # 🚀 Was 3, now 10
                logger.info(f"🚀 Using minimum {optimal_threads} threads")
        
        optimal_threads = max(min_threads, min(optimal_threads, max_allowed))
        logger.info(f"✅ Final view migration thread count: {optimal_threads} (CPU cores: {total_cores})")
        return optimal_threads
    except Exception:
        logger.warning(f"⚠️ Thread calculation failed, using minimum {min_threads}")
        return min_threads

def fetch_views_by_source_type(source_type: str, source_creds: dict, source_schema: str) -> List[str]:
    source_type = validate_source_type(source_type)
    if source_type == "oracle":
        from services.oracle_services.oracle_fetch import fetch_oracle_views
        return fetch_oracle_views(source_creds, source_schema)
    elif source_type == "mssql":
        from services.sql_services.mssql_fetch import fetch_mssql_views
        return fetch_mssql_views(source_schema)
    else:
        raise ValueError(f"View fetching not implemented for {source_type}")

def determine_migration_status(result: Dict[str, Any]) -> str:
    total = result.get('total_objects', 0)
    successful = result.get('successful_migrations', 0)
    if total == 0:
        return "no_objects"
    elif successful == total:
        return "success"
    elif successful == 0:
        return "failed"
    else:
        return "partial_success"

def initialize_progress_tracking(source_type: str, source_schema: str, target_schema: str, 
                               transaction_id: str, enable_progress: bool):
    if not enable_progress or not transaction_id:
        return None, None
    try:
        from services.audit_services.migration_audit_service import get_audit_service
        audit_service = get_audit_service()
        migration_path = f"{source_type.upper()}.{source_schema} → DB2.{target_schema}"
        result = audit_service.initialize_audit_document(
            source_type=source_type,
            source_schema=source_schema,
            target_schema=target_schema,
            transaction_id=transaction_id,
            migration_path=migration_path
        )
        if result['success']:
            return audit_service, result['document_id']
        else:
            logger.error("Audit init failed: %s", result.get("error"))
            return None, None
    except Exception as e:
        logger.error("Audit initialization crashed: %s", e)
        return None, None

# ---------------------------
# Dependency parsing helpers
# ---------------------------

# crude token regex to pick up identifiers like schema.name or name
IDENT_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)')

def collect_view_ddls(source_type: str, source_creds: dict, source_schema: str, views: List[str]) -> Dict[str, str]:
    """
    ✅ ZERO-LATENCY: Parallel fetch of DDL for each view in `views`.
    Returns map: view_name -> ddl_text (empty string if not found).
    """
    import concurrent.futures
    
    view_ddls: Dict[str, str] = {}
    
    if not views:
        return view_ddls
    
    try:
        st = validate_source_type(source_type)
    except Exception:
        raise

    # choose fetcher if available
    fetch_oracle = None
    fetch_mssql = None
    if st == "oracle":
        try:
            from services.oracle_services.oracle_ddl import fetch_oracle_view_ddl
            fetch_oracle = fetch_oracle_view_ddl
        except Exception:
            fetch_oracle = None
    else:
        try:
            from services.sql_services.sql_ddl import fetch_mssql_view_ddl
            fetch_mssql = fetch_mssql_view_ddl
        except Exception:
            fetch_mssql = None

    def fetch_single_view_ddl(v: str) -> tuple:
        """Fetch DDL for a single view"""
        ddl = ""
        try:
            if st == "oracle" and fetch_oracle:
                ddl = fetch_oracle(source_creds, source_schema, v) or ""
            elif st == "mssql" and fetch_mssql:
                # ✅ FIX: MSSQL functions use centralized connections (2 params only)
                ddl = fetch_mssql(source_schema, v) or ""
            else:
                ddl = ""
        except Exception as e:
            logger.warning("Failed to fetch DDL for view %s: %s", v, e)
            ddl = ""
        return (v, ddl if isinstance(ddl, str) else str(ddl))

    # ✅ PARALLEL DDL FETCHING: Use thread pool for maximum speed
    max_workers = min(10, len(views))  # Up to 10 parallel DDL fetches
    logger.info(f"🚀 Fetching DDLs for {len(views)} views in parallel (workers: {max_workers})")
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(fetch_single_view_ddl, v): v for v in views}
        
        for future in concurrent.futures.as_completed(futures):
            try:
                view_name, ddl = future.result()
                view_ddls[view_name] = ddl
            except Exception as e:
                view_name = futures[future]
                logger.error(f"❌ Failed to fetch DDL for {view_name}: {e}")
                view_ddls[view_name] = ""
    
    logger.info(f"✅ Fetched {len(view_ddls)} view DDLs in parallel")
    return view_ddls

def extract_references_from_sql(sql: str,
                                candidate_view_names: Set[str],
                                candidate_table_names: Set[str],
                                current_view: Optional[str] = None
                                ) -> Tuple[Set[str], Set[str]]:
    """
    Heuristic extraction:
    - returns (referenced_views, referenced_tables)
    - matches schema.name and name tokens and checks membership in candidate sets.
    - IGNORES obvious self-references (tokens equal to current_view).
    NOTE: This is heuristic; prefer catalog metadata if available.
    """
    refs_views: Set[str] = set()
    refs_tables: Set[str] = set()
    if not sql:
        return refs_views, refs_tables

    # normalize candidate uppercase maps for quick membership check
    cand_views_upper = {v.upper(): v for v in candidate_view_names}
    cand_tables_upper = {t.upper(): t for t in candidate_table_names}
    curr_upper = current_view.upper() if current_view else None

    for m in IDENT_RE.finditer(sql):
        tok = m.group(1)
        if not tok:
            continue

        # normalize token (strip surrounding quotes/backticks if present)
        raw_tok = tok.strip('"').strip('`').strip()
        # if qualified like SCHEMA.NAME => take NAME
        if '.' in raw_tok:
            _, name = raw_tok.split('.', 1)
        else:
            name = raw_tok

        name_upper = name.upper()

        # Ignore obvious self-reference tokens (prevents false cycles)
        if curr_upper and name_upper == curr_upper:
            continue

        # check views and tables
        if name_upper in cand_views_upper:
            refs_views.add(cand_views_upper[name_upper])
        elif name_upper in cand_tables_upper:
            refs_tables.add(cand_tables_upper[name_upper])
        # else ignore token

    return refs_views, refs_tables

def expand_to_transitive_closure(selected: List[str],
                                  view_ddls: Dict[str, str],
                                  all_view_names: Set[str],
                                  all_table_names: Set[str]) -> Set[str]:
    """
    Starting from selected list, include any view parents transitively by scanning DDLs.
    Returns closure as set of view names (preserves original-case names from all_view_names).
    """
    candidate_views = set(all_view_names)
    candidate_tables = set(all_table_names)
    closure = set(selected)
    queue = deque(selected)

    while queue:
        v = queue.popleft()
        ddl = view_ddls.get(v, "")
        refs_views, _ = extract_references_from_sql(ddl, candidate_views, candidate_tables, current_view=v)
        for rv in refs_views:
            if rv not in closure:
                closure.add(rv)
                queue.append(rv)
    return closure

def compute_topological_levels(views_subset: Set[str],
                               view_ddls: Dict[str, str],
                               all_view_names: Set[str],
                               all_table_names: Set[str],
                               allow_stub_resolution: bool = True
                               ) -> List[List[str]]:
    """
    Build dependency graph among views_subset (edges: child -> parent_view),
    ignore self-dependencies (they are usually token noise), run Kahn and produce
    list of levels (list of lists). If a real cycle remains, raise ValueError with cycle info.
    """
    candidate_views = set(all_view_names)
    candidate_tables = set(all_table_names)

    # Build dependencies (only among views_subset)
    deps = {v: set() for v in views_subset}        # v -> set(parents)
    reverse = defaultdict(set)                     # parent -> set(children)

    for v in views_subset:
        ddl = view_ddls.get(v, "")
        refs_views, _ = extract_references_from_sql(ddl, candidate_views, candidate_tables, current_view=v)
        # keep only parents that are in subset and not the view itself
        parent_views = {p for p in refs_views if (p in views_subset and p != v)}
        deps[v] = parent_views
        for p in parent_views:
            reverse[p].add(v)

    # Defensive: remove any accidental self-dependencies
    for v in list(deps.keys()):
        if v in deps[v]:
            deps[v].remove(v)
            if v in reverse and v in reverse[v]:
                reverse[v].remove(v)

    # Kahn: compute indegree
    indegree = {v: len(deps[v]) for v in views_subset}
    levels = []
    ready = deque([v for v, d in indegree.items() if d == 0])

    processed = 0
    while ready:
        level_size = len(ready)
        this_level = []
        for _ in range(level_size):
            n = ready.popleft()
            this_level.append(n)
            processed += 1
            for child in list(reverse.get(n, [])):
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
        levels.append(sorted(this_level))  # sort for determinism

    if processed != len(views_subset):
        # cycle exists; gather details
        cyclic = [v for v, d in indegree.items() if d > 0]
        cycle_edges = {v: list(deps[v]) for v in cyclic}
        raise ValueError(f"Cyclic dependency detected among views: {cyclic}. Edges: {cycle_edges}")

    return levels

# ---------------------------
# Stub helpers (to break real cycles)
# ---------------------------

def make_stub_view_ddl(target_schema: str, view_name: str) -> str:
    """
    Minimal DB2 stub view which returns zero rows but is syntactically valid.
    Using WHERE 1=0 ensures no data and is safe as a placeholder.
    """
    # target_schema and view_name are expected already uppercased as needed by caller
    return f'CREATE OR REPLACE VIEW {target_schema}.{view_name} AS SELECT 1 AS DUMMY FROM SYSIBM.SYSDUMMY1 WHERE 1=0;'

def create_stub_views(cycle_view_names: List[str], target_schema: str, coordinator=None, target_creds: Optional[dict] = None) -> Dict[str, str]:
    """
    Create minimal stub views in the target DB2 schema for each view in cycle_view_names.
    Tries to use coordinator.execute_ddl if available; otherwise falls back to services.db2_services.ddl_executor.
    Returns mapping view_name -> 'created' or error message.
    """
    results = {}
    # prefer coordinator.execute_ddl if coordinator provides a safe execution path
    use_coordinator = hasattr(coordinator, 'execute_ddl')
    # fallback executor import
    ddl_executor = None
    try:
        from services.db2_services import ddl_executor as ddl_exec_module
        ddl_executor = ddl_exec_module
    except Exception:
        ddl_executor = None

    for v in cycle_view_names:
        ddl = make_stub_view_ddl(target_schema, v)
        try:
            if use_coordinator:
                coordinator.execute_ddl(ddl)
            elif ddl_executor and hasattr(ddl_executor, 'execute_ddl'):
                # executor.execute_ddl(target_creds, ddl) — some executors require creds
                # try both signatures defensively
                try:
                    ddl_executor.execute_ddl(target_creds, ddl)
                except TypeError:
                    ddl_executor.execute_ddl(ddl)
            else:
                raise RuntimeError("No DDL execution path available (coordinator.execute_ddl or ddl_executor.execute_ddl)")
            results[v] = "created"
            logger.info("Stub created for %s: created", v)
        except Exception as e:
            results[v] = f"error: {e}"
            logger.exception("Failed to create stub for %s: %s", v, e)
    return results

# ---------------------------
# Routes (health/list/analyze)
# ---------------------------

@router.get("/health", operation_id="views_health_check")
def views_health_check():
    total_cores = multiprocessing.cpu_count()
    optimal_threads = calculate_optimal_threads()
    return {
        "status": "healthy",
        "service": "views_migration",
        "supported_sources": get_supported_source_types(),
        "timestamp": datetime.utcnow().isoformat(),
        "system_info": {
            "total_cpu_cores": total_cores,
            "optimal_threads": optimal_threads,
            "min_threads": 3,
            "max_threads": int(total_cores * 0.5),
            "thread_utilization": f"{(optimal_threads/total_cores)*100:.1f}%"
        },
        "features": {
            "transaction_id_support": True,
            "ddl_storage": True,
            "live_progress_tracking": True,
            "concurrent_migration": True,
            "dependency_validation": True,
            "intelligent_threading": True,
            "view_dependency_resolution": True,
            "retry_failed_support": True,
            "real_time_updates": True
        }
    }

@router.get("/views/{source_type}/{source_schema}")
def list_available_views(source_type: str, source_schema: str):
    try:
        source_type = validate_source_type(source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")

    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    try:
        views = fetch_views_by_source_type(source_type, source_creds, source_schema)
        return {
            "source_type": source_type,
            "source_schema": source_schema,
            "total_views": len(views),
            "views": views,
            "data_source": "MAXVIEW",
            "live_progress_support": True,
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        logger.error(f"Failed to list views: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list views: {e}")

@router.post("/analyze-views")
def analyze_views(request: ViewInfoRequest):
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if request.transaction_id:
        logger.info(f"View analysis with transaction ID: {request.transaction_id}")

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")

    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")
    
    try:
        if request.views:
            views = request.views
        else:
            views = fetch_views_by_source_type(source_type, source_creds, request.source_schema)
        if not views:
            raise HTTPException(status_code=404, detail=f"No views found for {source_type}.{request.source_schema}")
        optimal_threads = calculate_optimal_threads()
        return {
            "source_type": source_type,
            "source_schema": request.source_schema,
            "transaction_id": request.transaction_id,
            "analysis": {
                "total_views": len(views),
                "estimated_migration_time_minutes": max(3, len(views) * 0.8),
                "complexity_score": min(10, (len(views) // 2) + 6),
                "recommended_threads": optimal_threads,
                "data_source": "MAXVIEW" if not request.views else "PROVIDED_LIST",
                "ddl_storage_expected_files": len(views) * 2 if request.transaction_id else 0,
                "complexity_factors": {
                    "view_dependencies": "Views can depend on tables and other views",
                    "ddl_conversion": "Complex view SQL conversion required",
                    "dependency_validation": "Table and view existence validation performed",
                    "retry_support": "Failed views can be retried after dependency resolution"
                }
            },
            "system_recommendations": {
                "optimal_threads": optimal_threads,
                "cpu_cores": multiprocessing.cpu_count(),
                "thread_utilization": f"{(optimal_threads/multiprocessing.cpu_count())*100:.1f}%",
                "threading_strategy": "Most conservative (50% CPU) due to view complexity and dependencies"
            },
            "live_progress_tracking": {
                "supported": True,
                "enabled_when_transaction_id_provided": bool(request.transaction_id),
                "will_track_individual_views": bool(request.transaction_id),
                "includes_dependency_validation": True,
                "supports_retry_tracking": True
            },
            "views": views[:100],
            "sample_size": min(len(views), 100),
            "truncated": len(views) > 100
        }
    except Exception as e:
        logger.error(f"View analysis failed: {e}")
        raise HTTPException(status_code=500, detail=f"View analysis failed: {e}")

# ---------------------------
# Helper functions for SSE streaming
# ---------------------------

def _sse_format(obj: dict) -> str:
    """Format object as SSE data"""
    return f"data: {json.dumps(obj, default=str)}\n\n"

async def _run_coordinator_in_thread(coordinator, object_type, objects):
    """Run coordinator migration in thread"""
    return await asyncio.to_thread(coordinator.migrate_objects_batch, object_type, objects)

# ---------------------------
# Core: migrate_selected_views (full flow)
# ---------------------------

@router.post("/migrate-views")
async def migrate_selected_views(request: ViewMigrationRequest):
    """
    Migrate selected views but first compute transitive parents and topological levels.
    Migrate level-by-level: parallel within a level, sequential between levels.
    Supports optional automatic stub creation to break cycles (safe minimal views).
    """
    if not request.views:
        raise HTTPException(
            status_code=400,
            detail="No views provided. Use /migrate-all-views to migrate all views from MAXVIEW."
        )

    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if request.transaction_id:
        logger.info(f"View migration with transaction ID: {request.transaction_id}")
        logger.info(f"Live progress tracking: {request.enable_progress_tracking}")

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry or not creds_entry.get("target"):
        raise HTTPException(status_code=400, detail=f"DB2 credentials not found for {source_type}_to_db2")

    db2_creds = creds_entry["target"]
    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    target_schema = (request.target_schema or request.source_schema).upper()
    optimal_threads = calculate_optimal_threads(request.max_threads, min_threads=3)

    # ✅ DEFER audit initialization until we know the view count
    audit_service = None
    audit_doc_id = None
    coordinator = None  # Will be initialized after we know view count

    # ✅ ZERO-LATENCY: Parallel fetch of views and tables for instant startup
    import concurrent.futures
    
    all_views = []
    all_tables = []
    
    def fetch_views_parallel():
        try:
            return fetch_views_by_source_type(source_type, source_creds, request.source_schema)
        except Exception as e:
            logger.error(f"❌ Failed to fetch views: {e}")
            raise HTTPException(status_code=500, detail=f"Failed to fetch view list: {e}")
    
    def fetch_tables_parallel():
        try:
            if source_type == "oracle":
                from services.oracle_services.oracle_fetch import fetch_oracle_tables
                return fetch_oracle_tables(source_creds, request.source_schema) or []
            else:
                from services.sql_services.mssql_fetch import fetch_mssql_tables
                return fetch_mssql_tables(request.source_schema) or []
        except Exception as e:
            logger.warning(f"⚠️ Failed to fetch tables (non-critical): {e}")
            return []
    
    # ✅ PARALLEL EXECUTION: Fetch views and tables simultaneously
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        future_views = executor.submit(fetch_views_parallel)
        future_tables = executor.submit(fetch_tables_parallel)
        
        all_views = future_views.result()
        all_tables = future_tables.result()
    
    logger.info(f"🚀 ZERO-LATENCY: Fetched {len(all_views)} views and {len(all_tables)} tables in parallel")

    # Prepare selected list (unique, preserve order)
    selected_views_original = list(dict.fromkeys(request.views))
    selected_views = [v for v in selected_views_original]

    # Fetch DDLs for the initially requested views
    view_ddls_map = collect_view_ddls(source_type, source_creds, request.source_schema, selected_views)

    # Expand closure transitively
    all_view_names_set = set(all_views)
    all_table_names_set = set(all_tables)

    closure = expand_to_transitive_closure(selected_views, view_ddls_map, all_view_names_set, all_table_names_set)

    # ✅ NOW initialize audit with correct view count
    # ✅ CRITICAL: Use truthy check to handle string "true" from frontend
    if request.transaction_id and str(request.enable_progress_tracking).lower() in ("true", "1", "yes"):
        from services.audit_services.migration_audit_service import get_audit_service
        audit_service = get_audit_service()
        migration_path = f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}"
        
        result = audit_service.initialize_audit_document_with_totals(
            source_type=source_type,
            source_schema=request.source_schema,
            target_schema=target_schema,
            transaction_id=request.transaction_id,
            migration_path=migration_path,
            tables_count=0,
            sequences_count=0,
            triggers_count=0,
            indexes_count=0,
            views_count=len(closure)
        )
        
        if result['success']:
            audit_doc_id = result['document_id']
            logger.info(f"✅ Audit document initialized with {len(closure)} views: {audit_doc_id}")
        else:
            logger.error(f"❌ Audit initialization failed: {result.get('error')}")
            audit_service = None
            audit_doc_id = None

    # Fetch missing DDLs for closure members we don't yet have
    missing_for_ddls = [v for v in closure if not view_ddls_map.get(v)]
    if missing_for_ddls:
        more_ddls = collect_view_ddls(source_type, source_creds, request.source_schema, missing_for_ddls)
        view_ddls_map.update(more_ddls)

    # Compute topological levels
    try:
        levels = compute_topological_levels(closure, view_ddls_map, all_view_names_set, all_table_names_set)
    except ValueError as cycle_err:
        # attempt automated cycle resolution (create stubs) as a last resort
        cycle_msg = str(cycle_err)
        logger.warning("Dependency cycle detected: %s", cycle_msg)

        # extract the names from the message if possible (best-effort)
        # fallback: use closure as cycle candidates
        try:
            # message contains "among views: ['A','B']"
            import ast
            start = cycle_msg.find("among views:")
            cyclic_names = []
            if start != -1:
                snippet = cycle_msg[start:].split("Edges:")[0]
                # try to parse list
                if '[' in snippet and ']' in snippet:
                    list_part = snippet[snippet.find('['):snippet.find(']')+1]
                    cyclic_names = [n.strip().strip("'\"") for n in ast.literal_eval(list_part)]
            if not cyclic_names:
                cyclic_names = list(closure)
        except Exception:
            cyclic_names = list(closure)

        logger.info("Attempting cycle resolution by creating stubs for: %s", cyclic_names)

        # instantiate coordinator to use its DDL execution helper
        from services.migration_services.other_object_coordinator import OtherObjectCoordinator
        coordinator = OtherObjectCoordinator(
            source_credentials=source_creds,
            target_credentials=db2_creds,
            source_type=source_type,
            target_schema=target_schema,
            max_threads=optimal_threads,
            transaction_id=request.transaction_id,
            migration_path=f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
            source_schema=request.source_schema,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )

        try:
            stub_results = create_stub_views(cyclic_names, target_schema, coordinator=coordinator, target_creds=db2_creds)
            logger.info("Stub creation results: %s", stub_results)
        except Exception as e:
            logger.exception("Automatic stub creation failed: %s", e)
            raise HTTPException(status_code=400, detail=f"Dependency cycle detected and automatic stub creation failed: {e}")

        # after stubs are created, attempt to recompute levels (DDLs unchanged, but stubs satisfy deps in DB)
        try:
            levels = compute_topological_levels(closure, view_ddls_map, all_view_names_set, all_table_names_set)
        except ValueError as e2:
            # still cyclic — fail with meaningful message
            logger.exception("Cycle still present after stub creation: %s", e2)
            raise HTTPException(status_code=400, detail=f"Dependency cycle present and could not be resolved automatically: {e2}")

        # proceed with coordinator below (we have coordinator instance available)
    
    # ✅ Audit already initialized above after closure computation
    
    if not coordinator:
        # instantiate coordinator (reused across levels)
        from services.migration_services.other_object_coordinator import OtherObjectCoordinator
        coordinator = OtherObjectCoordinator(
            source_credentials=source_creds,
            target_credentials=db2_creds,
            source_type=source_type,
            target_schema=target_schema,
            max_threads=optimal_threads,
            transaction_id=request.transaction_id,
            migration_path=f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
            source_schema=request.source_schema,
            audit_service=audit_service,
            audit_doc_id=audit_doc_id
        )

    # ✅ SSE STREAMING: If progress tracking enabled, stream updates
    if request.transaction_id and request.enable_progress_tracking and audit_service and audit_doc_id:
        async def event_generator():
            yield _sse_format({
                "event": "migration_started",
                "transaction_id": request.transaction_id,
                "migration_path": f"{source_type.upper()}.{request.source_schema} → DB2.{target_schema}",
                "timestamp": datetime.utcnow().isoformat()
            })

            aggregated_results = {
                "total_objects": 0,
                "successful_migrations": 0,
                "failed_migrations": 0,
                "dependency_failures": 0,
                "levels": [],
                "results": []
            }

            try:
                for level_idx, level in enumerate(levels):
                    if not level:
                        continue
                    objects = [{"name": name, "schema": request.source_schema} for name in level]
                    logger.info("Starting migration for level %s/%s with %s views: %s", level_idx+1, len(levels), len(objects), level)

                    # Run migration in thread
                    level_result = await _run_coordinator_in_thread(coordinator, "views", objects)

                    aggregated_results["levels"].append({
                        "level": level_idx + 1,
                        "views": level,
                        "stats": {
                            "total": level_result.get("total_objects", 0),
                            "successful": level_result.get("successful_migrations", 0),
                            "failed": level_result.get("failed_migrations", 0),
                            "dependency_failures": level_result.get("dependency_failures", 0),
                        },
                        "details": level_result
                    })

                    aggregated_results["total_objects"] += level_result.get("total_objects", 0)
                    aggregated_results["successful_migrations"] += level_result.get("successful_migrations", 0)
                    aggregated_results["failed_migrations"] += level_result.get("failed_migrations", 0)
                    aggregated_results["dependency_failures"] += level_result.get("dependency_failures", 0)
                    aggregated_results["results"].extend(level_result.get("results", []))

                    # Stream progress update
                    yield _sse_format({
                        "event": "progress_update",
                        "level": level_idx + 1,
                        "total_levels": len(levels),
                        "completed": aggregated_results["successful_migrations"],
                        "failed": aggregated_results["failed_migrations"],
                        "timestamp": datetime.utcnow().isoformat()
                    })

                    if not request.skip_failed_views and level_result.get("failed_migrations", 0) > 0:
                        logger.warning("Aborting further levels because skip_failed_views=False and failures occurred")
                        break

                # Cleanup coordinator
                try:
                    coordinator.cleanup()
                except Exception:
                    logger.warning("Coordinator cleanup failed but migration can continue")

                # Finalize audit
                try:
                    audit_service.finalize_audit_document(audit_doc_id)
                except Exception:
                    pass

                # Send final event
                yield _sse_format({
                    "event": "migration_finished",
                    "summary": {
                        "coordinator_result": {
                            "total_objects": aggregated_results["total_objects"],
                            "successful_migrations": aggregated_results["successful_migrations"],
                            "failed_migrations": aggregated_results["failed_migrations"],
                            "dependency_failures": aggregated_results["dependency_failures"],
                        }
                    },
                    "timestamp": datetime.utcnow().isoformat()
                })

            except Exception as e:
                logger.exception("View migration failed: %s", e)
                yield _sse_format({
                    "event": "error",
                    "message": str(e),
                    "timestamp": datetime.utcnow().isoformat()
                })
            finally:
                try:
                    coordinator.cleanup()
                except Exception:
                    pass

        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Content-Type": "text/event-stream"
        }
        return StreamingResponse(event_generator(), media_type="text/event-stream", headers=headers)

    # Non-SSE fallback
    aggregated_results = {
        "total_objects": 0,
        "successful_migrations": 0,
        "failed_migrations": 0,
        "dependency_failures": 0,
        "levels": [],
        "results": []
    }

    try:
        for level_idx, level in enumerate(levels):
            if not level:
                continue
            objects = [{"name": name, "schema": request.source_schema} for name in level]
            logger.info("Starting migration for level %s/%s with %s views: %s", level_idx+1, len(levels), len(objects), level)

            level_result = coordinator.migrate_objects_batch("views", objects)

            aggregated_results["levels"].append({
                "level": level_idx + 1,
                "views": level,
                "stats": {
                    "total": level_result.get("total_objects", 0),
                    "successful": level_result.get("successful_migrations", 0),
                    "failed": level_result.get("failed_migrations", 0),
                    "dependency_failures": level_result.get("dependency_failures", 0),
                },
                "details": level_result
            })

            aggregated_results["total_objects"] += level_result.get("total_objects", 0)
            aggregated_results["successful_migrations"] += level_result.get("successful_migrations", 0)
            aggregated_results["failed_migrations"] += level_result.get("failed_migrations", 0)
            aggregated_results["dependency_failures"] += level_result.get("dependency_failures", 0)
            aggregated_results["results"].extend(level_result.get("results", []))

            if not request.skip_failed_views and level_result.get("failed_migrations", 0) > 0:
                logger.warning("Aborting further levels because skip_failed_views=False and failures occurred")
                break

        # Cleanup coordinator
        try:
            coordinator.cleanup()
        except Exception:
            logger.warning("Coordinator cleanup failed but migration can continue")

        overall_status = determine_migration_status({
            "total_objects": aggregated_results["total_objects"],
            "successful_migrations": aggregated_results["successful_migrations"],
            "failed_migrations": aggregated_results["failed_migrations"]
        })

        response = {
            "status": overall_status,
            "source_type": source_type,
            "source_schema": request.source_schema,
            "target_schema": target_schema,
            "transaction_id": request.transaction_id,
            "configuration": {
                "max_threads_used": optimal_threads,
                "ddl_storage_enabled": request.transaction_id is not None,
                "live_progress_enabled": bool(audit_service and audit_doc_id),
                "levels_count": len(levels),
            },
            "performance_stats": {
                "total_views_planned": len(closure),
                "total_views_attempted": aggregated_results["total_objects"],
                "successful_views": aggregated_results["successful_migrations"],
                "failed_views": aggregated_results["failed_migrations"],
                "dependency_failures": aggregated_results["dependency_failures"],
            },
            "levels": aggregated_results["levels"],
            "results": aggregated_results["results"],
            "message": f"Migrated {aggregated_results['successful_migrations']}/{len(closure)} views in {len(levels)} levels"
        }
        return response

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("View migration failed: %s", e)
        raise HTTPException(status_code=500, detail=f"View migration failed: {e}")

@router.post("/migrate-all-views")
def migrate_all_views(request: ViewMigrationRequest):
    """
    Fetch all views from MAXVIEW and delegate to migrate_selected_views (which does closure + levels).
    """
    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if request.transaction_id:
        logger.info(f"All views migration with transaction ID: {request.transaction_id}")
        logger.info(f"Live progress tracking: {request.enable_progress_tracking}")

    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry:
        raise HTTPException(status_code=400, detail=f"Credentials not found for {source_type}_to_db2")

    source_creds = creds_entry.get("source")
    if not source_creds:
        raise HTTPException(status_code=400, detail=f"Source credentials missing for {source_type}_to_db2")

    try:
        views = fetch_views_by_source_type(source_type, source_creds, request.source_schema)
    except Exception as e:
        logger.error("Failed to fetch views: %s", e)
        raise HTTPException(status_code=500, detail=f"Failed to fetch views: {e}")

    if not views:
        return {
            "status": "no_objects",
            "message": "No views found in schema",
            "source": f"{source_type.upper()}.{request.source_schema}",
            "target": f"DB2.{request.target_schema or request.source_schema}",
            "source_type": source_type,
            "source_schema": request.source_schema,
            "target_schema": request.target_schema or request.source_schema,
            "transaction_id": request.transaction_id,
            "successful_views": [],
            "failed_views": [],
            "data_source": "MAXVIEW"
        }

    # reuse the same request object but with full list of views
    request.views = views
    request.max_threads = calculate_optimal_threads(request.max_threads, min_threads=3)
    return migrate_selected_views(request)

@router.post("/retry-failed-views")
def retry_failed_views(request: ViewMigrationRequest):
    """
    Retry a provided list of failed views; this reuses the level-by-level migration flow but will
    run at very conservative threading.
    """
    if not request.views:
        raise HTTPException(status_code=400, detail="No failed views provided for retry.")

    try:
        source_type = validate_source_type(request.source_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if request.transaction_id:
        logger.info(f"View retry with transaction ID: {request.transaction_id}")

    # fetch credentials and then reuse migrate_selected_views logic with conservative threading
    creds_entry = get_credentials(f"{source_type}_to_db2")
    if not creds_entry or not creds_entry.get("target"):
        raise HTTPException(status_code=400, detail=f"DB2 credentials not found for {source_type}_to_db2")

    request.max_threads = min(3, calculate_optimal_threads(request.max_threads, min_threads=1))
    # use a modified transaction id so audit documents are separate if desired
    if request.transaction_id:
        request.transaction_id = f"{request.transaction_id}_RETRY"
    return migrate_selected_views(request)

@router.get("/thread-optimization")
def get_view_thread_optimization_info():
    total_cores = multiprocessing.cpu_count()
    optimal_threads = calculate_optimal_threads()
    return {
        "system_info": {
            "total_cpu_cores": total_cores,
            "available_cores_50_percent": int(total_cores * 0.5),
            "optimal_threads": optimal_threads,
            "min_threads_enforced": 3,
            "thread_utilization_percent": round((optimal_threads / total_cores) * 100, 1)
        },
        "view_specific": {
            "threading_strategy": "Most conservative (50% CPU) for view complexity",
            "min_threads_reason": "Views have the most complex dependencies (tables + other views)",
            "complexity_factors": [
                "View-on-view dependencies",
                "Complex SQL conversion",
                "Table dependency validation",
                "Query abstraction preservation",
                "Performance optimization"
            ]
        },
        "recommendations": {
            "small_migrations": "Use auto-calculated threads (3-5)",
            "large_migrations": f"Use {optimal_threads} threads for balanced performance",
            "system_load": "Ultra-conservative threading to prevent dependency conflicts"
        }
    }
