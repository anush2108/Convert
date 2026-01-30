#services/stored_procedures_services/sql_automation_stored_procedures.py

from fastapi import HTTPException
from dotenv import load_dotenv
from ibm_watsonx_ai.foundation_models import ModelInference
from ibm_watsonx_ai import Credentials
from connections.sql_connection import get_mssql_connection
from utils.credentials_store import get_validated_source_credentials
import os
import re

load_dotenv()

IBM_URL = os.getenv("WATSONX_URL")
IBM_API_KEY = os.getenv("WATSONX_API_KEY")
IBM_PROJECT_ID = os.getenv("WATSONX_PROJECT_ID")


def get_mssqldb_connection():
    """
    Get MSSQL DB connection using centrally validated credentials.
    Returns a connection object.
    """
    creds = get_validated_source_credentials("mssql")
    # It's assumed get_mssql_connection reads the creds from config or context,
    # but if you want to pass them, update get_mssql_connection to accept params.
    return get_mssql_connection()


def fetch_maximo_procedures_automation_mssql(schema: str):
    """Fetch all MSSQL stored procedures for a given schema."""
    with get_mssqldb_connection() as conn:
        with conn.cursor() as cursor:
            query = """
            SELECT p.name, sm.definition
            FROM sys.procedures p
            INNER JOIN sys.sql_modules sm ON p.object_id = sm.object_id
            WHERE SCHEMA_NAME(p.schema_id) = ?
            ORDER BY p.name
            """
            cursor.execute(query, (schema,))
            procedures = cursor.fetchall()
            return [{"name": row[0], "code": row[1]} for row in procedures]


def create_mssql_db2_script_prompt(chunk, chunk_num, total_chunks, source="mssql"):
    instructions = f"""
You are an AI code converter. 
Your ONLY task is to transform MSSQL stored procedures into Maximo Automation Scripts in Jython. 
Do not explain, comment, or add extra text — output runnable Jython code only.

Conversion Rules:
- Replace MSSQL-specific constructs (TRY...CATCH, RAISERROR, OUTPUT params, temp tables, @@ERROR, etc.) 
  with equivalent JDBC, MBO, or Python constructs.
- Use Maximo MXServer APIs (MXServer.getMXServer(), getJDBCConnection, getSQLRunner, etc.) for database interactions.
- Treat procedure parameters as input variables from the Automation Script launch point.
- Always close JDBC resources properly (ResultSet, Statement, Connection).
- Handle exceptions with try/except blocks in Jython and log errors using Maximo logging.
- When using scheduling logic, translate into Maximo Cron Task or repeat interval: FREQ=MINUTELY;INTERVAL=5
- Output MUST be pure runnable Jython code, no explanations or comments.

Section {chunk_num}/{total_chunks}

INPUT (MSSQL Stored Procedure):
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


def convert_procedure_to_db2_script_mssql(proc_name, proc_code, source="mssql"):
    creds = Credentials(url=IBM_URL, api_key=IBM_API_KEY)
    llm = ModelInference(
        model_id="meta-llama/llama-3-3-70b-instruct",
        credentials=creds,
        project_id=IBM_PROJECT_ID
    )
    prompt = create_mssql_db2_script_prompt(proc_code, 1, 1, source=source)
    response = llm.chat(messages=[{"role": "user", "content": prompt}], params={
        "temperature": 0.05,
        "max_tokens": max(len(proc_code.splitlines()) * 4, 2000),
        "top_p": 0.85,
        "frequency_penalty": 0.1,
    })
    db2_code = clean_ai_response(response['choices'][0]['message']['content'])
    return {"name": proc_name, "db2_code": db2_code}
