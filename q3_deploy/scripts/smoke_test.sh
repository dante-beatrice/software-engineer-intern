#!/usr/bin/env bash
# Drives one batch end-to-end through nginx:
# upload -> OCR -> stage 1 -> stage 2 -> export -> delivery.
# Run from q3_deploy/ after `docker compose up --build`.
set -euo pipefail

cd "$(dirname "$0")/.."   # q3_deploy/

BASE=${BASE:-http://localhost:8080}
CSV=${CSV:-../data/account_applications.csv}

# The host may expose python as `python` (Windows/Git Bash) or `python3`.
# Test that the interpreter actually runs: Windows ships a `python3` stub
# that only opens the Store.
PY=${PYTHON:-python3}
if ! "$PY" -c 'import sys' >/dev/null 2>&1; then
  PY=python
fi

json_get() {
  "$PY" -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"
}

show() {
  "$PY" -c 'import json,sys; print(json.dumps(json.load(sys.stdin), indent=2))'
}

step() { printf '\n== %s ==\n' "$*"; }

step "1/6 upload ${CSV}"
upload=$(curl -fsS -F "file=@${CSV}" "$BASE/api/batches")
batch_id=$(printf '%s' "$upload" | json_get batch_id)
printf '%s' "$upload" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print("batch={} accepted={} rejected={}".format(d["batch_id"], d["accepted_count"], d["rejected_count"]))'

step "2/6 start OCR (returns without waiting)"
curl -fsS -X POST "$BASE/api/batches/$batch_id/process" | show

step "3/6 wait for OCR to finish"
deadline=$((SECONDS + 300))
while :; do
  batch=$(curl -fsS "$BASE/api/batches/$batch_id")
  pending=$(printf '%s' "$batch" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["counts"]["pending"])')
  [ "$pending" -eq 0 ] && break
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "OCR did not finish within 300 s (pending=${pending})"
    exit 1
  fi
  sleep 2
done
printf '%s' "$batch" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print("batch status: {}".format(d["status"])); print("counts:", json.dumps(d["counts"], sort_keys=True))'

step "4/6 approve one OCR'd case through both stages"
case_id=$(curl -fsS "$BASE/api/batches/$batch_id/cases?status=ocr_done&page_size=1" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["items"][0]["id"])')
curl -fsS -X POST "$BASE/api/cases/$case_id/review" -H 'Content-Type: application/json' -d '{"stage": 1, "decision": "approve"}' | show
curl -fsS -X POST "$BASE/api/cases/$case_id/review" -H 'Content-Type: application/json' -d '{"stage": 2, "decision": "approve"}' | show

step "5/6 export the approved cases and deliver"
out=$(mktemp)
code=$(curl -sS -o "$out" -w '%{http_code}' -X POST "$BASE/api/batches/$batch_id/export")
if [ "$code" = "502" ]; then
  export_id=$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["export_id"])' "$out")
  echo "delivery failed; retrying export ${export_id} with its original idempotency key"
  code=$(curl -sS -o "$out" -w '%{http_code}' -X POST "$BASE/api/exports/$export_id/deliver")
fi
if [ "$code" != "200" ]; then
  cat "$out"
  echo "export failed with HTTP ${code}"
  rm -f "$out"
  exit 1
fi
"$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); print("delivered {} case(s) as {} (key={})".format(d["case_count"], d["filename"], d["idempotency_key"]))' "$out"
"$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); print("receipt:", json.dumps(d["receipt"], indent=2))' "$out"
rm -f "$out"

step "6/6 final batch state"
curl -fsS "$BASE/api/batches/$batch_id" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print("status: {}".format(d["status"])); print("counts:", json.dumps(d["counts"], sort_keys=True)); print("rejected rows: {}".format(d["rejected_count"]))'
