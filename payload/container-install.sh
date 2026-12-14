#!/usr/bin/env bash
set -euo pipefail

echo "[1/5] Installiere Systempakete..."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  python3 python3-venv python3-pip python3-dev build-essential \
  libpango-1.0-0 libpangoft2-1.0-0 libpangocairo-1.0-0 libcairo2 \
  libgdk-pixbuf-2.0-0 libffi-dev shared-mime-info fonts-dejavu-core fonts-liberation2

echo "[2/5] Erstelle Python-Umgebung und Systembenutzer..."
if ! id zeitung >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /opt/zeitung --no-create-home \
    --shell /usr/sbin/nologin zeitung
fi
mkdir -p /opt/zeitung/data /opt/zeitung/output
python3 -m venv /opt/zeitung/venv
/opt/zeitung/venv/bin/pip install -r /opt/zeitung/app/requirements.txt

echo "[3/5] Rechte setzen..."
chown -R zeitung:zeitung /opt/zeitung/data /opt/zeitung/output
chmod 755 /opt/zeitung /opt/zeitung/app /opt/zeitung/venv

echo "[4/5] Richte systemd-Dienste ein..."
cp /opt/zeitung/systemd/zeitung-web.service /etc/systemd/system/
cp /opt/zeitung/systemd/zeitung-generate.service /etc/systemd/system/
cp /opt/zeitung/systemd/zeitung-generate.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now zeitung-web.service
systemctl enable --now zeitung-generate.timer

echo "[5/5] Warte auf Web-Dienst (Port 8080)..."
for _ in $(seq 1 30); do
  if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/', timeout=2)" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
if ! systemctl is-active --quiet zeitung-web.service; then
  echo "FEHLER: zeitung-web.service laeuft nicht. Details: journalctl -u zeitung-web -n 50" >&2
  exit 1
fi
if ! python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/', timeout=3)" >/dev/null 2>&1; then
  echo "FEHLER: Web-App antwortet nicht auf Port 8080. Details: journalctl -u zeitung-web -n 50" >&2
  exit 1
fi

echo "[5/5] Fertig."
IP=$(hostname -I | awk '{print $1}')
echo ""
echo "Zeitungs-Verwaltung erreichbar unter: http://$IP:8080"
echo "Dort RSS-Feeds eintragen/anhaken - die erste Ausgabe kannst du sofort"
echo "per Knopfdruck erstellen. Danach laeuft es taeglich um 05:30 Uhr automatisch."
echo "Hinweis: Die Web-Oberflaeche hat keine Authentifizierung - nur im eigenen LAN nutzen."
