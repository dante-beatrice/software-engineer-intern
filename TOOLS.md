# Tool usage record

| Tool or source | Use | Files materially influenced |
|---|---|---|
| Claude Code CLI (model served through the DeepSeek API) | Initial implementation of the API, tests, deployment files, and documentation | `q1_api/app/**`, `q1_api/tests/**`, `q3_deploy/**`, `.github/workflows/ci.yml`, `REFLECTION.md`, `TOOLS.md`, `AI_LOG.md` |
| Python 3.12 standard library docs (sqlite3 backup API, asyncio semaphore/task, csv) | Online database backup, background task scheduling, CSV parsing | `q1_api/app/db.py`, `q1_api/app/services/worker.py`, `q1_api/app/validation.py`, `q3_deploy/scripts/backup.sh` |
| FastAPI, Starlette, httpx, and pytest-asyncio documentation | Routing, lifespan, ASGI test transport, timeouts, retries | `q1_api/app/main.py`, `q1_api/app/routers/**`, `q1_api/tests/**` |
| Mock service contracts in `mock_ocr/README.md` and `mock_onboarding/README.md` | Failure semantics, headers, debug endpoints, and idempotency behavior | `q1_api/app/services/ocr.py`, `q1_api/app/services/onboarding.py` |
