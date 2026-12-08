#!/usr/bin/env bash
# Copy the local Flight Deck database to Neon (cloud backup).
# Usage: LOCAL_URL=postgresql://postgres:postgres@localhost:5432/flightdeck \
#        NEON_URL='postgresql://user:pass@ep-xxx.neon.tech/flightdeck?sslmode=require' ./scripts/backup_to_neon.sh
set -euo pipefail
: "${LOCAL_URL:?set LOCAL_URL}"; : "${NEON_URL:?set NEON_URL}"
pg_dump --no-owner --no-privileges --clean --if-exists "$LOCAL_URL" | psql "$NEON_URL" -v ON_ERROR_STOP=1 -q
echo "Backup to Neon complete."
