#!/bin/sh
# Idempotent seed (creates demo user/briefs only if the DB is empty),
# then start the app.
set -e
python -m app.seed || echo "seed skipped/failed (continuing)"
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
