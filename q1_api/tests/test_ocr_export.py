"""Q2: OCR failure handling, recovery, export, and idempotent delivery."""

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.services.ocr import OcrClient, OcrFailure, OcrUnreadable
from app.services.onboarding import OnboardingClient
from helpers import (
    ExhaustedOcr,
    FakeOnboardingClient,
    FlakyOcr,
    approve,
    first_case,
    import_sample,
    process_and_wait,
)


def http_client_for(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


async def test_exhausted_ocr_marks_case_failed_with_reason(settings):
    app = create_app(
        settings, ocr_client=ExhaustedOcr(), onboarding_client=FakeOnboardingClient()
    )
    async with http_client_for(app) as client:
        batch = await import_sample(client)
        await process_and_wait(app, client, batch["batch_id"])

        failed = await first_case(client, batch["batch_id"], "ocr_failed")
        assert "after 3 attempts" in failed["ocr_reason"]

        view = (await client.get(f"/api/batches/{batch['batch_id']}")).json()
        assert view["counts"]["ocr_failed"] == 43
        assert view["counts"]["ocr_done"] == 0
        assert view["status"] == "processed"


async def test_reprocess_recovers_a_transiently_failed_case(settings):
    app = create_app(
        settings, ocr_client=FlakyOcr(), onboarding_client=FakeOnboardingClient()
    )
    async with http_client_for(app) as client:
        batch = await import_sample(client)
        await process_and_wait(app, client, batch["batch_id"])

        failed = await first_case(client, batch["batch_id"], "ocr_failed")
        response = await client.post(f"/api/cases/{failed['id']}/reprocess")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "ocr_done"


async def test_reprocess_rejects_unreadable_scan(client, app):
    batch = await import_sample(client)
    await process_and_wait(app, client, batch["batch_id"])

    # The first failed row in the sample is a badscan image.
    failed = await first_case(client, batch["batch_id"], "ocr_failed")
    assert failed["ocr_reason"].startswith("unreadable scan:")

    response = await client.post(f"/api/cases/{failed['id']}/reprocess")
    assert response.status_code == 409
    assert "unreadable" in response.json()["detail"]


async def test_export_delivers_approved_cases_once(client, app):
    batch = await import_sample(client)
    batch_id = batch["batch_id"]
    await process_and_wait(app, client, batch_id)

    for _ in range(2):
        case = await first_case(client, batch_id, "ocr_done")
        assert (await approve(client, case["id"], 1)).status_code == 200
        assert (await approve(client, case["id"], 2)).status_code == 200

    response = await client.post(f"/api/batches/{batch_id}/export")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "delivered"
    assert body["case_count"] == 2
    assert body["receipt"]["delivery_id"].startswith("DLV-FAKE")
    assert body["idempotency_key"] == body["filename"]

    fake = app.state.fake_onboarding
    assert len(fake.calls) == 1
    assert fake.calls[0][1] == body["idempotency_key"]

    exported = await client.get(
        f"/api/batches/{batch_id}/cases", params={"status": "exported"}
    )
    assert exported.json()["total"] == 2

    again = await client.post(f"/api/batches/{batch_id}/export")
    assert again.status_code == 409  # nothing new to export


async def test_later_export_uses_a_new_key_and_new_cases_only(client, app):
    batch = await import_sample(client)
    batch_id = batch["batch_id"]
    await process_and_wait(app, client, batch_id)

    first = await first_case(client, batch_id, "ocr_done")
    await approve(client, first["id"], 1)
    await approve(client, first["id"], 2)
    first_export = (await client.post(f"/api/batches/{batch_id}/export")).json()

    second = await first_case(client, batch_id, "ocr_done")
    await approve(client, second["id"], 1)
    await approve(client, second["id"], 2)
    second_export = (await client.post(f"/api/batches/{batch_id}/export")).json()

    assert second_export["case_count"] == 1
    assert second_export["idempotency_key"] != first_export["idempotency_key"]
    assert len(app.state.fake_onboarding.calls) == 2


# ------------------------------------------------ client retry behaviour


async def test_ocr_client_retries_transient_failures_then_succeeds():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(500, json={"error": "transient OCR engine error"})
        return httpx.Response(200, json={"id_number": "TEST-ID-123456"})

    settings = Settings(backoff_base_seconds=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        fields = await OcrClient(settings, http).parse("APPL-1", "scan.jpg")

    assert fields["id_number"] == "TEST-ID-123456"
    assert len(calls) == 3


async def test_ocr_client_reports_exhausted_retries():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    settings = Settings(backoff_base_seconds=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(OcrFailure) as excinfo:
            await OcrClient(settings, http).parse("APPL-1", "scan.jpg")

    assert "after 3 attempts" in str(excinfo.value)


async def test_ocr_client_does_not_retry_unreadable_scans():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(422, json={"error": "cannot read identity-card fields"})

    settings = Settings(backoff_base_seconds=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(OcrUnreadable):
            await OcrClient(settings, http).parse("APPL-1", "id_badscan_1.jpg")

    assert len(calls) == 1


async def test_onboarding_retry_after_lost_response_reuses_the_key():
    keys = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["Idempotency-Key"])
        if len(keys) == 1:
            # Simulates the mock delaying the receipt past the client timeout
            # after it has already recorded the ingestion.
            raise httpx.ReadTimeout("receipt delayed")
        return httpx.Response(200, json={"delivery_id": "DLV-0001", "deduplicated": True})

    settings = Settings(backoff_base_seconds=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        receipt = await OnboardingClient(settings, http).deliver(
            "EXPORT-abc12345-001.csv", "EXPORT-abc12345-001.csv", b"a,b\n"
        )

    assert receipt["deduplicated"] is True
    assert keys == ["EXPORT-abc12345-001.csv", "EXPORT-abc12345-001.csv"]
