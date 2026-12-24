#!/usr/bin/env bash
set -euo pipefail
BASE="${APP_DIR:-/opt/enterprise_ai_assistant}"
BDIR="$BASE/backups"
mkdir -p "$BDIR"
STAMP=$(date +%Y%m%d_%H%M%S)
TMP="$BDIR/.tmp_$STAMP"
mkdir -p "$TMP"
trap 'rm -rf "$TMP"' EXIT
python3 -c "import sqlite3, sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" "$BASE/data/gateway.db" "$TMP/gateway.db"
cp -a "$BASE/data/kb_v1" "$TMP/kb_v1"
[ -d "$BASE/data/kb_v2" ] && cp -a "$BASE/data/kb_v2" "$TMP/kb_v2" || true
OUT="$BDIR/hxl_backup_${STAMP}.tar.gz"
tar -czf "$OUT" -C "$TMP" .
find "$BDIR" -maxdepth 1 -name "hxl_backup_*.tar.gz" -mtime +14 -delete
echo "BACKUP_OK $OUT $(du -h "$OUT" | cut -f1)"
