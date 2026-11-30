#!/usr/bin/env bash
# Online SQLite backup with retention of the seven most recent files.
#
# Runs the copy inside the api container against the live database file, using
# SQLite's online backup API: it takes a consistent snapshot while the system
# is serving traffic (WAL keeps readers and the backup independent).
# The api service mounts ./backups at /backups, so the files land on the host.
set -euo pipefail

cd "$(dirname "$0")/.."   # q3_deploy/

KEEP=7
STAMP=$(date +%Y%m%dT%H%M%S)

mkdir -p backups

docker compose exec -T api python - "$STAMP" "$KEEP" <<'PY'
import glob
import os
import sqlite3
import sys

stamp = sys.argv[1]
keep = int(sys.argv[2])

db_path = os.environ.get("DATABASE_PATH", "/data/app.db")
target = f"/backups/app-{stamp}.db"

source = sqlite3.connect(db_path)
destination = sqlite3.connect(target)
with destination:
    source.backup(destination)
destination.close()
source.close()

existing = sorted(glob.glob("/backups/app-*.db"))
for old in existing[:-keep]:
    os.remove(old)

remaining = sorted(glob.glob("/backups/app-*.db"))
print(f"backup written: {target}")
print(f"backups kept ({len(remaining)}):")
for path in remaining:
    print(f"  {path}")
PY
