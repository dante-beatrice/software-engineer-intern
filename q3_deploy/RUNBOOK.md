# Operations runbook

Run deployment commands from `q3_deploy/`.

## Start the system

1. Copy the environment file: `cp .env.example .env` (defaults point at the
   compose service names and are correct for a local start).
2. Build and start everything: `docker compose up --build`.
   Startup order is enforced by health checks: `api` waits for both mocks,
   `nginx` waits for the API readiness probe and `mock_ocr`.
3. Check readiness: `curl -s http://localhost:8080/api/ready`
   Expected: `{"status":"ready","database":"ok"}`.
   (`/api/health` is liveness only; it does not touch the database.)
4. In another terminal: `bash scripts/smoke_test.sh`
   Expected: 43 accepted / 7 rejected rows, OCR counts, approvals at both
   stages, one export delivered with a `DLV-...` receipt, final counts with
   `exported: 1`.

## Read logs

`docker compose logs --tail=100 api mock_ocr mock_onboarding nginx`
(add `-f` to follow). API responses carry the case id and export id, which
also appear in related log lines.

The mocks keep request/debug records in memory (they reset on restart):

```bash
docker compose exec -T mock_ocr python -c "import urllib.request,json; print(json.dumps(json.load(urllib.request.urlopen('http://127.0.0.1:9100/debug/requests')), indent=2))"
docker compose exec -T mock_onboarding python -c "import urllib.request,json; print(json.dumps(json.load(urllib.request.urlopen('http://127.0.0.1:9200/debug/deliveries')), indent=2))"
```

The SQLite file lives at `/data/app.db` in the `api_data` volume:

```bash
docker compose exec -T api python -c "import sqlite3; c=sqlite3.connect('/data/app.db'); print(c.execute('select status, count(*) from cases group by status').fetchall())"
```

## Diagnose OCR failures

1. Check the OCR service: `docker compose ps mock_ocr` should show
   `healthy`; `docker compose exec -T mock_ocr python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:9100/online').read())"`
   should print `{"online": true}`.
2. Find failed cases with their stored reasons:
   `curl -s "http://localhost:8080/api/batches/<batch_id>/cases?status=ocr_failed&page_size=100"`
3. Act on the reason:
   - `unreadable scan: ...` — the image is bad. Replace the scan and import a
     corrected row; reprocessing cannot help (the reprocess endpoint returns
     HTTP 409 for these cases).
   - `OCR failed after 3 attempts: ...` — transient failure. Retry the case:
     `curl -X POST http://localhost:8080/api/cases/<case_id>/reprocess`
4. If the OCR service was down, restart it (`docker compose restart mock_ocr`),
   wait for `healthy`, then reprocess the failed cases. Cases left `pending`
   by a crashed worker are picked up by rerunning the batch:
   `curl -X POST http://localhost:8080/api/batches/<batch_id>/process`

## Back up

`bash scripts/backup.sh` — safe while the system is running (SQLite online
backup API). It writes `backups/app-<timestamp>.db` and keeps the seven most
recent files.

## Restore a backup

1. Choose a backup: `ls -t backups/app-*.db | head -1`.
2. Stop the API so no writes occur: `docker compose stop api`.
3. Copy the backup over the live database inside the volume:

   ```bash
   docker compose run --rm --no-deps api sh -c \
     "rm -f /data/app.db-wal /data/app.db-shm && cp /backups/<file> /data/app.db"
   ```

4. Start it again: `docker compose start api`.
5. Verify: `curl -s http://localhost:8080/api/ready` returns ready, then
   check restored data, e.g.
   `curl -s http://localhost:8080/api/batches/<batch_id>` for a batch known to
   be in the backup, or count rows with the SQLite command above.
