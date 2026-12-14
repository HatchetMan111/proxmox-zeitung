#!/usr/bin/env bash
# ============================================================
#  Zeitungs-LXC Update
#  Spielt die aktuelle App-Version in einen bereits bestehenden
#  Zeitungs-Container ein (Feeds/Ausgaben bleiben erhalten).
#  Ausfuehren auf der Proxmox-Host-Shell:
#    bash update-newspaper-lxc.sh
#
#  GENERIERT aus templates/ + payload/ - nicht direkt editieren,
#  sondern aendern und `python3 tools/build-scripts.py` laufen lassen.
# ============================================================
set -euo pipefail

if [ ! -t 0 ]; then
  if (exec </dev/tty) 2>/dev/null; then
    exec </dev/tty
  else
    echo "WARNUNG: Kein Terminal fuer Eingaben gefunden." >&2
  fi
fi

if [ -t 1 ]; then
  C_OK=$'\033[0;32m'; C_WARN=$'\033[1;33m'; C_ERR=$'\033[0;31m'
  C_INFO=$'\033[0;36m'; C_RESET=$'\033[0m'
else
  C_OK=""; C_WARN=""; C_ERR=""; C_INFO=""; C_RESET=""
fi
info() { printf '%s==>%s %s\n' "$C_INFO" "$C_RESET" "$*"; }
ok()   { printf '%s OK %s %s\n' "$C_OK" "$C_RESET" "$*"; }
warn() { printf '%s WARNUNG:%s %s\n' "$C_WARN" "$C_RESET" "$*" >&2; }
die()  { printf '%s FEHLER:%s %s\n' "$C_ERR" "$C_RESET" "$*" >&2; exit 1; }

if ! command -v pct >/dev/null 2>&1; then
  die "Dieses Skript muss auf einem Proxmox VE Host ausgefuehrt werden (Befehl 'pct' nicht gefunden)."
fi
if [ "$(id -u)" -ne 0 ]; then
  die "Bitte als root ausfuehren."
fi

trim() {
  local v="$1"
  v="${v#"${v%%[![:space:]]*}"}"
  v="${v%"${v##*[![:space:]]}"}"
  printf '%s' "$v"
}

echo "=== Zeitungs-LXC Update ==="
echo ""
read -rp "Container-ID der bestehenden Zeitung: " CTID || true
CTID=$(trim "${CTID:-}")
[ -n "$CTID" ] || die "Container-ID erforderlich (Beispiel: 'pct list' zeigt alle Container)."
[[ $CTID =~ ^[0-9]+$ ]] || die "Container-ID '$CTID' ist keine Zahl."
pct status "$CTID" >/dev/null 2>&1 || die "Container $CTID wurde nicht gefunden ('pct list' zeigt alle Container)."

STATUS=$(pct status "$CTID" | awk '{print $2}')
if [ "$STATUS" != "running" ]; then
  warn "Container $CTID läuft nicht (Status: $STATUS) - starte ihn für das Update..."
  pct start "$CTID" || die "Container $CTID konnte nicht gestartet werden."
fi

info "Prüfe, ob Container $CTID der Zeitungs-Container ist..."
pct exec "$CTID" -- test -f /opt/zeitung/app/main.py \
  || die "Container $CTID enthält keine Zeitungs-App (/opt/zeitung/app/main.py fehlt) - Update abgebrochen, es wurde nichts verändert."
pct exec "$CTID" -- test -x /opt/zeitung/venv/bin/pip \
  || die "Im Container $CTID fehlt die Python-Umgebung (/opt/zeitung/venv) - Installation defekt? Siehe 'pct enter $CTID'."
pct exec "$CTID" -- systemctl cat zeitung-web.service >/dev/null 2>&1 \
  || warn "Einheit zeitung-web.service nicht gefunden - der Dienst wird mit diesem Update neu eingerichtet."

STAGE=$(mktemp -d)
cleanup() { [ -n "${STAGE:-}" ] && rm -rf "$STAGE"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

exec 9>"/run/lock/proxmox-zeitung-update-${CTID}.lock"
flock -n 9 || die "Ein Update für Container $CTID läuft bereits (Lock /run/lock/proxmox-zeitung-update-${CTID}.lock)."

info "Baue Aktualisierungspaket..."
mkdir -p "$STAGE/app/templates" "$STAGE/app/static" "$STAGE/systemd"

@@APP_BLOCK@@
@@SYSTEMD_AND_UPDATE_BLOCK@@

tar czf "$STAGE/zeitung-update.tar.gz" -C "$STAGE" app systemd update-in-container.sh

info "Übertrage aktualisierte Dateien in Container $CTID..."
pct push "$CTID" "$STAGE/zeitung-update.tar.gz" /root/zeitung-update.tar.gz \
  || die "Übertragung nach Container $CTID fehlgeschlagen. Es wurde nichts verändert; erneut versuchen."

info "Spiele Update im Container ein (Backup, Abhängigkeiten, Healthcheck, Rollback bei Fehlern)..."
# shellcheck disable=SC2016 # $d soll im Container expandieren
pct exec "$CTID" -- bash -c 'd=$(mktemp -d); trap "rm -rf $d" EXIT; tar xzf /root/zeitung-update.tar.gz -C "$d"; bash "$d/update-in-container.sh" "$d"' \
  || die "Update im Container fehlgeschlagen - Details oben. Das eingespielte Backup liegt unter /opt/zeitung/backups/ im Container; der alte Stand wurde nach Möglichkeit wiederhergestellt."

IP=$(pct exec "$CTID" -- hostname -I 2>/dev/null | awk '{for(i=1;i<=NF;i++) if ($i ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/) {print $i; exit}}') || true

echo ""
echo "================================================"
ok "Update eingespielt und Web-Dienst neu gestartet."
echo " Container-ID : $CTID"
echo " Verwaltung   : http://${IP:-<IP-des-Containers>}:8080"
echo " Feeds, Datenbank und bisherige Ausgaben blieben erhalten,"
echo " ein Backup des vorherigen Stands liegt im Container unter /opt/zeitung/backups/."
echo "================================================"
