# Progress Counter Double-Counting Fix

## Issue Summary
**Problem**: Progress counter showing 22/11 (200%) instead of 11/11 (100%)
- Backend logs: `📊 Progress Updates Sent: 22/11`
- UI display: `0/11 Processed (0.0%)` (invalid data causes UI to show 0)

## Root Cause Analysis

### The Double-Counting Bug
The progress counter (`self.completed_objects`) was being incremented **twice per object**:

1. **First increment**: Inside [`migrate_object()`](backend/services/migration_services/other_object_coordinator.py:840) via `update_object_completion()`
2. **Second increment**: Inside the executor loop at line 1442 (now removed)

### Why This Happened
The code had two layers of progress tracking:
- **Inner layer**: `migrate_object()` called `update_object_completion()` on success/failure
- **Outer layer**: The executor loop also incremented the counter when processing results

This caused objects to be counted twice, especially problematic with retry logic where an object could be counted 3+ times if it failed and retried.

## The Fix

### Changes Made

#### 1. Removed Duplicate Increment in Executor Loop
**File**: [`other_object_coordinator.py`](backend/services/migration_services/other_object_coordinator.py:1441)

```python
# ❌ BEFORE (Line 1442):
with self.stats_lock:
    self.completed_objects += 1  # ← DUPLICATE INCREMENT
    if result.success: successful_migrations += 1
    else: failed_migrations += 1

# ✅ AFTER:
# ✅ FIX: Don't increment here - update_object_completion() already does it (line 322)
with self.stats_lock:
    if result.success: successful_migrations += 1
    else: failed_migrations += 1
```

#### 2. Moved Progress Updates to Retry Wrapper
**File**: [`other_object_coordinator.py`](backend/services/migration_services/other_object_coordinator.py:888-975)

**Problem**: `migrate_object()` was calling `update_object_completion()` on every attempt, causing multiple increments during retries.

**Solution**: Removed all `update_object_completion()` calls from `migrate_object()` and moved them to `migrate_object_with_retry()` to ensure **exactly one increment per object**, regardless of retry attempts.

```python
# ✅ FIXED: Progress updated ONCE in retry wrapper
def migrate_object_with_retry(...):
    for attempt in range(max_retries):
        result = self.migrate_object(...)  # No progress update inside
        
        if result.success:
            # ✅ Update progress ONCE on success
            self.update_object_completion(object_type, object_name, True)
            return result
        else:
            if not is_retryable or attempt == max_retries - 1:
                # ✅ Update progress ONCE on final failure
                self.update_object_completion(object_type, object_name, False)
                return result
```

#### 3. Removed Progress Updates from migrate_object()
**Locations Fixed**:
- Line 651: DDL fetch failure
- Line 795: Dependency validation failure  
- Line 840: Successful migration
- Line 856: Execution failure
- Line 873: Exception handling

All replaced with comment:
```python
# ✅ FIX: Don't call update_object_completion here - retry wrapper handles it
```

## Impact

### Before Fix
```
Object 1: Attempt 1 (fail) → counter = 1
Object 1: Attempt 2 (fail) → counter = 2  
Object 1: Attempt 3 (success) → counter = 3
Object 1: Executor loop → counter = 4  ← DUPLICATE!

Result: 11 objects × ~2 increments = 22/11 (200%)
```

### After Fix
```
Object 1: Attempt 1 (fail) → counter = 0
Object 1: Attempt 2 (fail) → counter = 0
Object 1: Attempt 3 (success) → counter = 1  ← ONCE!

Result: 11 objects × 1 increment = 11/11 (100%)
```

## Testing Verification

### Expected Behavior
1. **Backend logs** should show: `📊 Progress Updates Sent: 11/11`
2. **UI display** should show: `11/11 Processed (100.0%)`
3. **Progress tracking** should increment exactly once per object
4. **Retry attempts** should not affect the counter

### Test Scenarios
- ✅ Object succeeds on first attempt → counter += 1
- ✅ Object fails after 3 retries → counter += 1
- ✅ Object succeeds on retry attempt 2 → counter += 1
- ✅ 11 objects migrated → counter = 11/11 (not 22/11)

## Related Files Modified
1. [`backend/services/migration_services/other_object_coordinator.py`](backend/services/migration_services/other_object_coordinator.py)
   - Lines 651, 795, 840, 856, 873: Removed duplicate progress updates
   - Lines 905, 938, 954, 967: Added single progress update in retry wrapper
   - Line 1442: Removed duplicate increment in executor loop

## Technical Details

### Progress Update Flow (After Fix)
```
migrate_object_with_retry()
├── Attempt 1: migrate_object() → returns result (no progress update)
├── Attempt 2: migrate_object() → returns result (no progress update)
├── Attempt 3: migrate_object() → returns result (no progress update)
└── Final: update_object_completion() → counter += 1 (ONCE!)
```

### Thread Safety
The fix maintains thread safety via `self.stats_lock`:
```python
def update_object_completion(self, object_type: str, object_name: str, success: bool):
    with self.stats_lock:
        self.completed_objects += 1  # Thread-safe increment
        self.current_object = None
```

## Status
✅ **FIXED** - Progress counter now increments exactly once per object, regardless of retry attempts.

---
**Date**: 2026-01-21  
**Issue**: Progress counter double-counting (22/11 instead of 11/11)  
**Resolution**: Centralized progress updates in retry wrapper, removed duplicates from inner functions