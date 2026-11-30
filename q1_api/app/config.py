"""Runtime settings, read from environment variables.

Defaults target local development (`uvicorn app.main:app` from `q1_api/` with
the two mocks running on localhost). The compose deployment overrides them
through `q3_deploy/.env`.
"""
import os
from dataclasses import dataclass


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    database_path: str = "data.db"
    export_dir: str = "exports"

    ocr_url: str = "http://localhost:9100/ocr/parse"
    onboarding_url: str = "http://localhost:9200/ingest"

    # The mock answers a normal parse immediately but stalls "hang" outcomes
    # for 600 s. A short per-attempt timeout is the only way one stuck image
    # cannot pin the whole batch; parsing has no side effects, so abandoning
    # the attempt and retrying is safe.
    ocr_timeout_seconds: float = 5.0
    ocr_max_attempts: int = 3
    ocr_concurrency: int = 5

    # The account-opening mock records a successful ingestion *before* it may
    # delay the receipt by 120 s. The client has to give up well before that
    # and retry with the same idempotency key, which then returns the stored
    # receipt instead of ingesting a second time.
    onboarding_timeout_seconds: float = 10.0
    onboarding_max_attempts: int = 5

    backoff_base_seconds: float = 0.5
    max_upload_bytes: int = 10 * 1024 * 1024

    @classmethod
    def from_env(cls) -> "Settings":
        default = cls()
        return cls(
            database_path=os.environ.get("DATABASE_PATH", default.database_path),
            export_dir=os.environ.get("EXPORT_DIR", default.export_dir),
            ocr_url=os.environ.get("OCR_URL", default.ocr_url),
            onboarding_url=os.environ.get("ONBOARDING_URL", default.onboarding_url),
            ocr_timeout_seconds=_float("OCR_TIMEOUT_SECONDS", default.ocr_timeout_seconds),
            ocr_max_attempts=_int("OCR_MAX_ATTEMPTS", default.ocr_max_attempts),
            ocr_concurrency=_int("OCR_CONCURRENCY", default.ocr_concurrency),
            onboarding_timeout_seconds=_float(
                "ONBOARDING_TIMEOUT_SECONDS", default.onboarding_timeout_seconds
            ),
            onboarding_max_attempts=_int(
                "ONBOARDING_MAX_ATTEMPTS", default.onboarding_max_attempts
            ),
            backoff_base_seconds=_float("BACKOFF_BASE_SECONDS", default.backoff_base_seconds),
            max_upload_bytes=_int("MAX_UPLOAD_BYTES", default.max_upload_bytes),
        )


def backoff_delay(attempt: int, base_seconds: float) -> float:
    """Exponential backoff: 0.5 s, 1 s, 2 s, ... with the base as the first delay."""
    return base_seconds * (2 ** max(attempt - 1, 0))
