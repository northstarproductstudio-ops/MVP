#!/usr/bin/env bash
# Bring up a self-contained local stack: Postgres 16 with every migration applied,
# representative data, and a .env that needs no Supabase project and no real keys.
#
#   ./scripts/local_stack.sh up      # create or restart the database and seed it
#   ./scripts/local_stack.sh start   # just start an existing one
#   ./scripts/local_stack.sh stop
#   ./scripts/local_stack.sh psql
#
# Storage and the LLM are Supabase/OpenRouter in production and are NOT available here, so
# importing a file and running a plan will not work. Everything that reads the database --
# Tables, Links, Masters, Imports, Review, Exports -- works fully.
set -euo pipefail
# macOS: without this the postmaster goes multithreaded during startup and refuses to boot.
export LC_ALL=C LANG=C
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PGBIN="${PGBIN:-/opt/homebrew/opt/postgresql@16/bin}"
DATA="${LOCAL_PGDATA:-$HOME/Desktop/App/DP2/.localdb}"
PORT="${LOCAL_PGPORT:-55500}"
DB=fmcg
URL="postgresql://postgres@127.0.0.1:$PORT/$DB"
export PGHOST=127.0.0.1 PGPORT=$PORT PGUSER=postgres PGDATABASE=$DB
PY="$ROOT/.venv/bin/python"

running() { "$PGBIN/pg_ctl" -D "$DATA" status >/dev/null 2>&1; }

start() {
  running || "$PGBIN/pg_ctl" -D "$DATA" -o "-h 127.0.0.1 -p $PORT" -l "$DATA/server.log" -w start >/dev/null
  echo "postgres up on $PORT"
}

case "${1:-up}" in
  stop)  running && "$PGBIN/pg_ctl" -D "$DATA" -m fast stop >/dev/null && echo "stopped" || echo "not running"; exit 0 ;;
  start) start; exit 0 ;;
  psql)  start; exec "$PGBIN/psql" "$URL" ;;
  token) start; exec "$PY" "$ROOT/scripts/dev_token.py" 11111111-1111-1111-1111-111111111111 ;;
esac

if [ -d "$DATA" ]; then
  read -r -p "Replace the existing local database at $DATA? [y/N] " ans
  [ "${ans:-n}" = "y" ] || { start; exit 0; }
  running && "$PGBIN/pg_ctl" -D "$DATA" -m immediate stop >/dev/null 2>&1 || true
  rm -rf "$DATA"
fi

echo "== creating the database =="
"$PGBIN/initdb" -D "$DATA" -U postgres -A trust -E UTF8 --locale=C >/dev/null
start
"$PGBIN/createdb" "$DB"

echo "== local .env (no Supabase project, no real keys) =="
# Placeholders are enough for the services to start; only Storage and the LLM need the
# real thing, and neither is reachable locally anyway.
cat > "$ROOT/.env" <<ENV
APP_ENV=local
DATABASE_URL_SESSION=$URL
DATABASE_URL_POOLED=$URL
SUPABASE_URL=http://localhost:54321
SUPABASE_SERVICE_ROLE_KEY=local-not-a-real-key
SUPABASE_JWT_SECRET=local-dev-only-jwt-secret-not-used-anywhere-else-0001
SUPABASE_ANON_KEY=local-not-a-real-key
STORAGE_BUCKET=fmcg-data
OPENROUTER_API_KEY=local-not-a-real-key
LLM_MODEL=z-ai/glm-4.6
JOB_TOKEN=local-job-token
CORS_ORIGINS=http://localhost:5173,http://localhost:5174,http://localhost:5175
TMP_DIR=/tmp/fmcg
ENV

echo "== migrations 0001-0007, then the sample workspace, then 0008-0012 =="
# The sample data is written in the pre-0008 shape on purpose: loading it first and then
# migrating is what exercises the backfill, so the dimensional tables come out populated.
for f in "$ROOT"/migrations/000[1-7]_*.sql; do
  "$PGBIN/psql" -q -v ON_ERROR_STOP=1 "$URL" -f "$f" >/dev/null 2>&1
  "$PGBIN/psql" -q -v ON_ERROR_STOP=1 "$URL" -c "INSERT INTO meta.schema_migration (file_name) VALUES ('$(basename "$f")')" >/dev/null
done
"$PGBIN/psql" -q -v ON_ERROR_STOP=1 "$URL" -f "$ROOT/scripts/local_sample.sql" >/dev/null
( cd "$ROOT" && "$PY" scripts/migrate.py )
( cd "$ROOT" && "$PY" scripts/seed.py global )

echo
echo "== what is in there =="
"$PGBIN/psql" -q "$URL" -c "\\copy (SELECT 'channel' t, count(*) n FROM core.channel UNION ALL SELECT 'city', count(*) FROM core.city UNION ALL SELECT 'product', count(*) FROM core.product UNION ALL SELECT 'listing', count(*) FROM core.listing UNION ALL SELECT 'sellin_line', count(*) FROM core.sellin_line UNION ALL SELECT 'po_line', count(*) FROM core.po_line UNION ALL SELECT 'market_daily', count(*) FROM core.market_daily ORDER BY 1) TO STDOUT WITH (FORMAT csv, HEADER)"

echo
echo "== a sign-in token for the local web app =="
TOKEN=$("$PY" "$ROOT/scripts/dev_token.py" 11111111-1111-1111-1111-111111111111)
cat > "$ROOT/web/.env" <<WEBENV
VITE_API_URL=http://localhost:8000
VITE_SUPABASE_URL=http://localhost:54321
VITE_SUPABASE_ANON_KEY=local-not-a-real-key
VITE_DEV_TOKEN=$TOKEN
VITE_WORKSPACE_NAME=The Select Aisle (local)
WEBENV
echo "web/.env written with a 12-hour dev token"

echo
echo "ready. start the two servers:"
echo "  cd $ROOT && .venv/bin/python -m uvicorn api.main:app --port 8000"
echo "  cd $ROOT/web && npm run dev"
