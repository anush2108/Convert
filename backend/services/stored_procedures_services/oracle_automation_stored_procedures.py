#services/stored_procedures_services/oracle_automation_stored_procedures.py
from fastapi import HTTPException
from utils.credentials_store import get_validated_source_credentials
from dotenv import load_dotenv
import os
import oracledb
import logging
from typing import Dict, Any
from contextlib import contextmanager
from ibm_watsonx_ai.foundation_models import ModelInference
from ibm_watsonx_ai import Credentials
import re
from connections.oracle_connection import get_oracle_connection

load_dotenv()

IBM_URL = os.getenv("WATSONX_URL")
IBM_API_KEY = os.getenv("WATSONX_API_KEY")
IBM_PROJECT_ID = os.getenv("WATSONX_PROJECT_ID")

logger = logging.getLogger(__name__)

class OracleComplexityError(Exception):
    """Custom exception for Oracle complexity analysis errors"""
    pass

def validate_schema_name(schema: str) -> str:
    schema = schema.strip().upper()
    if not schema:
        raise HTTPException(status_code=400, detail="Schema name is required")
    if not all(c.isalnum() or c in ['_', '$'] for c in schema):
        raise HTTPException(status_code=400, detail="Invalid schema name format")
    if len(schema) > 128:
        raise HTTPException(status_code=400, detail="Schema name too long")
    return schema

def fetch_maximo_procedures_automation(schema: str):
    """Fetch all Oracle stored procedures for a given schema."""
    with get_oracle_connection() as conn:
        cursor = conn.cursor()
        query = """
            SELECT name, LISTAGG(text, '') WITHIN GROUP (ORDER BY line) AS procedure_code
            FROM all_source
            WHERE type = 'PROCEDURE'
              AND owner = :schema
            GROUP BY name
            ORDER BY name
        """
        cursor.execute(query, {"schema": schema.upper()})
        procedures = cursor.fetchall()
        result = [{"name": row[0], "code": row[1]} for row in procedures]
    return result

def create_oracle_db2_script_prompt(chunk, chunk_num, total_chunks, source="oracle"):
    instructions = f"""
You are an AI code converter.
Your ONLY task is to transform Oracle stored procedures into Maximo Automation Scripts in Jython.
Do not explain, comment, or add extra text — output runnable Jython code only.

Conversion Rules:
- Replace Oracle built-ins (DBMS_STATS, SELECT INTO, EXCEPTIONS, etc.) with equivalent JDBC, MBO, or Python constructs.
- Use Maximo MXServer APIs (MXServer.getMXServer(), getJDBCConnection, getSQLRunner, etc.) for database interactions.
- Treat procedure parameters (like ownerin, tablein) as input variables from the Automation Script launch point.
- Always close JDBC resources properly (ResultSet, Statement, Connection).
- Handle Oracle exceptions with try/except blocks in Jython and log errors using Maximo logging.
- For DBMS_SCHEDULER repeat intervals, use: FREQ=MINUTELY;INTERVAL=5
- When checking job existence, query ALL_SCHEDULER_JOBS (not SYS.JOB$).
- Output MUST be pure runnable Jython code, no explanations or comments.

Section {chunk_num}/{total_chunks}

INPUT (Oracle Stored Procedure):
{chunk}

OUTPUT (Jython Automation Script only):
"""
    return instructions

def clean_ai_response(response: str) -> str:
    response = re.sub(r"``````", "", response)
    explanation_patterns = [
        r'(?i)here\'s.*?:',
        r'(?i)to correct.*?:',
        r'(?i)explanation.*?:',
        r'(?i)step \d+:.*',
    ]
    for pat in explanation_patterns:
        response = re.sub(pat, "", response)
    return response.strip()

def convert_procedure_to_db2_script(proc_name, proc_code, source="oracle"):
    creds = Credentials(
        url=IBM_URL,
        api_key=IBM_API_KEY
    )
    llm = ModelInference(
        model_id="meta-llama/llama-3-3-70b-instruct",
        credentials=creds,
        project_id=IBM_PROJECT_ID
    )
    prompt = create_oracle_db2_script_prompt(proc_code, 1, 1, source=source)
    response = llm.chat(messages=[{"role": "user", "content": prompt}], params={
        "temperature": 0.05,
        "max_tokens": max(len(proc_code.splitlines()) * 4, 2000),
        "top_p": 0.85,
        "frequency_penalty": 0.1,
    })
    db2_code = clean_ai_response(response['choices'][0]['message']['content'])
    return {"name": proc_name, "db2_code": db2_code}
