import json
import re
import urllib.parse
import urllib.request

PLZ_RE = re.compile(r"^\d{5}$")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
TIMEOUT = 8


def resolve_plz_de(plz: str):
    """Loest eine deutsche Postleitzahl zu einem Ortsnamen auf.
    Nutzt die freie zippopotam.us-API (kein API-Key noetig).
    Gibt den Ortsnamen zurueck oder None, wenn nichts gefunden wurde."""
    if not PLZ_RE.match(plz):
        return None
    url = f"https://api.zippopotam.us/de/{plz}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    places = data.get("places") or []
    if not places:
        return None
    return places[0].get("place name")


def local_news_feed_url(place: str) -> str:
    """Google-News-Stichwortsuche nach dem Ortsnamen. Mehrteilige Ortsnamen
    werden mit Bindestrich statt Leerzeichen verbunden (z.B. 'Bad-Mergentheim')
    - das behandelt Google erkennbar als eine zusammengehoerige Ortsangabe statt
    als zwei unabhaengige Suchbegriffe und liefert dadurch treffsicherere
    Ergebnisse, gerade bei Orten mit generischen Namensbestandteilen wie 'Bad'."""
    query = urllib.parse.quote(place.replace(" ", "-"))
    return f"https://news.google.com/rss/search?q={query}&hl=de&gl=DE&ceid=DE:de"

