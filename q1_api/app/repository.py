"""Data access layer. All SQL lives here; routers and services stay in dicts."""

import json
import uuid
from datetime import datetime, timezone

from . import state
from .db import Database
from .validation import CaseRow, RejectedRow


class ExportConflict(Exception):
    """A case in the export set changed status between select and update."""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _case_dict(row) -> dict:
    case = {
        "id": row["id"],
        "batch_id": row["batch_id"],
        "row_number": row["row_number"],
        "case_ref": row["case_ref"],
        "applicant_name": row["applicant_name"],
        "id_number": row["id_number"],
        "dob": row["dob"],
        "issue_date": row["issue_date"],
        "image_ref": row["image_ref"],
        "status": row["status"],
        "ocr_reason": row["ocr_reason"],
        "ocr": json.loads(row["ocr_fields"]) if row["ocr_fields"] else None,
        "export_id": row["export_id"],
    }
    return case


class Repository:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- batches

    def insert_batch(
        self,
        batch_id: str,
        source_name: str | None,
        accepted: list[CaseRow],
        rejected: list[RejectedRow],
    ) -> None:
        now = utcnow()
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO batches (id, created_at, source_name, accepted_count,"
                " rejected_count) VALUES (?, ?, ?, ?, ?)",
                (batch_id, now, source_name, len(accepted), len(rejected)),
            )
            for row in accepted:
                conn.execute(
                    "INSERT INTO cases (id, batch_id, row_number, case_ref,"
                    " applicant_name, id_number, dob, issue_date, image_ref,"
                    " status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        uuid.uuid4().hex,
                        batch_id,
                        row.row_number,
                        row.case_ref,
                        row.applicant_name,
                        row.id_number,
                        row.dob,
                        row.issue_date,
                        row.image_ref,
                        state.PENDING,
                        now,
                    ),
                )
            for row in rejected:
                conn.execute(
                    "INSERT INTO rejected_rows (batch_id, row_number, case_ref, reason)"
                    " VALUES (?, ?, ?, ?)",
                    (batch_id, row.row_number, row.case_ref, row.reason),
                )

    def get_batch(self, batch_id: str) -> dict | None:
        with self.db.read() as conn:
            batch = conn.execute(
                "SELECT * FROM batches WHERE id = ?", (batch_id,)
            ).fetchone()
            if batch is None:
                return None
            counts = {status: 0 for status in state.ALL_STATUSES}
            for row in conn.execute(
                "SELECT status, COUNT(*) AS n FROM cases WHERE batch_id = ?"
                " GROUP BY status",
                (batch_id,),
            ):
                counts[row["status"]] = row["n"]
            rejected = [
                dict(row)
                for row in conn.execute(
                    "SELECT row_number, case_ref, reason FROM rejected_rows"
                    " WHERE batch_id = ? ORDER BY row_number",
                    (batch_id,),
                )
            ]
        total = sum(counts.values())
        if batch["process_started_at"] is None:
            batch_status = "imported"
        elif counts[state.PENDING] > 0:
            batch_status = "processing"
        else:
            batch_status = "processed"
        return {
            "batch_id": batch["id"],
            "source_name": batch["source_name"],
            "created_at": batch["created_at"],
            "status": batch_status,
            "accepted_count": batch["accepted_count"],
            "rejected_count": batch["rejected_count"],
            "total_cases": total,
            "processed_cases": total - counts[state.PENDING],
            "counts": counts,
            "rejected_rows": rejected,
        }

    def mark_process_started(self, batch_id: str) -> None:
        with self.db.write() as conn:
            conn.execute(
                "UPDATE batches SET process_started_at = COALESCE(process_started_at, ?)"
                " WHERE id = ?",
                (utcnow(), batch_id),
            )

    # ------------------------------------------------------------------ cases

    def list_cases(
        self, batch_id: str, status: str | None, page: int, page_size: int
    ) -> dict:
        where = "batch_id = ?"
        params: list = [batch_id]
        if status:
            where += " AND status = ?"
            params.append(status)
        with self.db.read() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS n FROM cases WHERE {where}", params
            ).fetchone()["n"]
            rows = conn.execute(
                f"SELECT * FROM cases WHERE {where} ORDER BY row_number"
                " LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        return {
            "items": [_case_dict(row) for row in rows],
            "page": page,
            "page_size": page_size,
            "total": total,
        }

    def get_case(self, case_id: str) -> dict | None:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return _case_dict(row) if row else None

    def pending_cases(self, batch_id: str) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, case_ref, image_ref FROM cases"
                " WHERE batch_id = ? AND status = ? ORDER BY row_number",
                (batch_id, state.PENDING),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_ocr_result(
        self,
        case_id: str,
        status: str,
        fields: dict | None = None,
        reason: str | None = None,
    ) -> bool:
        """Store the terminal OCR outcome; only a still-pending case is updated.

        The conditional update is what makes repeated processing safe: a second
        worker (or a retried batch) cannot overwrite an already stored result.
        """
        with self.db.write() as conn:
            cursor = conn.execute(
                "UPDATE cases SET status = ?, ocr_fields = ?, ocr_reason = ?,"
                " updated_at = ? WHERE id = ? AND status = ?",
                (
                    status,
                    json.dumps(fields) if fields is not None else None,
                    reason,
                    utcnow(),
                    case_id,
                    state.PENDING,
                ),
            )
            return cursor.rowcount == 1

    def reset_case_for_reprocess(self, case_id: str) -> tuple[str | None, str | None]:
        """Return (status, error). status is None when the case does not exist."""
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT status, ocr_reason, image_ref FROM cases WHERE id = ?", (case_id,)
            ).fetchone()
            if row is None:
                return None, None
            if row["status"] != state.OCR_FAILED:
                return row["status"], (
                    f"only cases in {state.OCR_FAILED} can be reprocessed"
                    f" (status: {row['status']})"
                )
            if row["ocr_reason"] and row["ocr_reason"].startswith("unreadable scan:"):
                return row["status"], (
                    "the scan is unreadable; repeating OCR cannot fix it —"
                    " replace the image and import a corrected row"
                )
            conn.execute(
                "UPDATE cases SET status = ?, ocr_fields = NULL, ocr_reason = NULL,"
                " updated_at = ? WHERE id = ? AND status = ?",
                (state.PENDING, utcnow(), case_id, state.OCR_FAILED),
            )
            return state.PENDING, None

    def apply_review(
        self, case_id: str, stage: int, decision: str
    ) -> tuple[str | None, str | None]:
        """Return (status, error).

        status is None when the case does not exist. On success status is the
        new status; on an invalid transition it is the unchanged current status
        and error explains why (the caller maps it to HTTP 409).
        """
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT status FROM cases WHERE id = ?", (case_id,)
            ).fetchone()
            if row is None:
                return None, None
            current = row["status"]
            new_status = state.next_status(current, stage, decision)
            if new_status is None:
                return current, state.transition_error(current, stage, decision)
            now = utcnow()
            column = "stage1_decided_at" if stage == 1 else "stage2_decided_at"
            conn.execute(
                f"UPDATE cases SET status = ?, {column} = ?, updated_at = ?"
                " WHERE id = ? AND status = ?",
                (new_status, now, now, case_id, current),
            )
            return new_status, None

    # ---------------------------------------------------------------- exports

    def stage2_approved_cases(self, batch_id: str) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM cases WHERE batch_id = ? AND status = ?"
                " ORDER BY row_number",
                (batch_id, state.STAGE2_APPROVED),
            ).fetchall()
        return [_case_dict(row) for row in rows]

    def count_exports(self, batch_id: str) -> int:
        with self.db.read() as conn:
            return conn.execute(
                "SELECT COUNT(*) AS n FROM exports WHERE batch_id = ?", (batch_id,)
            ).fetchone()["n"]

    def create_export(
        self,
        export_id: str,
        batch_id: str,
        filename: str,
        path: str,
        idempotency_key: str,
        case_ids: list[str],
    ) -> None:
        now = utcnow()
        placeholders = ",".join("?" for _ in case_ids)
        with self.db.write() as conn:
            cursor = conn.execute(
                f"UPDATE cases SET status = ?, export_id = ?, updated_at = ?"
                f" WHERE id IN ({placeholders}) AND status = ?",
                [state.EXPORTED, export_id, now, *case_ids, state.STAGE2_APPROVED],
            )
            if cursor.rowcount != len(case_ids):
                raise ExportConflict("approved cases changed during export; retry")
            conn.execute(
                "INSERT INTO exports (id, batch_id, filename, path, idempotency_key,"
                " case_count, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    export_id,
                    batch_id,
                    filename,
                    path,
                    idempotency_key,
                    len(case_ids),
                    "pending",
                    now,
                ),
            )

    def get_export(self, export_id: str) -> dict | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM exports WHERE id = ?", (export_id,)
            ).fetchone()
        if row is None:
            return None
        export = dict(row)
        export["receipt"] = json.loads(export["receipt"]) if export["receipt"] else None
        return export

    def record_delivery(
        self,
        export_id: str,
        status: str,
        receipt: dict | None = None,
        error: str | None = None,
    ) -> None:
        with self.db.write() as conn:
            conn.execute(
                "UPDATE exports SET status = ?, receipt = ?, last_error = ?,"
                " delivered_at = ? WHERE id = ?",
                (
                    status,
                    json.dumps(receipt) if receipt is not None else None,
                    error,
                    utcnow() if status == "delivered" else None,
                    export_id,
                ),
            )

