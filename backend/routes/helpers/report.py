# routes/helpers/report.py

import io
import logging
from typing import Any, Dict

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field

from services.audit_services import report_service

log = logging.getLogger(__name__)

router = APIRouter(prefix="/helpers/report", tags=["migration-report"])


class MigrationReportRequest(BaseModel):
    """
    Migration comparison report request.
    """
    source_type: str = Field(..., description="Source DB type: 'mssql' or 'oracle'")
    source_schema: str = Field(..., description="Source schema name")
    target_schema: str = Field(..., description="Target DB2 schema name")
    options: Dict[str, Any] = Field(default_factory=dict, description="Reserved for future flags")


@router.post("/json", summary="Generate migration comparison report (JSON)")
async def generate_report_json(req: MigrationReportRequest):
    try:
        log.info(
            "JSON report requested | source_type=%s source_schema=%s target_schema=%s",
            req.source_type,
            req.source_schema,
            req.target_schema,
        )
        report = await report_service.generate_detailed_report(
            source_type=req.source_type.lower(),
            source_schema=req.source_schema,
            target_schema=req.target_schema,
            options=req.options or {},
        )
        return JSONResponse(report)
    except Exception as e:
        log.exception("Failed to generate JSON migration report")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/excel", summary="Generate migration comparison report (XLSX)")
async def generate_report_excel(req: MigrationReportRequest):
    try:
        log.info(
            "Excel report requested | source_type=%s source_schema=%s target_schema=%s",
            req.source_type,
            req.source_schema,
            req.target_schema,
        )
        xlsx_bytes, filename = await report_service.generate_excel_report(
            source_type=req.source_type.lower(),
            source_schema=req.source_schema,
            target_schema=req.target_schema,
            options=req.options or {},
        )
        buf = io.BytesIO(xlsx_bytes)
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=headers,
        )
    except Exception as e:
        log.exception("Failed to generate XLSX migration report")
        raise HTTPException(status_code=500, detail=str(e))
