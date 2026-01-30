
#services/stored_procedures_services/sql_stored_procedures.py
import os
import logging
from fastapi import HTTPException
from dotenv import load_dotenv
import re

from connections.sql_connection import get_mssql_connection
from utils.credentials_store import get_validated_source_credentials
from ibm_watsonx_ai.foundation_models import ModelInference
from ibm_watsonx_ai import Credentials

load_dotenv()

IBM_URL = os.getenv("WATSONX_URL")
IBM_API_KEY = os.getenv("WATSONX_API_KEY")
IBM_PROJECT_ID = os.getenv("WATSONX_PROJECT_ID")

logger = logging.getLogger(__name__)

class MSSQLComplexityError(Exception):
    """Custom exception for MSSQL complexity analysis errors"""
    pass

def validate_schema_name(schema: str) -> str:
    schema = schema.strip()
    if not schema:
        raise HTTPException(status_code=400, detail="Schema name is required")
    if not all(c.isalnum() or c in ['_', '$'] for c in schema):
        raise HTTPException(status_code=400, detail="Invalid schema name format")
    if len(schema) > 128:
        raise HTTPException(status_code=400, detail="Schema name too long")
    return schema

def fetch_maximo_mssql_procedures(schema: str):
    creds = get_validated_source_credentials("mssql")
    database = creds.get("database")
    with get_mssql_connection() as conn:
        with conn.cursor() as cursor:
            query = f"""
            SELECT p.name AS procedure_name, m.definition AS procedure_code 
            FROM [{database}].sys.procedures p 
            JOIN [{database}].sys.sql_modules m 
            ON p.object_id = m.object_id 
            WHERE p.schema_id = SCHEMA_ID('{schema}') 
            ORDER BY p.name
            """
            cursor.execute(query)
            procedures = cursor.fetchall()
            return [{"name": row[0], "code": row[1]} for row in procedures]

def create_mssql_db2_prompt(chunk, chunk_num, total_chunks, source="mssql"):

    # ===============================================================
    # 1️⃣ MSSQL → DB2 MAPPINGS (NO EXAMPLES)
    # ===============================================================
    mappings = """
===========================
MSSQL → DB2 MAPPINGS ONLY
===========================

DATA TYPE MAPPINGS
------------------
INT                      → INTEGER
BIGINT                   → BIGINT
SMALLINT                 → SMALLINT
TINYINT                  → SMALLINT
BIT                      → SMALLINT
DECIMAL(p,s)             → DECIMAL(p,s)
NUMERIC(p,s)             → DECIMAL(p,s)
FLOAT                    → DOUBLE
REAL                     → REAL
DATE                     → DATE
DATETIME                 → TIMESTAMP(0)
DATETIME2                → TIMESTAMP
SMALLDATETIME            → TIMESTAMP(0)
TIME                     → TIME
CHAR(n)                  → CHAR(n)
VARCHAR(n)               → VARCHAR(n)
NVARCHAR(n)              → VARCHAR(n)
NCHAR(n)                 → CHAR(n)
TEXT                     → CLOB
NTEXT                    → CLOB
IMAGE                    → BLOB
VARBINARY(n)             → VARCHAR(n) FOR BIT DATA
UNIQUEIDENTIFIER         → CHAR(36)

FUNCTION MAPPINGS
------------------
GETDATE()                → CURRENT TIMESTAMP
SYSDATETIME()            → CURRENT TIMESTAMP
DATEDIFF(unit, s, e)     → TIMESTAMPDIFF(unit, s, e)
DATEADD(unit, n, d)      → d + n <unit>
CONVERT(VARCHAR, date)   → VARCHAR_FORMAT(date, 'YYYY-MM-DD')
LEN(str)                 → LENGTH(str)
SUBSTRING(str, pos, len) → SUBSTR(str, pos, len)
LEFT(str, n)             → SUBSTR(str, 1, n)
RIGHT(str, n)            → SUBSTR(str, LENGTH(str)-n+1)
ISNULL(a,b)              → COALESCE(a,b)
IIF(cond, t, f)          → CASE WHEN cond THEN t ELSE f END
CHARINDEX(x,y)           → LOCATE(x,y)
CAST(expr AS type)       → CAST(expr AS type)
CONVERT(type, expr)      → CAST(expr AS type)

CONTROL STRUCTURES
-------------------
IF ...                   → IF ...
ELSE                     → ELSE
ELSE IF                  → ELSEIF
WHILE loop               → WHILE condition DO ... END WHILE;
BEGIN TRY                → Use Db2 HANDLER
BEGIN CATCH              → DECLARE CONTINUE HANDLER FOR SQLEXCEPTION
THROW / RAISERROR        → SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'msg'

VARIABLE DECLARATION
---------------------
DECLARE @x INT           → DECLARE x INTEGER;
SET @x = value           → SET x = value;

CURSORS
--------
DECLARE c CURSOR FOR     → DECLARE c CURSOR FOR
OPEN c                   → OPEN c
FETCH NEXT FROM c INTO   → FETCH c INTO
CLOSE c                  → CLOSE c
DEALLOCATE c             → (not needed, optional in Db2)
"""

    # ===============================================================
    # 2️⃣ EXAMPLES ONLY (NO MAPPINGS)
    # ===============================================================
    examples = """
===========================
MSSQL → DB2 EXAMPLES ONLY
===========================

-- Example 1: Variable declarations
MSSQL:
    DECLARE @count INT;
    SET @count = 10;

Db2:
    DECLARE count INTEGER;
    SET count = 10;


-- Example 2: Basic function conversion
MSSQL:
    SELECT ISNULL(name,'Unknown'), LEN(name) FROM users;

Db2:
    SELECT COALESCE(name,'Unknown'), LENGTH(name) FROM users;


-- Example 3: Date functions
MSSQL:
    SELECT GETDATE(), DATEADD(DAY, 10, GETDATE());

Db2:
    SELECT CURRENT TIMESTAMP, CURRENT TIMESTAMP + 10 DAYS;


-- Example 4: IF / ELSE
MSSQL:
IF (@x > 100)
BEGIN
    SET @flag = 1;
END
ELSE
BEGIN
    SET @flag = 0;
END

Db2:
IF x > 100 THEN
    SET flag = 1;
ELSE
    SET flag = 0;
END IF;


-- Example 5: Try/Catch
MSSQL:
BEGIN TRY
    SET @y = 1/0;
END TRY
BEGIN CATCH
    THROW 50000, 'Error', 1;
END CATCH;

Db2:
BEGIN
    DECLARE CONTINUE HANDLER FOR SQLEXCEPTION
        SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Error';
    SET y = 1/0;
END;


-- Example 6: Cursor
MSSQL:
DECLARE c CURSOR FOR SELECT id FROM emp;
OPEN c;
FETCH NEXT FROM c INTO @id;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @total = @total + @id;
    FETCH NEXT FROM c INTO @id;
END
CLOSE c;

Db2:
DECLARE c CURSOR FOR SELECT id FROM emp;
OPEN c;
FETCH c INTO id;
WHILE (SQLCODE = 0) DO
    SET total = total + id;
    FETCH c INTO id;
END WHILE;
CLOSE c;


-- Example 7: Full stored procedure
MSSQL:
CREATE PROCEDURE demo AS
BEGIN
    SELECT GETDATE();
END

Db2:
CREATE OR REPLACE PROCEDURE demo
LANGUAGE SQL
BEGIN
    SELECT CURRENT TIMESTAMP;
END@
"""

    # ===============================================================
    # 3️⃣ INSTRUCTIONS + INPUT
    # ===============================================================
    instructions = f"""
===========================
CONVERSION INSTRUCTIONS
===========================

Task:
Convert the following T-SQL (Microsoft SQL Server) procedure chunk to IBM Db2 SQL PL.

RULES:
- Use EXACT mappings from the **Mappings** section.
- Follow structure patterns from the **Examples** section.
- Output MUST be wrapped in:

CREATE OR REPLACE PROCEDURE procedure_name
LANGUAGE SQL
BEGIN
    ...
END@

- Convert ALL:
  * Data types
  * Functions (GETDATE, ISNULL, etc.)
  * Variable declarations (@x → x)
  * TRY/CATCH → HANDLER
  * WHILE loops
  * Cursors
  * IF/ELSE
  * Function calls
  * Date functions

STRICT RULES:
- No comments.
- No explanations.
- No markdown.
- No CALL statements.
- Only Db2 SQL.

Section {chunk_num}/{total_chunks}

INPUT:
{chunk}

OUTPUT (Db2 SQL only):
"""

    return mappings + examples + instructions


def enforce_db2_wrapper(proc_name: str, db2_code: str) -> str:
    code = db2_code.strip().rstrip(";")
    if "CREATE" in code.upper() and "PROCEDURE" in code.upper():
        if "LANGUAGE SQL" not in code.upper():
            code = re.sub(r"(\)\s*BEGIN)", r")\nLANGUAGE SQL\nBEGIN", code, flags=re.IGNORECASE)
        return code + ";"
    if code.upper().startswith("CALL "):
        return f"""CREATE OR REPLACE PROCEDURE {proc_name}()
LANGUAGE SQL
BEGIN
    {code};
END;"""
    return f"""CREATE OR REPLACE PROCEDURE {proc_name}()
LANGUAGE SQL
BEGIN
    {code};
END;"""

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

def validate_db2_conversion(original, converted, source="mssql"):
    issues = []
    if len(converted.strip()) < 20:
        issues.append("Output too short – likely explanation text instead of code")
    if "LANGUAGE SQL" not in converted.upper():
        issues.append("Missing LANGUAGE SQL clause in Db2 procedure")
    return issues

def convert_mssql_procedure_to_db2(proc_name, proc_code, source="mssql"):
    creds = Credentials(url=IBM_URL, api_key=IBM_API_KEY)
    llm = ModelInference(
        model_id="meta-llama/llama-3-3-70b-instruct",
        credentials=creds,
        project_id=IBM_PROJECT_ID
    )
    prompt = create_mssql_db2_prompt(proc_code, 1, 1, source=source)
    response = llm.chat(messages=[{"role": "user", "content": prompt}], params={
        "temperature": 0.05,
        "max_tokens": max(len(proc_code.splitlines()) * 4, 2000),
        "top_p": 0.85,
        "frequency_penalty": 0.1,
    })
    db2_code = clean_ai_response(response['choices'][0]['message']['content'])
    db2_code_wrapped = enforce_db2_wrapper(proc_name, db2_code)
    issues = validate_db2_conversion(proc_code, db2_code_wrapped, source)
    return {"name": proc_name, "db2_code": db2_code_wrapped, "validation_issues": issues}