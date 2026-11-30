"""Export file construction."""

import csv
import io
import json

# Applicant columns come from the imported CSV; ocr_* columns are the parsed
# identity fields that both review stages approved.
EXPORT_COLUMNS = [
    "case_ref",
    "applicant_name",
    "id_number",
    "dob",
    "issue_date",
    "image_ref",
    "ocr_id_number",
    "ocr_full_name",
    "ocr_dob",
    "ocr_issue_date",
    "ocr_confidence",
]


def build_export_csv(cases: list[dict]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=EXPORT_COLUMNS)
    writer.writeheader()
    for case in cases:
        ocr = case.get("ocr") or {}
        writer.writerow(
            {
                "case_ref": case["case_ref"],
                "applicant_name": case["applicant_name"],
                "id_number": case["id_number"],
                "dob": case["dob"],
                "issue_date": case["issue_date"],
                "image_ref": case["image_ref"],
                "ocr_id_number": ocr.get("id_number", ""),
                "ocr_full_name": ocr.get("full_name", ""),
                "ocr_dob": ocr.get("dob", ""),
                "ocr_issue_date": ocr.get("issue_date", ""),
                "ocr_confidence": ocr.get("confidence", ""),
            }
        )
    return buffer.getvalue().encode("utf-8")
