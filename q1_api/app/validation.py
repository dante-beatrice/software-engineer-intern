"""CSV validation for batch import.

Returns accepted case rows and per-row rejection reasons. Bad input produces a
report, never an exception, so staff get a 2xx response with fixable messages
instead of a 500 with a stack trace.
"""
import csv
import io
from dataclasses import dataclass
from datetime import date, datetime

REQUIRED_COLUMNS = (
    "case_ref",
    "applicant_name",
    "id_number",
    "dob",
    "issue_date",
    "image_ref",
)


class CsvStructureError(ValueError):
    """The file cannot be read as a batch CSV at all (e.g. missing columns)."""


@dataclass(frozen=True)
class CaseRow:
    row_number: int
    case_ref: str
    applicant_name: str
    id_number: str
    dob: str
    issue_date: str
    image_ref: str


@dataclass(frozen=True)
class RejectedRow:
    row_number: int
    case_ref: str
    reason: str


def _parse_date(value: str) -> date | None:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None
    # strptime accepts some ambiguous forms; require the exact width too.
    return parsed if parsed.isoformat() == value else None


def parse_csv(text: str, today: date | None = None) -> tuple[list[CaseRow], list[RejectedRow]]:
    today = today or date.today()
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise CsvStructureError("CSV has no header row")

    headers = {name.strip() for name in reader.fieldnames if name}
    missing = [column for column in REQUIRED_COLUMNS if column not in headers]
    if missing:
        raise CsvStructureError("CSV missing required columns: " + ", ".join(missing))

    accepted: list[CaseRow] = []
    rejected: list[RejectedRow] = []
    first_seen: dict[str, int] = {}

    for row_number, raw in enumerate(reader, start=2):
        row = {}
        for key, value in raw.items():
            if key is None:  # extra columns beyond the header
                continue
            if isinstance(value, list):
                value = ",".join(part for part in value if part is not None)
            row[key.strip()] = (value or "").strip()

        if not any(row.values()):
            continue  # blank line

        problems: list[str] = []
        case_ref = row.get("case_ref", "")

        if not case_ref:
            problems.append("case_ref is required")
        for field in ("applicant_name", "id_number", "image_ref"):
            if not row.get(field, ""):
                problems.append(f"{field} is required")

        dob = row.get("dob", "")
        issue_date = row.get("issue_date", "")
        dob_value = _parse_date(dob)
        issue_value = _parse_date(issue_date)

        if dob_value is None:
            problems.append(f"dob must be a real date in YYYY-MM-DD format (got {dob!r})")
        elif dob_value >= today:
            problems.append("dob must be before today")

        if issue_value is None:
            problems.append(
                f"issue_date must be a real date in YYYY-MM-DD format (got {issue_date!r})"
            )
        else:
            if issue_value > today:
                problems.append("issue_date cannot be in the future")
            if dob_value is not None and issue_value < dob_value:
                problems.append("issue_date cannot be before dob")

        if case_ref:
            earlier = first_seen.get(case_ref)
            if earlier is not None:
                problems.append(f"duplicate case_ref {case_ref!r} (first seen at row {earlier})")
            else:
                first_seen[case_ref] = row_number

        if problems:
            rejected.append(RejectedRow(row_number, case_ref, "; ".join(problems)))
        else:
            accepted.append(
                CaseRow(
                    row_number=row_number,
                    case_ref=case_ref,
                    applicant_name=row["applicant_name"],
                    id_number=row["id_number"],
                    dob=dob,
                    issue_date=issue_date,
                    image_ref=row["image_ref"],
                )
            )

    return accepted, rejected
