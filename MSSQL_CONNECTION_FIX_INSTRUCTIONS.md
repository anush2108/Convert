# MSSQL Connection Fix - Deployment Instructions

## ✅ Backend Code is Working!

The terminal test confirmed that the MSSQL connection logic works perfectly:

```
✅ SUCCESS!
Message: MSSQL connection successful and credentials saved
Connection ID: mssql_9.30.108.130_sa
```

## 🔧 Changes Made

### 1. Backend Files Updated
- **`backend/routes/test_connection.py`**: Added `security` field to `MSSQLConnectionParams` Pydantic model
- **`backend/connections/sql_connection.py`**: 
  - Set `TrustServerCertificate=yes` by default (required for ODBC Driver 18)
  - Added detailed logging for debugging
  - Proper handling of `security` field ("NONE"/"SSL")

### 2. Frontend Files Updated
- **`frontend/src/components/SourceConnection.jsx`**: Changed MSSQL security from text input to dropdown
- **`frontend/src/components/ComplexitySourceTest.jsx`**: Applied same security dropdown pattern

## 🚀 Deployment Steps

### Step 1: Restart Backend Server

The backend server needs to be restarted to load the updated code:

```bash
# Stop the current backend server (Ctrl+C if running in terminal)

# Navigate to backend directory
cd backend

# Activate virtual environment
source venv/bin/activate

# Start the server
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### Step 2: Rebuild Frontend (if needed)

If using a production build:

```bash
cd frontend
npm run build
```

If using development mode, the changes should hot-reload automatically.

### Step 3: Clear Browser Cache

Sometimes the browser caches old JavaScript. Clear cache or do a hard refresh:
- **Chrome/Edge**: Ctrl+Shift+R (Windows) or Cmd+Shift+R (Mac)
- **Firefox**: Ctrl+F5 (Windows) or Cmd+Shift+R (Mac)

## 🧪 Testing

### Test Credentials (Working)
```
Server: 9.30.108.130
Port: 1433
Database: master
User: sa
Password: Maximo@2026@dbconversion
Security: NONE
```

### Expected Behavior

1. **Frontend**: 
   - Security dropdown shows "NONE (No Encryption)" and "SSL (Encrypted)"
   - When "NONE" is selected, no certificate is required
   - When "SSL" is selected, certificate upload is required

2. **Backend**:
   - Accepts `security` field in request
   - Sets `TrustServerCertificate=yes` automatically
   - Returns success message with connection_id

3. **Response**:
   ```json
   {
     "status": "success",
     "message": "MSSQL connection successful and credentials saved",
     "connection_id": "mssql_9.30.108.130_sa"
   }
   ```

## 🔍 Troubleshooting

### If Connection Still Fails After Restart

1. **Check Backend Logs**:
   ```bash
   # Look for these log messages:
   🔍 Testing MSSQL connection to 9.30.108.130:1433/master
      Security: NONE
      Encrypt: no
      TrustServerCertificate: yes
      SSL Certificate: No
   🔌 Attempting to connect to MSSQL...
   ✅ Connection established successfully!
   ```

2. **Check Frontend Console**:
   - Open browser DevTools (F12)
   - Check Console tab for errors
   - Check Network tab to see the actual request/response

3. **Verify Environment Variables**:
   ```bash
   # Backend (.env)
   cat backend/.env | grep -E "COUCHDB|API_KEY"
   
   # Frontend (.env)
   cat frontend/.env | grep -E "BACKEND_URL|API_KEY"
   ```

4. **Test Backend Directly with curl**:
   ```bash
   curl -X POST http://localhost:8000/test-mssql \
     -H "Content-Type: application/json" \
     -H "X-API-Key: YOUR_API_KEY" \
     -d '{
       "server": "9.30.108.130",
       "database": "master",
       "user": "ENCRYPTED_USER",
       "password": "ENCRYPTED_PASSWORD",
       "port": 1433,
       "security": "NONE"
     }'
   ```

## 📊 Connection String Details

The backend builds this connection string for MSSQL:

```
DRIVER={ODBC Driver 18 for SQL Server};
SERVER=9.30.108.130,1433;
DATABASE=master;
UID=sa;
PWD=***;
APP=DB_Migration_Tool;
Encrypt=no;
TrustServerCertificate=yes
```

**Key Settings**:
- `Encrypt=no`: For non-SSL connections
- `TrustServerCertificate=yes`: Required for ODBC Driver 18 to work without certificate validation
- `APP=DB_Migration_Tool`: Identifies the application in SQL Server logs

## ✅ Verification Checklist

- [ ] Backend server restarted
- [ ] Frontend rebuilt (if production)
- [ ] Browser cache cleared
- [ ] Backend logs show connection attempt
- [ ] Frontend shows updated security dropdown
- [ ] Test connection succeeds
- [ ] Credentials saved to CouchDB
- [ ] Connection ID returned

## 📝 Next Steps

Once the connection works:

1. Test with SSL-enabled MSSQL server (if available)
2. Verify certificate upload works for SSL connections
3. Test the complete migration flow
4. Document any additional findings

---

**Status**: Backend code verified ✅ | Deployment pending 🔄
**Last Updated**: 2026-01-20