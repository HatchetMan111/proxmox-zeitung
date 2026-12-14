#!/usr/bin/env bash
# Laeuft IM Container (vom Update-Script per pct exec gestartet).
# Argument: Entpackverzeichnis mit app/, systemd/, update-in-container.sh
set -euo pipefail

SRC_DIR="${1:?Entpackverzeichnis fehlt}"
STAMP="$(date +%Y%m%d-%H%M%S)-$$"
BACKUP_DIR="/opt/zeitung/backups/update-${STAMP}"
CURRENT_APP="/opt/zeitung/app"
ROLLBACK_DONE=0

log() { echo "[update] $*"; }
warn() { echo "[update] WARNUNG: $*" >&2; }

rollback() {
  local rc=$?
  [ "$ROLLBACK_DONE" = 1 ] && exit "$rc"
  [ "$rc" = 0 ] && return 0
  ROLLBACK_DONE=1
  warn "Update fehlgeschlagen (Exit $rc) - stelle Backup $BACKUP_DIR wieder her..."
  set +e
  if [ -d "$BACKUP_DIR/app" ]; then
    rm -rf "$CURRENT_APP.failed"
    [ -d "$CURRENT_APP" ] && mv "$CURRENT_APP" "$CURRENT_APP.failed"
    mv "$BACKUP_DIR/app" "$CURRENT_APP"
  fi
  if [ -f "$BACKUP_DIR/zeitung.db" ]; then
    cp "$BACKUP_DIR/zeitung.db" /opt/zeitung/data/zeitung.db
  fi
  for unit in zeitung-web.service zeitung-generate.service zeitung-generate.timer; do
    [ -f "$BACKUP_DIR/systemd/$unit" ] && cp "$BACKUP_DIR/systemd/$unit" "/etc/systemd/system/$unit"
  done
  systemctl daemon-reload
  systemctl restart zeitung-web.service
  systemctl restart zeitung-generate.timer
  warn "Rollback abgeschlossen. Bitte Dienst prüfen: journalctl -u zeitung-web -n 50"
  set -e
  exit "$rc"
}
trap rollback EXIT

# Bestehende Container von vor der User-Haertung: Systembenutzer nachziehen.
if ! id zeitung >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /opt/zeitung --no-create-home \
    --shell /usr/sbin/nologin zeitung
fi
OWNER="zeitung:zeitung"

log "Sichere aktuellen Stand nach $BACKUP_DIR ..."
mkdir -p "$BACKUP_DIR/systemd" /opt/zeitung/backups
cp -a "$CURRENT_APP" "$BACKUP_DIR/app"
for unit in zeitung-web.service zeitung-generate.service zeitung-generate.timer; do
  [ -f "/etc/systemd/system/$unit" ] && cp "/etc/systemd/system/$unit" "$BACKUP_DIR/systemd/$unit"
done
if [ -f /opt/zeitung/data/zeitung.db ]; then
  python3 -c "
import sqlite3, sys
src = sqlite3.connect('/opt/zeitung/data/zeitung.db')
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)
dst.close(); src.close()
" "$BACKUP_DIR/zeitung.db"
fi
# Nur die letzten 5 Backups behalten
find /opt/zeitung/backups -mindepth 1 -maxdepth 1 -name 'update-*' -printf '%T@ %p\n' 2>/dev/null \
  | sort -rn | tail -n +6 | cut -d' ' -f2- | while IFS= read -r old; do
  rm -rf "$old"
done

log "Prüfe neue Dateien und installiere Abhängigkeiten (noch ohne Aktivierung)..."
test -f "$SRC_DIR/app/main.py"
test -f "$SRC_DIR/app/requirements.txt"
/opt/zeitung/venv/bin/python3 -m compileall -q "$SRC_DIR/app"
/opt/zeitung/venv/bin/pip install -r "$SRC_DIR/app/requirements.txt"

log "Aktiviere neue App-Version..."
rm -rf "${CURRENT_APP}.old.${STAMP}"
mv "$CURRENT_APP" "${CURRENT_APP}.old.${STAMP}"
mv "$SRC_DIR/app" "$CURRENT_APP"
chown -R "$OWNER" /opt/zeitung/data /opt/zeitung/output
chmod 755 "$CURRENT_APP"
# systemd-Dateien liegen im Staging-Verzeichnis neben app/:
cp "$SRC_DIR/systemd/zeitung-web.service" /etc/systemd/system/
cp "$SRC_DIR/systemd/zeitung-generate.service" /etc/systemd/system/
cp "$SRC_DIR/systemd/zeitung-generate.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now zeitung-generate.timer >/dev/null
systemctl restart zeitung-generate.timer
systemctl restart zeitung-web.service

log "Warte auf Web-Dienst (Port 8080)..."
HEALTHY=0
for _ in $(seq 1 30); do
  if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/', timeout=2)" >/dev/null 2>&1; then
    HEALTHY=1
    break
  fi
  sleep 2
done
if [ "$HEALTHY" != 1 ] || ! systemctl is-active --quiet zeitung-web.service; then
  echo "FEHLER: Web-Dienst antwortet nach dem Update nicht. Details: journalctl -u zeitung-web -n 50" >&2
  exit 1
fi

log "Aktualisiere gespeicherte Lokal-Feed-URLs (Repair)..."
python3 -c "import urllib.request; urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8080/feeds/local/repair', method='POST'), timeout=10)" \
  || warn "Repair-Aufruf fehlgeschlagen (nicht kritisch, Lokal-URLs ggf. manuell prüfen)."

rm -rf "${CURRENT_APP}.old.${STAMP}"
ROLLBACK_DONE=1
trap - EXIT
log "Update erfolgreich. Backup: $BACKUP_DIR"
