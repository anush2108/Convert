# Copilot Instructions for Conversion-App 16

## Project Overview
- **Frontend**: React app in `A-frontend/` (bootstrapped with Create React App)
- **Backend**: Python FastAPI app in `backend/` (see `main.py`)
- **Purpose**: Data migration and conversion between databases (DB2, Oracle, SQL Server, CouchDB, etc.), with AI-driven complexity analysis and migration assistance.

## Key Architectural Patterns
- **Backend**
  - Organized by domain: `connections/`, `routes/`, `services/`, `utils/`
  - Each DB type (db2, oracle, mssql, couchdb) has its own subfolder in `routes/` and `services/`
  - AI/ML model for complexity analysis: see `watsonx_complexity_model.pkl` and `final_ai_complexity_router.py`
  - Configurations in `config/` (YAML and Python)
  - Credentials and state in `saved_credentials.json`
- **Frontend**
  - Components in `src/components/`, pages in `src/pages/`
  - Styles in `src/styles/`, assets in `src/assets/`
  - Main entry: `src/App.js`

## Developer Workflows
- **Frontend**
  - Start: `cd A-frontend && npm start`
  - Test: `npm test`
  - Build: `npm run build`
- **Backend**
  - Install deps: `pip install -r requirements.txt`
  - Run: `uvicorn main:app --reload` (from `backend/`)
  - Test: (no standard test runner found; add tests in `backend/` as needed)

## Integration Points
- **Frontend <-> Backend**: Communicate via REST API endpoints defined in `backend/routes/`
- **Database Connections**: Managed in `backend/connections/`
- **AI/ML**: Complexity analysis via endpoints in `final_ai_complexity_router.py`

## Project-Specific Conventions
- New database types: add connection logic in `connections/`, routes in `routes/`, and services in `services/`
- Use `config/` for all environment/configuration changes
- Store credentials in `saved_credentials.json` (never commit real secrets)
- Place static assets in `A-frontend/public/` or `src/assets/`

## Examples
- To add a new migration type, create a new subfolder in `routes/` and `services/`, and register the router in `main.py`
- To update AI logic, retrain and replace `watsonx_complexity_model.pkl` and update `final_ai_complexity_router.py`

## References
- See `A-frontend/README.md` for React scripts
- See `backend/requirements.txt` for backend dependencies
- Main backend entry: `backend/main.py`

---
For questions or unclear patterns, ask for clarification or check the relevant domain folder for examples.
