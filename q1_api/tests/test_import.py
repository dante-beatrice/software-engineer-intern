"""Q1.1: batch import validation and case listing."""

from helpers import import_sample, upload_csv


async def test_sample_csv_counts_and_rejection_reasons(client):
    import_sample_response = await upload_csv(client)
    assert import_sample_response.status_code == 201, import_sample_response.text
    body = import_sample_response.json()

    assert body["accepted_count"] == 43
    assert body["rejected_count"] == 7

    # Row numbers are CSV line numbers: the header is line 1.
    reasons = {row["row_number"]: row["reason"] for row in body["rejected_rows"]}
    assert set(reasons) == {6, 13, 18, 19, 28, 41, 48}

    assert "dob" in reasons[6]  # month 13
    assert "applicant_name" in reasons[13]  # missing name
    assert "duplicate case_ref" in reasons[18]  # repeats line 8
    assert "dob" in reasons[19]  # DD/MM/YYYY instead of YYYY-MM-DD
    assert "dob" in reasons[28]  # "unknown"
    assert "applicant_name" in reasons[41]  # missing name
    assert "duplicate case_ref" in reasons[48]  # repeats line 32


async def test_batch_details_report_pending_cases(client):
    body = await import_sample(client)
    response = await client.get(f"/api/batches/{body['batch_id']}")
    assert response.status_code == 200
    batch = response.json()

    assert batch["status"] == "imported"
    assert batch["total_cases"] == 43
    assert batch["counts"]["pending"] == 43
    assert batch["processed_cases"] == 0
    assert len(batch["rejected_rows"]) == 7


async def test_case_listing_filters_and_paginates(client):
    body = await import_sample(client)
    batch_id = body["batch_id"]

    page = await client.get(
        f"/api/batches/{batch_id}/cases", params={"page": 2, "page_size": 10}
    )
    assert page.status_code == 200
    assert page.json()["total"] == 43
    assert len(page.json()["items"]) == 10

    filtered = await client.get(
        f"/api/batches/{batch_id}/cases", params={"status": "stage2_approved"}
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 0

    unknown = await client.get(
        f"/api/batches/{batch_id}/cases", params={"status": "not-a-status"}
    )
    assert unknown.status_code == 400


async def test_missing_columns_return_400_not_500(client):
    response = await upload_csv(client, b"case_ref,applicant_name\nAPPL-1,Someone\n")
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "issue_date" in detail
    assert "Stack" not in detail


async def test_duplicate_case_ref_points_at_the_first_row(client):
    rows = (
        "APPL-100,Name One,TEST-ID-1,1980-01-01,2020-01-01,scan_a.jpg\n"
        "APPL-100,Name One,TEST-ID-1,1980-01-01,2020-01-01,scan_b.jpg\n"
    )
    response = await upload_csv(client, ("case_ref,applicant_name,id_number,dob,"
                                         "issue_date,image_ref\n" + rows).encode())
    body = response.json()
    assert body["accepted_count"] == 1
    assert body["rejected_count"] == 1
    assert "first seen at row 2" in body["rejected_rows"][0]["reason"]
