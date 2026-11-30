"""Batch import, case listing, OCR processing, and export delivery."""

import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse

from .. import state, validation
from ..repository import ExportConflict
from ..services.exports import build_export_csv
from ..services.onboarding import OnboardingFailure

router = APIRouter(prefix="/api")


@router.post("/batches", status_code=201)
async def create_batch(
    request: Request,
    file: UploadFile = File(..., description="Batch CSV of account applications"),
):
    """Import an uploaded CSV and create a batch.

    Multipart upload is used instead of a server-side file path so the same
    endpoint works for local runs and behind nginx without sharing a filesystem.
    """
    settings = request.app.state.settings
    repository = request.app.state.repository

    data = await file.read()
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"file exceeds the {settings.max_upload_bytes}-byte upload limit",
        )
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="file must be UTF-8 encoded CSV")

    try:
        accepted, rejected = validation.parse_csv(text)
    except validation.CsvStructureError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    batch_id = uuid.uuid4().hex
    repository.insert_batch(batch_id, file.filename, accepted, rejected)
    return {
        "batch_id": batch_id,
        "source_name": file.filename,
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
        "rejected_rows": [
            {
                "row_number": row.row_number,
                "case_ref": row.case_ref,
                "reason": row.reason,
            }
            for row in rejected
        ],
    }


@router.get("/batches/{batch_id}")
def get_batch(request: Request, batch_id: str):
    batch = request.app.state.repository.get_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="batch not found")
    return batch


@router.get("/batches/{batch_id}/cases")
def list_cases(
    request: Request,
    batch_id: str,
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    repository = request.app.state.repository
    if repository.get_batch(batch_id) is None:
        raise HTTPException(status_code=404, detail="batch not found")
    if status is not None and status not in state.ALL_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="unknown status; expected one of: "
            + ", ".join(sorted(state.ALL_STATUSES)),
        )
    return repository.list_cases(batch_id, status, page, page_size)


@router.post("/batches/{batch_id}/process", status_code=202)
async def process_batch(request: Request, batch_id: str):
    """Queue every pending case for OCR and return without waiting for them."""
    repository = request.app.state.repository
    if repository.get_batch(batch_id) is None:
        raise HTTPException(status_code=404, detail="batch not found")

    queued = len(repository.pending_cases(batch_id))
    already_running = False
    if queued:
        already_running = not request.app.state.ocr_processor.start(batch_id)
    return {
        "batch_id": batch_id,
        "status": "processing" if queued else "processed",
        "queued": queued,
        "already_running": already_running,
    }


async def _deliver_export(request: Request, export: dict, content: bytes) -> dict | JSONResponse:
    """Send an export file to the account-opening service and record the receipt.

    All attempts — including a redelivery after a failure — reuse the export's
    stored idempotency key, so the mock ingests the file at most once.
    """
    repository = request.app.state.repository
    try:
        receipt = await request.app.state.onboarding_client.deliver(
            export["filename"], export["idempotency_key"], content
        )
    except OnboardingFailure as exc:
        repository.record_delivery(export["id"], "delivery_failed", error=str(exc))
        return JSONResponse(
            status_code=502,
            content={
                "detail": f"export {export['id']} was created but delivery failed: {exc}",
                "export_id": export["id"],
                "status": "delivery_failed",
            },
        )
    repository.record_delivery(export["id"], "delivered", receipt=receipt)
    return {
        "export_id": export["id"],
        "batch_id": export["batch_id"],
        "filename": export["filename"],
        "idempotency_key": export["idempotency_key"],
        "case_count": export["case_count"],
        "status": "delivered",
        "receipt": receipt,
    }


@router.post("/batches/{batch_id}/export")
async def export_batch(request: Request, batch_id: str):
    """Export exactly the stage2-approved cases and deliver the file.

    The idempotency key is the export filename. The filename is derived from
    the batch id and the export sequence number, so it is stable across every
    retry of this export and different for every other export.
    """
    settings = request.app.state.settings
    repository = request.app.state.repository
    if repository.get_batch(batch_id) is None:
        raise HTTPException(status_code=404, detail="batch not found")

    cases = repository.stage2_approved_cases(batch_id)
    if not cases:
        raise HTTPException(
            status_code=409,
            detail="no stage2_approved cases to export",
        )

    export_id = uuid.uuid4().hex
    sequence = repository.count_exports(batch_id) + 1
    filename = f"EXPORT-{batch_id[:8]}-{sequence:03d}.csv"
    idempotency_key = filename  # stable per export, unique across exports

    export_dir = Path(settings.export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    path = export_dir / filename
    content = build_export_csv(cases)
    path.write_bytes(content)

    try:
        repository.create_export(
            export_id,
            batch_id,
            filename,
            str(path),
            idempotency_key,
            [case["id"] for case in cases],
        )
    except ExportConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    export = repository.get_export(export_id)
    return await _deliver_export(request, export, content)


@router.post("/exports/{export_id}/deliver")
async def redeliver_export(request: Request, export_id: str):
    """Retry delivery of an existing export with its original idempotency key."""
    repository = request.app.state.repository
    export = repository.get_export(export_id)
    if export is None:
        raise HTTPException(status_code=404, detail="export not found")

    if export["status"] == "delivered":
        return {
            "export_id": export_id,
            "batch_id": export["batch_id"],
            "filename": export["filename"],
            "idempotency_key": export["idempotency_key"],
            "case_count": export["case_count"],
            "status": "delivered",
            "receipt": export["receipt"],
        }

    path = Path(export["path"])
    if not path.exists():
        raise HTTPException(
            status_code=410,
            detail="export file is missing; create a new export",
        )
    return await _deliver_export(request, export, path.read_bytes())
