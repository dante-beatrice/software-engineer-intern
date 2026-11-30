"""In-process background OCR processing.

No "processing" status is ever written. A case stays `pending` until its OCR
outcome is known, and `Repository.set_ocr_result` only updates rows that are
still pending. Consequences:

* a crashed worker leaves the case `pending`, so running the batch again
  picks it up;
* two workers racing on the same case cannot overwrite each other's result;
* the batch view never shows a case stuck in an intermediate state.
"""
import asyncio

from .. import state
from ..config import Settings
from ..repository import Repository
from .ocr import OcrClient, OcrFailure, OcrUnreadable


class BatchOcrProcessor:
    def __init__(self, repository: Repository, ocr_client: OcrClient, settings: Settings):
        self._repo = repository
        self._ocr = ocr_client
        self._settings = settings
        self._tasks: dict[str, asyncio.Task] = {}
        self._semaphore: asyncio.Semaphore | None = None

    def _sem(self) -> asyncio.Semaphore:
        # Created lazily so the processor can be constructed before the loop runs.
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self._settings.ocr_concurrency)
        return self._semaphore

    def start(self, batch_id: str) -> bool:
        """Schedule the batch; False when a run for this batch is already live."""
        if batch_id in self._tasks:
            return False
        task = asyncio.create_task(self.run_batch(batch_id))
        self._tasks[batch_id] = task
        task.add_done_callback(lambda done: self._forget(batch_id, done))
        return True

    def _forget(self, batch_id: str, done: asyncio.Task) -> None:
        if self._tasks.get(batch_id) is done:
            self._tasks.pop(batch_id, None)

    async def wait(self, batch_id: str) -> None:
        """Wait for a scheduled run; used by tests and the smoke flow."""
        task = self._tasks.get(batch_id)
        if task is not None:
            await task

    async def run_batch(self, batch_id: str) -> None:
        self._repo.mark_process_started(batch_id)
        cases = self._repo.pending_cases(batch_id)
        await asyncio.gather(
            *(
                self._process(case["id"], case["case_ref"], case["image_ref"])
                for case in cases
            )
        )

    async def process_case(self, case_id: str) -> dict | None:
        """Process one case inline (used by the staff reprocess action)."""
        case = self._repo.get_case(case_id)
        if case is None or case["status"] != state.PENDING:
            return case
        await self._process(case["id"], case["case_ref"], case["image_ref"])
        return self._repo.get_case(case_id)

    async def _process(self, case_id: str, case_ref: str, image_ref: str) -> None:
        async with self._sem():
            try:
                fields = await self._ocr.parse(case_ref, image_ref)
            except OcrUnreadable as exc:
                self._repo.set_ocr_result(
                    case_id, state.OCR_FAILED, reason=f"unreadable scan: {exc}"
                )
            except OcrFailure as exc:
                self._repo.set_ocr_result(case_id, state.OCR_FAILED, reason=str(exc))
            except Exception as exc:  # noqa: BLE001 - a bug must not strand the case
                self._repo.set_ocr_result(
                    case_id,
                    state.OCR_FAILED,
                    reason=f"internal error: {exc.__class__.__name__}: {exc}",
                )
            else:
                self._repo.set_ocr_result(case_id, state.OCR_DONE, fields=fields)
