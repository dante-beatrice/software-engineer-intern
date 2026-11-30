# AI interaction record

## Interaction 1: Initial implementation

| Field | Description |
|---|---|
| Tool or model | Claude Code CLI, model served through the DeepSeek API (`deepseek-flash`) |
| Prompt or record | Request to complete the take-home end to end: build the FastAPI service for identity verification, integrate both mocks, complete the deployment files, and write tests and documentation, with clear comments and an orderly layout. Follow-up instructions set autonomous operation and excluded the final submission step. |
| Affected files | `q1_api/app/config.py`, `db.py`, `state.py`, `validation.py`, `models.py`, `repository.py`, `main.py`; `q1_api/app/routers/**`; `q1_api/app/services/**`; `q1_api/tests/**`; `q3_deploy/**`; `.github/workflows/ci.yml`; `REFLECTION.md`; `TOOLS.md`; this file |

### Adopted output

The full initial implementation: batch import with row-level validation, the
review state machine, in-process OCR processing with timeout/retry/backoff and
crash recovery, export and idempotent delivery, the SQLite storage layer, the
deployment files, the test suite, and the documentation.

### Changes and rejected output

- Rejected the README's MongoDB recommendation in favor of the standard-library
  SQLite option, to keep the test suite runnable from a clean checkout and to
  avoid an extra compose service and driver dependency.
- Rejected a Celery/Redis worker tier for OCR; background work runs as one
  `asyncio` task per batch in the API process, with `Semaphore(5)`.
- Rejected server-side file-path import in favor of multipart upload, so the
  endpoint works unchanged behind nginx and in local runs.
- Added beyond the minimum: `POST /api/cases/{id}/reprocess` for exhausted
  transient OCR failures and `POST /api/exports/{id}/deliver` for delivery
  retries. The optional task chosen is continuous integration, not the
  external partner API.
- The `~10% unreadable` statement in the exercise was treated as the five
  `badscan` sample rows, not as an OCR failure probability; observed rates are
  recorded separately in `REFLECTION.md`.
