"""Per-case review and OCR reprocessing."""

from fastapi import APIRouter, HTTPException, Request

from ..models import ReviewRequest

router = APIRouter(prefix="/api")


@router.post("/cases/{case_id}/review")
def review_case(request: Request, case_id: str, body: ReviewRequest):
    repository = request.app.state.repository
    status, error = repository.apply_review(case_id, body.stage, body.decision)
    if status is None:
        raise HTTPException(status_code=404, detail="case not found")
    if error is not None:
        raise HTTPException(status_code=409, detail=error)
    return {"case_id": case_id, "status": status}


@router.post("/cases/{case_id}/reprocess")
async def reprocess_case(request: Request, case_id: str):
    """Staff recovery action for cases whose OCR retries were exhausted.

    Unreadable scans are rejected here: the image itself has to be replaced,
    so repeating the same parse cannot succeed.
    """
    repository = request.app.state.repository
    status, error = repository.reset_case_for_reprocess(case_id)
    if status is None:
        raise HTTPException(status_code=404, detail="case not found")
    if error is not None:
        raise HTTPException(status_code=409, detail=error)

    case = await request.app.state.ocr_processor.process_case(case_id)
    return {
        "case_id": case_id,
        "status": case["status"],
        "ocr_reason": case["ocr_reason"],
    }
