#!/usr/bin/env bash
# ============================================================
#  Zeitungs-LXC Installer fuer Proxmox VE
#  Erstellt einen LXC-Container, der aus RSS-Feeds automatisch
#  eine taegliche "Zeitung" (Web-App + PDF) generiert.
#  Ausfuehren auf der Proxmox-Host-Shell:
#    bash install-newspaper-lxc.sh
#
#  GENERIERT aus templates/ + payload/ - nicht direkt editieren,
#  sondern aendern und `python3 tools/build-scripts.py` laufen lassen.
# ============================================================
set -euo pipefail

# Eingaben immer vom Terminal lesen (nicht aus einer Pipe wie `curl | bash`)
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

STAGE=$(mktemp -d)
cleanup() { [ -n "${STAGE:-}" ] && rm -rf "$STAGE"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

exec 9>/run/lock/proxmox-zeitung-install.lock
flock -n 9 || die "Ein anderes Install-Skript läuft bereits (Lock /run/lock/proxmox-zeitung-install.lock)."

trim() {
  local v="$1"
  v="${v#"${v%%[![:space:]]*}"}"
  v="${v%"${v##*[![:space:]]}"}"
  printf '%s' "$v"
}

prompt_input() {
  local __var="$1" __default="$2" __prompt="$3" __value=""
  read -rp "$__prompt [$__default]: " __value || true
  __value=$(trim "$__value")
  printf -v "$__var" '%s' "${__value:-$__default}"
}

echo "=== Zeitungs-LXC Installer ==="
echo ""

DEFAULT_CTID=$(pvesh get /cluster/nextid)
prompt_input CTID "$DEFAULT_CTID" "Container-ID"
prompt_input CT_HOSTNAME "zeitung" "Hostname"
prompt_input STORAGE "local-lvm" "Storage fuer Root-Disk"
prompt_input BRIDGE "vmbr0" "Netzwerk-Bridge"
prompt_input RAM 2048 "RAM in MB"
prompt_input CORES 2 "CPU-Kerne"
prompt_input DISK 8 "Festplatte in GB"

# ---- Eingabevalidierung (vor jedem Download/Anlegen) ----
[[ $CTID =~ ^[0-9]+$ ]] || die "Container-ID '$CTID' ist keine Zahl."
{ [ "$CTID" -ge 100 ] && [ "$CTID" -le 999999999 ]; } || die "Container-ID muss zwischen 100 und 999999999 liegen."
if ! [[ $RAM =~ ^[0-9]+$ ]] || [ "$RAM" -lt 128 ] || [ "$RAM" -gt 1048576 ]; then die "RAM muss eine Zahl zwischen 128 und 1048576 MB sein."; fi
if ! [[ $CORES =~ ^[0-9]+$ ]] || [ "$CORES" -lt 1 ] || [ "$CORES" -gt 256 ]; then die "CPU-Kerne muss eine Zahl zwischen 1 und 256 sein."; fi
if ! [[ $DISK =~ ^[0-9]+$ ]] || [ "$DISK" -lt 4 ] || [ "$DISK" -gt 4096 ]; then die "Festplatte muss eine Zahl zwischen 4 und 4096 GB sein (Anwendung braucht mind. 4 GB)."; fi
[[ $CT_HOSTNAME =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$ ]] || die "Ungültiger Hostname '$CT_HOSTNAME' (nur Buchstaben/Ziffern/Bindestrich, max. 63 Zeichen)."
[[ $STORAGE =~ ^[A-Za-z0-9_.-]+$ ]] || die "Ungültiger Storage-Name '$STORAGE'."
[[ $BRIDGE =~ ^[A-Za-z0-9_.-]+$ ]] || die "Ungültiger Bridge-Name '$BRIDGE'."
pvesm status 2>/dev/null | awk -v s="$STORAGE" 'NR>1 && $1==s {found=1} END {exit !found}' || die "Storage '$STORAGE' existiert nicht. Verfügbare Storages: 'pvesm status'"
ip link show "$BRIDGE" >/dev/null 2>&1 || die "Netzwerk-Bridge '$BRIDGE' existiert auf diesem Host nicht."

CREATE_CT=1
if pct status "$CTID" >/dev/null 2>&1; then
  warn "Container $CTID existiert bereits — Erstellung wird übersprungen, die App wird (erneut) installiert."
  read -rp "Trotzdem in Container $CTID installieren? [j/N]: " CONFIRM || true
  case "$(trim "${CONFIRM:-}")" in
    j|J|y|Y) CREATE_CT=0 ;;
    *) die "Abgebrochen, weil Container $CTID bereits existiert. Andere CTID wählen oder Container vorher löschen (pct destroy $CTID)." ;;
  esac
fi

echo ""
info "Zusammenfassung: CT $CTID ($CT_HOSTNAME), $RAM MB RAM, $CORES Cores, ${DISK} GB auf $STORAGE, Bridge $BRIDGE"
prompt_input CONTINUE j "Fortfahren? (j/n)"
case "$CONTINUE" in j|J|y|Y) ;; *) die "Abgebrochen." ;; esac

# ---- Template: Storage mit Template-Inhalt suchen, Debian 12/13, Host-Architektur ----
ARCH=$(dpkg --print-architecture 2>/dev/null || uname -m)
case "$ARCH" in x86_64) ARCH=amd64 ;; aarch64|arm64) ARCH=arm64 ;; esac
TEMPLATE_STORAGE=$(pvesm status --content vztmpl 2>/dev/null | awk 'NR>1 && $1!="" {print $1; exit}')
[ -n "$TEMPLATE_STORAGE" ] || die "Kein Storage mit Template-Inhalt (vztmpl) gefunden. Mit 'pvesm status --content vztmpl' prüfen."

info "Aktualisiere Vorlagenliste..."
pveam update >/dev/null 2>&1 || warn "pveam update fehlgeschlagen (Netzwerk?) - versuche es mit der vorhandenen Vorlagenliste."
TEMPLATE=$(pveam available --section system 2>/dev/null | grep -oE "debian-1[0-9][^ ]*_${ARCH}\\.tar\\.(zst|xz|gz)" | sort -V | tail -n1 || true)
[ -n "$TEMPLATE" ] || die "Kein Debian-Template für Architektur $ARCH gefunden. Bitte manuell prüfen mit: pveam available --section system"
if ! pveam list "$TEMPLATE_STORAGE" 2>/dev/null | grep -qF "$TEMPLATE"; then
  info "Lade Vorlage $TEMPLATE auf Storage $TEMPLATE_STORAGE herunter..."
  pveam download "$TEMPLATE_STORAGE" "$TEMPLATE" || die "Template-Download fehlgeschlagen (Netzwerk/Storage voll?). Erneut versuchen oder 'pveam download $TEMPLATE_STORAGE $TEMPLATE' manuell ausführen."
fi

if [ "$CREATE_CT" = 1 ]; then
  # Race-Schutz: ID könnte seit dem Prompt vergeben worden sein
  if pct status "$CTID" >/dev/null 2>&1; then
    die "Container-ID $CTID wurde inzwischen vergeben. Skript erneut starten und eine freie ID wählen."
  fi
  info "Erstelle Container $CTID ($CT_HOSTNAME)..."
  pct create "$CTID" "${TEMPLATE_STORAGE}:vztmpl/$TEMPLATE" \
    --hostname "$CT_HOSTNAME" \
    --cores "$CORES" \
    --memory "$RAM" \
    --swap 512 \
    --rootfs "${STORAGE}:${DISK}" \
    --net0 "name=eth0,bridge=${BRIDGE},ip=dhcp" \
    --unprivileged 1 \
    --onboot 1 || die "pct create fehlgeschlagen (Storage '$STORAGE' ohne Container-Speicher? Bridge '$BRIDGE'?). Details oben, dann Skript erneut starten."
  ok "Container $CTID erstellt."
else
  info "Container $CTID wird wiederverwendet (Resume)."
fi

if [ "$(pct status "$CTID" | awk '{print $2}')" != "running" ]; then
  info "Starte Container $CTID..."
  pct start "$CTID" || die "Container $CTID konnte nicht gestartet werden."
fi

info "Warte auf Netzwerk und systemd im Container (bis 2 Min)..."
IP=""
READY=""
for _ in $(seq 1 60); do
  if pct exec "$CTID" -- test -e /run/systemd/system >/dev/null 2>&1; then
    READY=1
  fi
  CANDIDATE_IP=$(pct exec "$CTID" -- hostname -I 2>/dev/null | awk '{for(i=1;i<=NF;i++) if ($i ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/) {print $i; exit}}') || true
  if [ -n "$CANDIDATE_IP" ]; then IP="$CANDIDATE_IP"; fi
  [ -n "$READY" ] && [ -n "$IP" ] && break
  sleep 2
done
if [ -z "$READY" ]; then
  warn "systemd meldet sich im Container nicht — Installation wird trotzdem versucht (pct exec braucht laufendes systemd)."
fi
if [ -z "$IP" ]; then
  warn "Keine IP ermittelt (DHCP langsam?). Die Installation läuft weiter; die Adresse findest du später mit: pct exec $CTID -- hostname -I"
fi

info "Baue Anwendungspaket..."
mkdir -p "$STAGE/app/templates" "$STAGE/app/static" "$STAGE/systemd"

@@APP_BLOCK@@
@@SYSTEMD_AND_CONTAINER_BLOCK@@

tar czf "$STAGE/zeitung-src.tar.gz" -C "$STAGE" app systemd container-install.sh

info "Übertrage Dateien in den Container..."
pct push "$CTID" "$STAGE/zeitung-src.tar.gz" /root/zeitung-src.tar.gz \
  || die "pct push nach Container $CTID fehlgeschlagen. Läuft der Container? 'pct status $CTID' prüfen, dann Skript erneut starten (Resume)."

info "Installiere Anwendung im Container (dauert einige Minuten)..."
pct exec "$CTID" -- bash -c "mkdir -p /opt/zeitung && tar xzf /root/zeitung-src.tar.gz -C /opt/zeitung && bash /opt/zeitung/container-install.sh" \
  || die "Container-Installation fehlgeschlagen. Der Container $CTID existiert weiter; Skript erneut starten um fortzusetzen (Resume), Details: pct enter $CTID und 'journalctl -x' im Container."

IP=$(pct exec "$CTID" -- hostname -I 2>/dev/null | awk '{for(i=1;i<=NF;i++) if ($i ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/) {print $i; exit}}') || true

echo ""
echo "================================================"
ok "Fertig!"
echo " Container-ID : $CTID ($CT_HOSTNAME)"
echo " Ressourcen   : $RAM MB RAM, $CORES Cores, ${DISK} GB auf $STORAGE"
echo " Verwaltung   : http://${IP:-<IP-des-Containers>}:8080"
echo ""
echo " Nächste Schritte:"
echo "  1. URL oben im Browser öffnen, RSS-Feeds eintragen/anhaken."
echo "  2. 'Zeitung jetzt erstellen' klicken - danach täglich 05:30 Uhr automatisch."
echo "  3. Updates: 'bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/HatchetMan111/proxmox-zeitung/main/update-newspaper-lxc.sh)\"'"
echo "  Konsole im Container: pct enter $CTID   |   Logs: pct exec $CTID -- journalctl -u zeitung-web -n 50"
echo "  Hinweis: Web-Oberfläche ohne Authentifizierung - nur im eigenen LAN nutzen, nicht ins Internet exponieren."
echo "================================================"
