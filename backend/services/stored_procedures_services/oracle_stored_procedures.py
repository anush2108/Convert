#services/stored_procedures_services/oracle_stored_procedures.py
from fastapi import HTTPException
from dotenv import load_dotenv
import os
import logging
from typing import Dict, Any
from contextlib import contextmanager
import oracledb
from utils.credentials_store import get_validated_source_credentials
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

def fetch_maximo_oracle_procedures(schema: str):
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
        return [{"name": row[0], "code": row[1]} for row in procedures]



def create_oracle_db2_prompt(chunk, chunk_num, total_chunks, source="oracle"):

    # ===============================================================
    # 1️⃣ ORACLE → DB2 MAPPINGS (NO EXAMPLES)
    # ===============================================================
    mappings = """
===========================
ORACLE → DB2 MAPPINGS ONLY
===========================

DATA TYPE MAPPINGS
------------------
VARCHAR2(n)               → VARCHAR(n)
NVARCHAR2(n)              → VARGRAPHIC(n)
CHAR(n)                   → CHAR(n)
NCHAR(n)                  → GRAPHIC(n)
NUMBER                    → DECIMAL(p,s)
NUMBER(p,s)               → DECIMAL(p,s)
NUMBER(p)                 → DECIMAL(p,0) / INTEGER / BIGINT
NUMBER(*,0)               → INTEGER
NUMBER(>10)               → BIGINT
FLOAT                     → REAL or DOUBLE
BINARY_FLOAT              → REAL
BINARY_DOUBLE             → DOUBLE
DATE                      → TIMESTAMP(0)
TIMESTAMP                 → TIMESTAMP
TIMESTAMP WITH TIME ZONE  → TIMESTAMP WITH TIME ZONE
CLOB                      → CLOB
NCLOB                     → DBCLOB
BLOB                      → BLOB
RAW(n)                    → VARCHAR(n) FOR BIT DATA
LONG RAW                  → BLOB
LONG                      → CLOB
XMLTYPE                   → XML


FUNCTION MAPPINGS
------------------
NVL(a,b)                          → COALESCE(a,b)
NVL2(a,b,c)                       → CASE WHEN a IS NOT NULL THEN b ELSE c END
DECODE(expr,search,result,def)    → CASE expr WHEN search THEN result ELSE def END
TO_CHAR(date)                     → VARCHAR_FORMAT(date)
TO_CHAR(number)                   → CHAR(number)
TO_DATE(str,fmt)                  → TIMESTAMP_FORMAT(str,fmt)
TO_NUMBER(str)                    → DECIMAL(str)
SYSDATE                           → CURRENT TIMESTAMP
ADD_MONTHS(date,n)                → date + n MONTHS
LAST_DAY(date)                    → LAST_DAY(date)
MONTHS_BETWEEN(d1,d2)             → MONTHS_BETWEEN(d1,d2)
TRUNC(date,'fmt')                 → TRUNC_TIMESTAMP(fmt,date)
ROUND(date,'fmt')                 → ROUND_TIMESTAMP(fmt,date)
SUBSTR(str,pos,len)               → SUBSTR(str,pos,len)
INSTR(str,substr)                 → LOCATE(substr,str)
LENGTH(str)                       → LENGTH(str)
LPAD(str,len,pad)                 → LPAD(str,len,pad)
RPAD(str,len,pad)                 → RPAD(str,len,pad)
REPLACE(str,search,repl)          → REPLACE(str,search,repl)
TRIM(...)                         → TRIM(...)
GREATEST(expr1,...)               → MAX(expr1,...) (in SELECT)
LEAST(expr1,...)                  → MIN(expr1,...) (in SELECT)
CEIL(n)                           → CEILING(n)
FLOOR(n)                          → FLOOR(n)
ROUND(n,dec)                      → ROUND(n,dec)
TRUNC(n,dec)                      → TRUNC(n,dec)
POWER(a,b)                        → POWER(a,b)
LN(n)                             → LN(n)
LOG(base,num)                     → LN(num)/LN(base)
MOD(a,b)                          → MOD(a,b)
REGEXP_LIKE(src,pat)              → REGEXP_LIKE(src,pat)
REGEXP_SUBSTR(src,pat)            → REGEXP_SUBSTR(src,pat)
USER                              → CURRENT USER
ROWID                             → RID()


CONTROL STRUCTURES
-------------------
IF / ELSIF / ELSE                 → IF / ELSEIF / ELSE
CASE                              → CASE ... END CASE
LOOP EXIT WHEN                    → LOOP ... IF condition THEN LEAVE; END IF; END LOOP;
FOR cursor loop                   → FOR rec AS cursor CURSOR FOR SELECT ... DO ... END FOR;
WHILE                             → WHILE condition DO ... END WHILE;
EXCEPTION WHEN OTHERS             → DECLARE CONTINUE HANDLER FOR SQLEXCEPTION
RAISE                             → SIGNAL SQLSTATE 'xxxxx'
RAISE_APPLICATION_ERROR           → SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'msg'


VARIABLE DECLARATION
---------------------
v NUMBER(10,2)                    → DECLARE v DECIMAL(10,2);
v := value                        → SET v = value;


CURSORS
--------
CURSOR c IS SELECT ...            → DECLARE c CURSOR FOR SELECT ...;
OPEN cursor                       → OPEN cursor;
FETCH cursor INTO var             → FETCH cursor INTO var;
CLOSE cursor                      → CLOSE cursor;
"""

    # ===============================================================
    # 2️⃣ EXAMPLES ONLY (NO MAPPINGS)
    # ===============================================================
    examples = """
===========================
ORACLE → DB2 EXAMPLES ONLY
===========================

-- Example 1: Data types
Oracle:
    v_amount NUMBER(10,2);
    v_name VARCHAR2(50);

Db2:
    DECLARE v_amount DECIMAL(10,2);
    DECLARE v_name VARCHAR(50);


-- Example 2: Functions
Oracle:
    x := NVL(total,0);
    pos := INSTR(name,'A');

Db2:
    SET x = COALESCE(total,0);
    SET pos = LOCATE('A',name);


-- Example 3: IF / ELSE
Oracle:
    IF sal > 10000 THEN
        bonus := 500;
    ELSE
        bonus := 100;
    END IF;

Db2:
    IF sal > 10000 THEN
        SET bonus = 500;
    ELSE
        SET bonus = 100;
    END IF;


-- Example 4: Cursor loop
Oracle:
    FOR rec IN (SELECT id FROM emp) LOOP
        total := total + rec.id;
    END LOOP;

Db2:
    FOR rec AS c1 CURSOR FOR SELECT id FROM emp DO
        SET total = total + rec.id;
    END FOR;


-- Example 5: Exception handling
Oracle:
BEGIN
    x := 1/0;
EXCEPTION
    WHEN OTHERS THEN
        RAISE_APPLICATION_ERROR(-20001,'Error');
END;

Db2:
BEGIN
    DECLARE CONTINUE HANDLER FOR SQLEXCEPTION
        SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Error';
    SET x = 1/0;
END;


-- Example 6: Full procedure
Oracle:
CREATE OR REPLACE PROCEDURE test IS
BEGIN
    v_today := SYSDATE;
END;

Db2:
CREATE OR REPLACE PROCEDURE test
LANGUAGE SQL
BEGIN
    DECLARE v_today TIMESTAMP(0);
    SET v_today = CURRENT TIMESTAMP;
END@
"""

    # ===============================================================
    # 3️⃣ FINAL INSTRUCTIONS + INPUT
    # ===============================================================
    instructions = f"""
===========================
CONVERSION INSTRUCTIONS
===========================

Task:
Convert the following Oracle PL/SQL chunk to IBM Db2 SQL PL.

Use ALL rules from the **Mappings** section ONLY.
Use patterns and structure from the **Examples** section ONLY.

REQUIREMENTS:
- Output ONLY valid Db2 SQL.
- MUST wrap the result in:

CREATE OR REPLACE PROCEDURE procedure_name
LANGUAGE SQL
BEGIN
    ...
END@

- Convert:
  * Data types
  * Functions
  * Loops
  * Exception blocks
  * Variable declarations
  * := → SET
  * SYSDATE → CURRENT TIMESTAMP
  * CURSORS
  * CASE/IF structures

- No comments, no explanation, no markdown, no CALL.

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

def validate_db2_conversion(original, converted, source="oracle"):
    issues = []
    if len(converted.strip()) < 20:
        issues.append("Output too short – likely explanation text instead of code")
    if "LANGUAGE SQL" not in converted.upper():
        issues.append("Missing LANGUAGE SQL clause in Db2 procedure")
    return issues

def convert_procedure_to_db2(proc_name, proc_code, source="oracle"):
    creds = Credentials(
        url=IBM_URL,
        api_key=IBM_API_KEY
    )
    llm = ModelInference(
        model_id="meta-llama/llama-3-3-70b-instruct",
        credentials=creds,
        project_id=IBM_PROJECT_ID
    )
    prompt = create_oracle_db2_prompt(proc_code, 1, 1, source=source)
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