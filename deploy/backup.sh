#!/usr/bin/env bash
#
# Consistent copy of the Porygon SQLite index, OUTSIDE the data volume (so it does not count against its
# size). Uses the SQLite online backup API: safe while the crawler writes, the crawler is NOT stopped.
# Keeps the newest KEEP_DAYS copies and checks each copy with PRAGMA integrity_check.
#
#   deploy/backup.sh                      # BACKUP_DIR defaults to /var/backups/porygon
#   cron (daily, 05:30):  30 5 * * *  cd /opt/porygon && deploy/backup.sh >> /var/log/porygon-backup.log 2>&1
#
# A backup contains ALL indexed texts, also hidden or erased ones (see deploy/DEPLOY.md, "Hide and erase").
# The key file (keys/keys.json, hashes only) is not part of this copy: back it up separately and encrypted.
set -euo pipefail
cd "$(dirname "$0")/.."

BACKUP_DIR="${BACKUP_DIR:-/var/backups/porygon}"
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
chown 10001:10001 "$BACKUP_DIR" 2>/dev/null || true   # the container user must be able to write there

STAMP="$(date +%Y%m%d-%H%M%S)"
docker compose run --rm --no-deps -v "$BACKUP_DIR:/backup" crawler python -c "
import sqlite3, sys
src = sqlite3.connect('file:/data/porygon.db?mode=ro', uri=True)
dst = sqlite3.connect('/backup/porygon-$STAMP.db')
src.backup(dst)
res = dst.execute('PRAGMA integrity_check').fetchone()[0]
dst.close()
print('integrity_check:', res)
sys.exit(0 if res == 'ok' else 1)
"

# rotation: keep the newest KEEP_DAYS files
ls -1t "$BACKUP_DIR"/porygon-*.db | tail -n +"$((KEEP_DAYS + 1))" | while read -r f; do rm -f -- "$f"; done
echo "backup done: $BACKUP_DIR/porygon-$STAMP.db ($(du -h "$BACKUP_DIR/porygon-$STAMP.db" | cut -f1))"
