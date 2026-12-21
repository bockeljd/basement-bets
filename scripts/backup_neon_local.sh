#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/opt/libpq/bin:/opt/homebrew/bin:/Users/basementbrain/.npm-global/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
export VERCEL_ORG_ID="${VERCEL_ORG_ID:-team_fIZxPg6nhO9WiWvb1f4Wo9oB}"
export VERCEL_PROJECT_ID="${VERCEL_PROJECT_ID:-prj_GrIEBX34ZM0jbK6IwnqpfB3jGm6I}"

REPO_DIR="/Users/basementbrain/Basement Bets"
BACKUP_DIR="${HOME}/Library/Application Support/Basement Bets/backups"
PG_DUMP_BIN=""
for candidate in \
  "/opt/homebrew/opt/libpq/bin/pg_dump" \
  "/opt/homebrew/opt/postgresql@18/bin/pg_dump" \
  "/opt/homebrew/bin/pg_dump"; do
  if [[ -x "$candidate" ]]; then
    PG_DUMP_BIN="$candidate"
    break
  fi
done

if [[ -z "$PG_DUMP_BIN" ]]; then
  echo "[backup] ERROR: pg_dump not found" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"

TMP_ENV="$(mktemp /tmp/bb_backup_env.XXXXXX)"
STAMP="$(date +%Y%m%d_%H%M%S)"
TMP_DUMP="${BACKUP_DIR}/neon_backup_${STAMP}.dump.tmp"
FINAL_DUMP="${BACKUP_DIR}/neon_backup_${STAMP}.dump"

cleanup() {
  rm -f "$TMP_ENV" "$TMP_DUMP"
}
trap cleanup EXIT

cd "$REPO_DIR"
vercel env pull "$TMP_ENV" --environment=production --yes >/dev/null

# Extract DATABASE_URL without printing credentials or sourcing arbitrary lines
DB_URL="$(
  /usr/bin/python3 - "$TMP_ENV" <<'PY'
import sys
path = sys.argv[1]
val = ""
with open(path, "r", encoding="utf-8") as fh:
    for line in fh:
        s = line.strip()
        if s.startswith("DATABASE_URL="):
            raw = s.split("=", 1)[1].strip()
            if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
                raw = raw[1:-1]
            val = raw
            break
if not val:
    sys.exit(2)
print(val, end="")
PY
)"
rm -f "$TMP_ENV"

if [[ -z "$DB_URL" ]]; then
  echo "[backup] ERROR: DATABASE_URL missing from pulled production env" >&2
  exit 1
fi

# Dump core relational & model history (excluding massive transient telemetry tables)
"$PG_DUMP_BIN" \
  --format=custom \
  --compress=9 \
  --no-owner \
  --no-privileges \
  --exclude-table-data=odds_snapshots \
  --exclude-table-data=action_game_enrichment \
  --exclude-table-data=api_cache \
  --file="$TMP_DUMP" \
  "$DB_URL"

unset DB_URL
mv "$TMP_DUMP" "$FINAL_DUMP"

# Retain 8 weeks (56 days) of weekly local backups
find "$BACKUP_DIR" -maxdepth 1 -name 'neon_backup_*.dump' -type f -mtime +56 -delete

SIZE_BYTES="$(stat -f%z "$FINAL_DUMP")"
echo "[backup] OK: $(basename "$FINAL_DUMP") (${SIZE_BYTES} bytes)"
