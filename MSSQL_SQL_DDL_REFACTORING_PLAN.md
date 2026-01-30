# sql_ddl.py Refactoring Plan

**File**: `backend/services/sql_services/sql_ddl.py`  
**Size**: 941 lines  
**Complexity**: HIGH  
**Priority**: P1 (Critical)

---

## Current State Analysis

### Functions Requiring Refactoring (10 total)

1. **fetch_mssql_table_ddl_with_metadata**(creds: dict, schema: str, table: str) - Line 252
2. **fetch_mssql_table_ddl**(creds: dict, schema: str, table: str) - Line 422
3. **fetch_mssql_view_ddl**(creds: dict, schema: str, view: str) - Line 435
4. **get_mssql_sequence_metadata**(creds: dict, schema: str, sequence: str) - Line 491
5. **fetch_mssql_sequence_ddl**(creds: dict, schema: str, sequence: str) - Line 559
6. **fetch_mssql_index_ddl**(creds: dict, schema: str, index: str) - Line 631
7. **fetch_mssql_trigger_ddl**(creds: dict, schema: str, trigger: str, table_name: Optional[str]) - Line 738
8. **fetch_mssql_procedure_ddl**(creds: dict, schema: str, procedure: str) - Line 806
9. **fetch_multiple_mssql_ddls**(creds: dict, schema: str, tables: List[str]) - Line 856
10. **get_mssql_database_objects**(creds: dict, schema: str) - Line 879

### Manual pyodbc.connect() Calls (3 total)

1. Line 521: `conn = pyodbc.connect(conn_str, timeout=60)` in get_mssql_sequence_metadata()
2. Line 582: `conn = pyodbc.connect(conn_str, timeout=60)` in fetch_mssql_sequence_ddl()
3. (Third instance needs verification)

---

## Refactoring Strategy

### Phase 1: Remove `creds` Parameter
- Remove `creds: dict` from all 10 function signatures
- Functions will use centralized `get_mssql_connection()` from CouchDB

### Phase 2: Convert to Context Manager Pattern
**Before**:
```python
def fetch_mssql_table_ddl(creds: dict, schema: str, table: str):
    conn = cursor = None
    try:
        conn = get_mssql_connection(creds)  # OLD: Local function with creds
        cursor = conn.cursor()
        # ... work ...
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
```

**After**:
```python
def fetch_mssql_table_ddl(schema: str, table: str):
    with get_mssql_connection() as conn:  # NEW: Centralized context manager
        cursor = conn.cursor()
        # ... work ...
        # Automatic cleanup via context manager
```

### Phase 3: Remove Manual pyodbc.connect()
Replace all `pyodbc.connect()` calls with centralized context manager.

### Phase 4: Update Function Callers
All callers of these functions must be updated to NOT pass `creds` parameter.

---

## Implementation Steps

### Step 1: Update Function Signatures
Remove `creds: dict,` from all 10 functions.

### Step 2: Replace Connection Pattern
For each function:
1. Remove `conn = cursor = None` initialization
2. Remove `try/finally` blocks for manual cleanup
3. Wrap logic in `with get_mssql_connection() as conn:`
4. Remove manual `conn.close()` and `cursor.close()` calls

### Step 3: Fix Manual Connections
Replace:
```python
conn_str = build_mssql_connection_string(...)
conn = pyodbc.connect(conn_str, timeout=60)
```

With:
```python
with get_mssql_connection() as conn:
    # Use connection
```

### Step 4: Update Callers
Search for all calls to these 10 functions and remove `creds` argument.

---

## Risk Assessment

**HIGH RISK AREAS**:
1. **fetch_mssql_table_ddl_with_metadata** - Complex LOB detection logic (100+ lines)
2. **fetch_multiple_mssql_ddls** - Batch processing, may call other functions
3. **get_mssql_database_objects** - May be called from multiple places

**MITIGATION**:
- Test each function individually after refactoring
- Verify all callers are updated
- Ensure context manager properly handles exceptions

---

## Expected Outcomes

### Code Reduction
- Remove ~50 lines of manual connection/cleanup code
- Remove duplicate `get_mssql_connection()` function (already done)
- Remove unused imports: `pyodbc` (if no other usage)

### Security Enhancement
- All connections use centralized SSL/encryption logic
- Credentials read from secure CouchDB storage
- No manual credential handling in service layer

### Maintainability
- Single source of truth for MSSQL connections
- Automatic resource cleanup via context managers
- Consistent error handling across all functions

---

## Testing Checklist

After refactoring:
- [ ] All 10 functions compile without errors
- [ ] No `creds` parameter in any function signature
- [ ] All `pyodbc.connect()` calls removed
- [ ] All callers updated (no `creds` argument passed)
- [ ] Context managers properly handle exceptions
- [ ] SSL connections work with self-signed certificates
- [ ] No resource leaks (connections properly closed)

---

## Next Steps

1. Execute refactoring for all 10 functions
2. Search for and update all callers
3. Remove unused imports
4. Test with actual MSSQL connection
5. Move to next P1 file (mssql_fetch.py)
