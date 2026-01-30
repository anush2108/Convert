# Complexity Path Refactoring - Duplicate Code Audit

**Date**: 2026-01-21  
**Scope**: Complexity Analysis Connection Testing  
**Goal**: Eliminate duplicate connection logic and use centralized factories

---

## Executive Summary

The complexity analysis path contains **~215 lines of duplicate connection code** that reimplements the same SSL/TLS and Driver 18 logic already present in the centralized factories. This refactoring will eliminate this duplication while maintaining the JSON-based credential storage required for the complexity feature.

---

## Files to Refactor

### 1. `backend/routes/complex_compute/complex_source_test.py`
**Current State**: 440 lines  
**Duplicate Code**: ~160 lines (36% of file)

#### Duplicate Functions to Remove

##### A. `test_oracle_connection()` (Lines 180-279, ~100 lines)
**Duplicates**: [`oracle_connection.py`](backend/connections/oracle_connection.py:1) logic

```python
# DUPLICATE LOGIC (100 lines):
def test_oracle_connection(params: Dict[str, Any]) -> tuple[bool, str, str]:
    """Manual Oracle connection with SSL wallet handling"""
    from connections.oracle_connection import build_oracle_dsn
    import tempfile
    import shutil
    
    connection = None
    connection_id = str(uuid.uuid4())
    temp_wallet_dir = None
    
    try:
        # Manual DSN building
        dsn = build_oracle_dsn(host, port, sid, service_name, security)
        
        # Manual SSL certificate handling (duplicates centralized logic)
        if security == "SSL" and ssl_cert:
            temp_wallet_dir = tempfile.mkdtemp(prefix="oracle_wallet_complexity_")
            cert_path = os.path.join(temp_wallet_dir, "ewallet.pem")
            with open(cert_path, 'w') as f:
                f.write(ssl_cert["content"])
            wallet_location = temp_wallet_dir
        
        # Manual connection (duplicates centralized factory)
        if wallet_location:
            connection = oracledb.connect(
                user=user, password=password, dsn=dsn,
                wallet_location=wallet_location, wallet_password=None
            )
        else:
            connection = oracledb.connect(user=user, password=password, dsn=dsn)
        
        # Manual test query
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM DUAL")
        result = cursor.fetchone()
        cursor.close()
        
        return True, "Oracle connection successful", connection_id
        
    except oracledb.Error as e:
        return False, f"Oracle connection failed: {str(e)}", connection_id
    finally:
        # Manual cleanup (duplicates centralized cleanup)
        if connection:
            connection.close()
        if temp_wallet_dir and os.path.exists(temp_wallet_dir):
            shutil.rmtree(temp_wallet_dir)
```

**Issues**:
- Duplicates SSL wallet creation logic from `oracle_connection.py`
- Manual tempfile management (already handled by centralized factory)
- Manual connection cleanup (already handled by context manager)
- No reuse of centralized error handling

##### B. `test_mssql_connection()` (Lines 281-335, ~55 lines)
**Duplicates**: [`sql_connection.py`](backend/connections/sql_connection.py:1) logic

```python
# DUPLICATE LOGIC (55 lines):
def test_mssql_connection(params: Dict[str, Any]) -> tuple[bool, str, str]:
    """Manual MSSQL connection with Driver 18 handling"""
    connection = None
    connection_id = str(uuid.uuid4())
    
    try:
        # Manual driver detection (duplicates centralized logic)
        available_drivers = [d for d in pyodbc.drivers() if 'SQL Server' in d]
        if not available_drivers:
            return False, "No ODBC driver for SQL Server found", connection_id
        driver = available_drivers[0]
        
        # Manual connection string building (duplicates build_mssql_connection_string)
        conn_str = (
            f"DRIVER={{{driver}}};"
            f"SERVER={server},{port};"
            f"DATABASE={database};"
            f"UID={user};"
            f"PWD={password};"
            f"Encrypt=no;"  # ⚠️ HARDCODED - should use centralized logic
            f"TrustServerCertificate=no;"  # ⚠️ HARDCODED - should use centralized logic
            f"APP=DB_Complexity_Tool"
        )
        
        # Manual connection (duplicates centralized factory)
        connection = pyodbc.connect(conn_str, timeout=30)
        
        # Manual test query
        cursor = connection.cursor()
        cursor.execute("SELECT 1 as test_column")
        result = cursor.fetchone()
        cursor.close()
        
        return True, "MSSQL connection successful", connection_id
        
    except pyodbc.Error as e:
        return False, f"MSSQL connection failed: {str(e)}", connection_id
    finally:
        # Manual cleanup
        if connection:
            connection.close()
```

**Issues**:
- Duplicates driver detection from `sql_connection.py`
- Hardcoded `Encrypt=no` and `TrustServerCertificate=no` (should use centralized SSL logic)
- Manual connection string building (already in `build_mssql_connection_string`)
- No reuse of centralized error handling
- **CRITICAL**: Doesn't inherit Driver 18 SSL fixes for self-signed certificates

---

### 2. `backend/services/complexity_services/ai_complexity_mssql.py`
**Current State**: 320 lines  
**Duplicate Code**: ~55 lines (17% of file)

#### Duplicate Function to Remove

##### `get_mssql_connection()` (Lines 71-125, ~55 lines)
**Duplicates**: [`sql_connection.py::get_mssql_connection()`](backend/connections/sql_connection.py:1)

```python
# DUPLICATE LOGIC (55 lines):
@contextmanager
def get_mssql_connection():
    """Manual MSSQL connection context manager"""
    connection = None
    try:
        # Manual credential loading
        creds = get_mssql_credentials()
        
        # Manual connection string building (duplicates centralized logic)
        conn_str = build_mssql_connection_string(
            server=creds['server'],
            database=creds['database'],
            user=creds['user'],
            password=creds['password'],
            port=int(creds.get('port', 1433)),
            encrypt=creds.get('encrypt', 'no'),
            trust_server_certificate=creds.get('trust_server_certificate', 'no'),
            ssl_cert_path=creds.get('ssl_cert_path')
        )
        
        # Manual connection (duplicates centralized factory)
        connection = pyodbc.connect(conn_str, timeout=30)
        logger.info("MSSQL connection established successfully")
        
        yield connection
        
    except pyodbc.Error as e:
        error_msg = f"MSSQL connection failed: {str(e)}"
        logger.error(error_msg)
        raise MSSQLComplexityError(error_msg)
    except Exception as e:
        error_msg = f"Unexpected error creating MSSQL connection: {str(e)}"
        logger.error(error_msg)
        raise MSSQLComplexityError(error_msg)
    finally:
        # Manual cleanup
        if connection:
            try:
                connection.close()
                logger.info("MSSQL connection closed")
            except Exception as e:
                logger.warning(f"Error closing MSSQL connection: {e}")
```

**Issues**:
- Duplicates entire connection context manager from `sql_connection.py`
- Manual `pyodbc.connect()` call (should use centralized factory)
- Doesn't inherit SSL/TLS improvements from centralized factory
- Custom error handling instead of using centralized patterns

---

## Total Duplicate Code

| File | Duplicate Lines | Percentage |
|------|----------------|------------|
| `complex_source_test.py` | ~160 lines | 36% of file |
| `ai_complexity_mssql.py` | ~55 lines | 17% of file |
| **TOTAL** | **~215 lines** | **28% average** |

---

## Security & Compliance Issues

### Current Problems

1. **Hardcoded SSL Settings**
   - `complex_source_test.py` line 307: `Encrypt=no;` (hardcoded)
   - `complex_source_test.py` line 308: `TrustServerCertificate=no;` (hardcoded)
   - **Issue**: Doesn't adapt to self-signed certificates or SSL requirements

2. **Missing Driver 18 Compliance**
   - Complexity path doesn't inherit Driver 18 SSL fixes
   - Self-signed certificates will fail in complexity testing
   - Inconsistent behavior between migration and complexity paths

3. **Duplicate SSL Logic**
   - Oracle SSL wallet handling duplicated in `test_oracle_connection()`
   - MSSQL SSL handling duplicated in `test_mssql_connection()`
   - No reuse of centralized SSL certificate management

4. **Inconsistent Error Handling**
   - Different error messages for same failure modes
   - No standardized error types
   - Harder to debug issues across paths

---

## Refactoring Strategy

### Phase 1: Update `complex_source_test.py`

#### Remove Duplicate Functions
- ❌ Delete `test_oracle_connection()` (100 lines)
- ❌ Delete `test_mssql_connection()` (55 lines)

#### Replace with Centralized Calls
```python
# NEW APPROACH - Use centralized factories with JSON credentials
from connections.oracle_connection import test_oracle_connection_with_creds
from connections.sql_connection import test_mssql_connection_with_creds

@router.post("/complexity-source-test")
async def complexity_source_test(params: ConnectionTestRequest):
    # Decrypt credentials
    params_dict = params.dict()
    params_dict["user"] = decrypt_aes(params_dict["user"])
    params_dict["password"] = decrypt_aes(params_dict["password"])
    
    # Use centralized test functions (inherits SSL/TLS logic)
    if db_type == "oracle":
        success, message = test_oracle_connection_with_creds(params_dict)
    elif db_type == "mssql":
        success, message = test_mssql_connection_with_creds(params_dict)
    
    # Keep JSON storage logic (complexity-specific)
    if success:
        clear_and_store_connection(db_type, params_dict, connection_id)
```

### Phase 2: Update `ai_complexity_mssql.py`

#### Remove Duplicate Function
- ❌ Delete local `get_mssql_connection()` (55 lines)

#### Replace with Centralized Factory
```python
# NEW APPROACH - Use centralized factory with JSON credentials
from connections.sql_connection import get_mssql_connection

def fetch_mssql_values(schema: str) -> Dict[str, Any]:
    # Load credentials from JSON (complexity-specific)
    creds = get_mssql_credentials()
    
    # Use centralized factory with provided credentials
    with get_mssql_connection(provided_creds=creds) as conn:
        cursor = conn.cursor()
        # ... existing query logic ...
```

---

## Expected Benefits

### 1. Code Reduction
- **Before**: 655 total lines (complex_source_test.py + ai_complexity_mssql.py)
- **After**: ~440 total lines
- **Reduction**: ~215 lines (33% reduction)

### 2. Security Improvements
- ✅ Inherits Driver 18 SSL compliance
- ✅ Automatic self-signed certificate support
- ✅ Consistent SSL/TLS configuration
- ✅ Centralized security updates

### 3. Maintainability
- ✅ Single source of truth for connection logic
- ✅ Consistent error handling
- ✅ Easier to debug
- ✅ Reduced testing surface

### 4. Feature Parity
- ✅ Complexity path matches migration path behavior
- ✅ Same SSL certificate handling
- ✅ Same driver detection
- ✅ Same error messages

---

## Implementation Plan

### Step 1: Add Dual-Mode Support to Centralized Factories
Update `sql_connection.py` and `oracle_connection.py` to accept optional `provided_creds` parameter:

```python
def get_mssql_connection(provided_creds: Optional[Dict] = None):
    """
    Get MSSQL connection from CouchDB or provided credentials.
    
    Args:
        provided_creds: Optional credentials dict (for complexity analysis)
                       If None, reads from CouchDB (for migration)
    """
    if provided_creds:
        # Use provided credentials (complexity path)
        creds = provided_creds
    else:
        # Read from CouchDB (migration path)
        creds = load_credentials_from_couchdb()
    
    # ... rest of connection logic (shared)
```

### Step 2: Refactor `complex_source_test.py`
- Remove `test_oracle_connection()` and `test_mssql_connection()`
- Use centralized test functions
- Keep JSON storage logic

### Step 3: Refactor `ai_complexity_mssql.py`
- Remove local `get_mssql_connection()`
- Use centralized factory with `provided_creds`
- Keep JSON credential loading

### Step 4: Validation
- Test Oracle SSL connections in complexity path
- Test MSSQL self-signed certificates in complexity path
- Verify JSON credential storage still works
- Confirm error messages are consistent

---

## Risk Assessment

### Low Risk
- ✅ Centralized factories already tested in migration path
- ✅ JSON credential storage logic unchanged
- ✅ API contracts unchanged
- ✅ Frontend unchanged

### Mitigation
- Keep JSON file format identical
- Maintain same API response structure
- Add integration tests for complexity path
- Document credential flow differences

---

## Success Criteria

- [ ] ~215 lines of duplicate code removed
- [ ] Complexity path uses centralized factories
- [ ] SSL/TLS behavior consistent across paths
- [ ] Self-signed certificates work in complexity testing
- [ ] JSON credential storage still functional
- [ ] All tests passing
- [ ] Documentation updated

---

**Status**: Ready for implementation  
**Estimated Effort**: 2-3 hours  
**Risk Level**: Low (well-tested centralized factories)