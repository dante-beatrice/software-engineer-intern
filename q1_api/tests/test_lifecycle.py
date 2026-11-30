"""Q1.2/Q1.3: the review protocol and its invalid transitions."""

from helpers import approve, first_case, import_sample, process_and_wait


async def test_successful_case_lifecycle(client, app):
    batch = await import_sample(client)
    batch_id = batch["batch_id"]
    await process_and_wait(app, client, batch_id)

    case = await first_case(client, batch_id, "ocr_done")
    assert case["ocr"]["full_name"].startswith("OCR ")

    stage1 = await approve(client, case["id"], 1)
    assert stage1.status_code == 200, stage1.text
    assert stage1.json()["status"] == "stage1_approved"

    stage2 = await approve(client, case["id"], 2)
    assert stage2.status_code == 200, stage2.text
    assert stage2.json()["status"] == "stage2_approved"

    batch_view = (await client.get(f"/api/batches/{batch_id}")).json()
    assert batch_view["counts"]["stage2_approved"] >= 1
    assert batch_view["counts"]["pending"] == 0


async def test_invalid_transitions_return_409(client, app):
    batch = await import_sample(client)
    batch_id = batch["batch_id"]
    await process_and_wait(app, client, batch_id)
    case = await first_case(client, batch_id, "ocr_done")

    # 1. stage 2 before stage 1 approval
    early = await approve(client, case["id"], 2)
    assert early.status_code == 409
    assert early.json()["detail"]

    # 2. reviewing a case that has not finished OCR
    fresh = await import_sample(client)
    pending_case = await first_case(client, fresh["batch_id"], "pending")
    unreviewable = await approve(client, pending_case["id"], 1)
    assert unreviewable.status_code == 409

    # 3. repeating a decision for the same stage
    assert (await approve(client, case["id"], 1)).status_code == 200
    repeated = await approve(client, case["id"], 1)
    assert repeated.status_code == 409

    # 4. reviewing a case whose OCR failed
    failed = await first_case(client, batch_id, "ocr_failed")
    failed_review = await approve(client, failed["id"], 1)
    assert failed_review.status_code == 409


async def test_stage1_rejection_is_terminal(client, app):
    batch = await import_sample(client)
    await process_and_wait(app, client, batch["batch_id"])
    case = await first_case(client, batch["batch_id"], "ocr_done")

    rejected = await approve(client, case["id"], 1, decision="reject")
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "stage1_rejected"

    stage2 = await approve(client, case["id"], 2)
    assert stage2.status_code == 409


async def test_review_unknown_case_returns_404(client):
    response = await approve(client, "does-not-exist", 1)
    assert response.status_code == 404
