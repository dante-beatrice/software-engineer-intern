# Implementation reflection

## 1. Design decisions

| Decision | Rationale |
|---|---|
| Database | SQLite through the Python standard library. It removes a compose service and a driver dependency, and `python -m pytest q1_api/` runs from a clean checkout without a database server. WAL mode keeps reads available during writes; each operation uses a short-lived connection so the sync endpoints (thread pool), async endpoints, and the OCR worker share the file safely. Persistence in deployment comes from the `api_data` volume. MongoDB was not used: the workload is a single writer with small documents, and SQLite's online backup API covers the backup requirement without extra infrastructure. |
| Background OCR processing | One `asyncio` task per batch inside the API process, with `Semaphore(5)` bounding parallel vendor calls. No "processing" status is stored: a case stays `pending` until a terminal OCR result is written, and that write is conditional on `WHERE status = 'pending'`. A killed worker therefore leaves cases pending, so `POST /api/batches/{id}/process` resumes them; duplicate workers cannot overwrite an existing result. At this scale (tens of cases, calls dominated by I/O) a broker and worker tier add operational cost without changing the outcome. |
| Review state machine | `q1_api/app/state.py` owns the only transition table `(current status, stage, decision) -> next status`. Routers call `next_status` and turn a miss into HTTP 409 with a reason from `transition_error`. Rejection at either stage is terminal. |
| Delivery idempotency key | The export file name, `EXPORT-{batch id prefix}-{sequence}.csv`. It is derived from export identity, is stable across every retry of that export, and differs for every other export (batch id plus sequence). Delivery attempts, including manual redelivery, reuse the stored key, so the mock deduplicates a retry after a lost receipt instead of ingesting the file twice. |

## 2. Mock observations and retry configuration

| Item | Measurement or decision |
|---|---|
| Observed OCR failure rates | Clean run of the 43 accepted sample cases with the mock's default seed 42 and concurrency 5: **64 attempts = 35 `ok` (54.7%), 14 `error_500` (21.9%), 10 `hang` (15.6%), 5 `unreadable` (7.8%)**. Measured by reading `GET http://localhost:9100/debug/requests` after the batch finished. Per case: 35 reached `ocr_done`; 8 reached `ocr_failed` (5 unreadable scans + 3 exhausted retries). The file has 5 `badscan` rows out of 50 (10%); 5 of the 43 accepted rows (11.6%) are unreadable. Concurrent requests change the seeded sequence, so these are observed values, not configured probabilities. |
| OCR timeout | 5 s per attempt (`OCR_TIMEOUT_SECONDS`). Normal parses return in milliseconds; a "hang" outcome is delayed by 600 s. 5 s is over two orders of magnitude above normal latency and well below the stall, so a hung call is abandoned and retried instead of pinning a batch. Parsing has no billing or callbacks, so abandoning an attempt is safe. |
| Retry limit | 3 attempts per case with exponential backoff of 0.5 s then 1 s (`OCR_MAX_ATTEMPTS`, `BACKOFF_BASE_SECONDS`). For a readable image each attempt fails with probability 0.20 + 0.10 = 0.30; three attempts exhaust at about 0.3^3 = 2.7%. The observed 3/43 (7.0%) is consistent with this small sample. Delivery uses 5 attempts with a 10 s timeout, because a lost receipt costs one timeout and a deduplicated retry. |
| Exhausted retries | The case is stored as `ocr_failed` with the last error, e.g. `OCR failed after 3 attempts: timeout after 5s` or `HTTP 500: ...`. Staff find these with `GET /api/batches/{id}/cases?status=ocr_failed` and read `ocr_reason`; the batch counts show the size of the queue. Transient failures are retried with `POST /api/cases/{id}/reprocess`. An unreadable scan is rejected by that endpoint with HTTP 409 — the image must be replaced and a corrected row imported. |

## 3. Verification evidence

### OCR recovery

A 43-case batch was stopped mid-OCR processing by terminating the API process
(`counts at interrupt: pending 31, ocr_done 10, ocr_failed 2`). The process was
restarted and `POST /api/batches/{id}/process` was called again. Final counts:
`pending 0, ocr_done 38, ocr_failed 5`, batch status `processed`. The 34 cases
that reached `ocr_done` in both the clean run and the interrupted run were
compared field by field: **all stored OCR field sets were identical** (no
mismatches). The five `badscan` images failed in both runs with
`unreadable scan: ...`.

The clean run's `GET /debug/requests` log recorded the attempts shown in
section 2 (64 attempts: 35 ok, 14 error_500, 10 hang, 5 unreadable). No case
was left in an intermediate state after either run.

### Account-opening submission

`GET http://localhost:9200/debug/deliveries` after the first export returned
exactly one record:

```text
delivery_id      DLV-0001
idempotency_key  EXPORT-2c9bdd35-001.csv
file_name        EXPORT-2c9bdd35-001.csv
attempts         2
```

The first attempt was ingested and the mock delayed the receipt past the
client's 10 s timeout; the retry reused the key and received the stored
receipt (`deduplicated: true`). There was no second ingestion. The smoke test
run produced one record for `DLV-0002` with `attempts: 1`, also exactly one
ingestion per export.

### Backup retention

Nine backups were created against the running database with the same online
backup call used by `scripts/backup.sh`; retention then kept the newest seven:

```text
before retention (9 files):
  app-20261201T120001.db ... app-20261201T120009.db

after retention (7 files):
  app-20261201T120003.db app-20261201T120004.db app-20261201T120005.db
  app-20261201T120006.db app-20261201T120007.db app-20261201T120008.db
  app-20261201T120009.db
newest backup still readable, cases: 86
```

## 4. AI-generated code requiring further review

The implementation was generated with Claude Code (see `AI_LOG.md`). The parts
that most need line-by-line review before the interview:

- `q1_api/app/repository.py` — the conditional `UPDATE ... WHERE status = ?`
  statements and the `BEGIN IMMEDIATE` transactions: confirm the read-then-write
  paths cannot double-apply a review or OCR result.
- `q1_api/app/services/worker.py` — `asyncio.create_task`, the batch task
  registry, and cancellation: confirm a stopped worker leaves cases `pending`
  and that the semaphore is created in the running loop.
- `q1_api/app/services/onboarding.py` — the timeout-then-retry path: confirm
  reusing the key after a lost receipt is understood for each failure branch.
- `q3_deploy/scripts/backup.sh` — the `docker compose exec -T` heredoc and the
  retention arithmetic.

## 5. Incomplete work and next steps

- Docker Compose startup was not executed on the build machine: Docker Desktop
  cannot start because WSL2 virtualization is unavailable there (the WSL2
  feature needs a reboot / virtualization enabled). `docker compose config`
  validates the compose file, and every non-container path was verified: the
  full workflow ran against both mocks, `bash scripts/smoke_test.sh` passed
  against the API, and `python -m pytest q1_api/` passes.
- Remaining submission steps, outside the application: start
  `docker compose up --build` from `q3_deploy/` on a machine with a working
  Docker daemon, run the smoke test through nginx, then fork the repository and
  push the module commits.
- With one additional day: run the Compose deployment and the nginx-routed
  smoke test, and add a soak test with several batches to confirm the SQLite
  write lock under sustained worker load.
