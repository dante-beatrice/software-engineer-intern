"""Reusable test doubles and request helpers."""

import hashlib
from pathlib import Path

import httpx

from app.services.ocr import OcrFailure, OcrUnreadable

SAMPLE_CSV = Path(__file__).resolve().parents[2] / "data" / "account_applications.csv"

CSV_HEADER = "case_ref,applicant_name,id_number,dob,issue_date,image_ref\n"


def csv_text(*rows: tuple[str, str, str, str, str, str]) -> bytes:
    return (CSV_HEADER + "".join(",".join(row) + "\n" for row in rows)).encode()


class FakeOcrClient:
    """Deterministic stand-in for the vendor; badscan images are unreadable."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    async def parse(self, case_id: str, image_ref: str) -> dict:
        self.calls.append((case_id, image_ref))
        if "badscan" in image_ref.lower():
            raise OcrUnreadable(
                f"cannot read identity-card fields from '{image_ref}' (scan quality)"
            )
        digest = hashlib.sha256(image_ref.encode()).hexdigest()
        return {
            "id_number": f"TEST-ID-{digest[:6]}",
            "full_name": f"OCR {case_id}",
            "dob": "1980-01-01",
            "issue_date": "2020-01-01",
            "confidence": 0.9,
        }


class ExhaustedOcr:
    """Every attempt fails, as after the retry limit is spent."""

    async def parse(self, case_id: str, image_ref: str) -> dict:
        raise OcrFailure("OCR failed after 3 attempts: HTTP 500: transient engine error")


class FlakyOcr:
    """First parse per image fails, the second succeeds (recovery test)."""

    def __init__(self):
        self.attempts: dict[str, int] = {}

    async def parse(self, case_id: str, image_ref: str) -> dict:
        count = self.attempts.get(image_ref, 0)
        self.attempts[image_ref] = count + 1
        if count == 0:
            raise OcrFailure("OCR failed after 3 attempts: timeout after 5s")
        return {
            "id_number": "TEST-ID-777777",
            "full_name": f"OCR {case_id}",
            "dob": "1980-01-01",
            "issue_date": "2020-01-01",
            "confidence": 0.88,
        }


class FakeOnboardingClient:
    """Records deliveries and returns a receipt shaped like the mock's."""

    def __init__(self):
        self.calls: list[tuple[str, str, bytes]] = []

    async def deliver(self, file_name: str, idempotency_key: str, content: bytes) -> dict:
        self.calls.append((file_name, idempotency_key, content))
        return {
            "delivery_id": f"DLV-FAKE-{len(self.calls):04d}",
            "idempotency_key": idempotency_key,
            "file_name": file_name,
            "sha256": hashlib.sha256(content).hexdigest(),
            "ingested_at": 0,
            "attempts": 1,
        }


async def upload_csv(client: httpx.AsyncClient, content: bytes | None = None):
    return await client.post(
        "/api/batches",
        files={
            "file": (
                "account_applications.csv",
                content if content is not None else SAMPLE_CSV.read_bytes(),
                "text/csv",
            )
        },
    )


async def import_sample(client: httpx.AsyncClient) -> dict:
    response = await upload_csv(client)
    assert response.status_code == 201, response.text
    return response.json()


async def process_and_wait(app, client: httpx.AsyncClient, batch_id: str) -> dict:
    response = await client.post(f"/api/batches/{batch_id}/process")
    assert response.status_code == 202, response.text
    # Fake clients finish immediately; waiting for the scheduled task keeps
    # the test deterministic instead of polling.
    await app.state.ocr_processor.wait(batch_id)
    return response.json()


async def first_case(client: httpx.AsyncClient, batch_id: str, status: str) -> dict:
    response = await client.get(
        f"/api/batches/{batch_id}/cases",
        params={"status": status, "page_size": 1},
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert items, f"no case with status {status}"
    return items[0]


async def approve(client: httpx.AsyncClient, case_id: str, stage: int, decision: str = "approve"):
    return await client.post(
        f"/api/cases/{case_id}/review",
        json={"stage": stage, "decision": decision},
    )
