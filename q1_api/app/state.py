"""The review state machine.

Every status change outside OCR processing goes through `next_status`, so the
allowed transitions live in exactly one table. Routers translate a `None`
answer into HTTP 409 using `transition_error`.
"""

PENDING = "pending"
OCR_DONE = "ocr_done"
OCR_FAILED = "ocr_failed"
STAGE1_APPROVED = "stage1_approved"
STAGE1_REJECTED = "stage1_rejected"
STAGE2_APPROVED = "stage2_approved"
STAGE2_REJECTED = "stage2_rejected"
EXPORTED = "exported"

ALL_STATUSES = frozenset(
    {
        PENDING,
        OCR_DONE,
        OCR_FAILED,
        STAGE1_APPROVED,
        STAGE1_REJECTED,
        STAGE2_APPROVED,
        STAGE2_REJECTED,
        EXPORTED,
    }
)

# (current status, review stage, decision) -> next status
_TRANSITIONS = {
    (OCR_DONE, 1, "approve"): STAGE1_APPROVED,
    (OCR_DONE, 1, "reject"): STAGE1_REJECTED,
    (STAGE1_APPROVED, 2, "approve"): STAGE2_APPROVED,
    (STAGE1_APPROVED, 2, "reject"): STAGE2_REJECTED,
}


def next_status(current: str, stage: int, decision: str) -> str | None:
    """Return the status after a valid review, or None if the transition is invalid."""
    return _TRANSITIONS.get((current, stage, decision))


def transition_error(current: str, stage: int, decision: str) -> str:
    """Explain why the transition was rejected; the reason is shown to staff."""
    if current == OCR_FAILED:
        return "case failed OCR and cannot be reviewed; reprocess it first"
    if current == PENDING:
        return "case has not completed OCR (status: pending)"
    if current == OCR_DONE and stage == 2:
        return "stage 2 requires stage 1 approval (status: ocr_done)"
    if current == STAGE1_APPROVED and stage == 1:
        return "stage 1 is already approved (status: stage1_approved)"
    if current == STAGE1_REJECTED:
        return "case was rejected at stage 1 and the decision is terminal"
    if current in (STAGE2_APPROVED, STAGE2_REJECTED):
        return f"stage 2 is already decided (status: {current}) and terminal"
    if current == EXPORTED:
        return "case has already been exported"
    return f"cannot {decision} at stage {stage} from status {current}"
