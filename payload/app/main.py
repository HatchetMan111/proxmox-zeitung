import json
import re
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import catalog
import db
import generator
import local_news

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR.parent / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Zeitung")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

db.init_db()


def has_edition() -> bool:
    return (OUTPUT_DIR / "latest").exists()


def get_category_order():
    raw = db.get_setting("category_order")
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []


def ordered_categories():
    """Alle aktuell genutzten Rubriken, sortiert nach gespeicherter Reihenfolge
    (unbekannte/neue Rubriken werden ans Ende angehaengt)."""
    used = db.distinct_categories()
    order = get_category_order()
    known = [c for c in order if c in used]
    unknown = sorted(c for c in used if c not in order)
    return known + unknown


def get_feed_stats():
    raw = db.get_setting("feed_stats")
    if not raw:
        return {}
    try:
        stats_list = json.loads(raw)
        return {s["url"]: s for s in stats_list}
    except (json.JSONDecodeError, TypeError, KeyError):
        return {}


RETENTION_DEFAULT = 30


def get_retention_days():
    raw = db.get_setting("retention_days")
    try:
        return max(1, int(raw)) if raw else RETENTION_DEFAULT
    except (TypeError, ValueError):
        return RETENTION_DEFAULT


def get_local_unlimited():
    return db.get_setting("local_unlimited") == "1"


def list_editions():
    if not OUTPUT_DIR.exists():
        return []
    dates = [
        p.name for p in OUTPUT_DIR.iterdir()
        if p.is_dir() and p.name != "latest" and (p / "index.html").exists()
    ]
    return sorted(dates, reverse=True)


@app.get("/", response_class=HTMLResponse)
def admin(request: Request):
    feeds = db.list_feeds()
    last_status = db.get_setting("last_status")
    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "feeds": feeds,
            "last_status": last_status,
            "has_edition": has_edition(),
            "categories": ordered_categories(),
            "catalog": catalog.CURATED_FEEDS,
            "edition_count": len(list_editions()),
            "feed_stats": get_feed_stats(),
            "retention_days": get_retention_days(),
            "local_unlimited": get_local_unlimited(),
        },
    )


@app.post("/feeds/add")
def feeds_add(
    url: str = Form(...),
    name: str = Form(""),
    category: str = Form("Allgemein"),
    priority: int = Form(1),
):
    url = url.strip()
    if not generator.url_scheme_allowed(url):
        db.set_setting("last_status", "Feed nicht hinzugefügt: nur http(s)-URLs mit Host sind erlaubt.")
        return RedirectResponse("/", status_code=303)
    db.add_feed(url, name.strip(), category.strip() or "Allgemein", priority)
    return RedirectResponse("/", status_code=303)


@app.post("/feeds/bulk")
def feeds_bulk(feeds_text: str = Form(...)):
    added = 0
    for line in feeds_text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("|")]
        url = parts[0]
        if not url:
            continue
        name = parts[1] if len(parts) > 1 else ""
        category = parts[2] if len(parts) > 2 else "Allgemein"
        if not generator.url_scheme_allowed(url):
            continue
        try:
            priority = int(parts[3]) if len(parts) > 3 and parts[3] else 1
        except ValueError:
            priority = 1
        db.add_feed(url, name, category or "Allgemein", priority)
        added += 1
    db.set_setting("last_status", f"{added} Feed(s) importiert (ungültige URLs übersprungen).")
    return RedirectResponse("/", status_code=303)


@app.post("/feeds/catalog-add")
async def feeds_catalog_add(request: Request):
    form = await request.form()
    urls = form.getlist("urls")
    lookup = {url: (cat, name) for cat, items in catalog.CURATED_FEEDS.items() for name, url in items}
    added = 0
    for url in urls:
        cat, name = lookup.get(url, ("Allgemein", url))
        db.add_feed(url, name, cat, 1)
        added += 1
    db.set_setting("last_status", f"{added} Feed(s) aus dem Katalog hinzugefügt.")
    return RedirectResponse("/", status_code=303)


@app.post("/feeds/local")
def feeds_local(plz: str = Form(...)):
    plz = plz.strip()
    if not local_news.PLZ_RE.match(plz):
        db.set_setting("last_status", "Bitte eine gültige 5-stellige PLZ eingeben.")
        return RedirectResponse("/", status_code=303)

    place = local_news.resolve_plz_de(plz)
    if not place:
        db.set_setting(
            "last_status",
            f"PLZ {plz} konnte nicht aufgelöst werden (Dienst nicht erreichbar oder PLZ unbekannt).",
        )
        return RedirectResponse("/", status_code=303)

    url = local_news.local_news_feed_url(place)
    if db.feed_exists(url):
        db.set_setting("last_status", f"Für {place} (PLZ {plz}) ist bereits eine lokale Rubrik eingerichtet.")
        return RedirectResponse("/", status_code=303)

    db.add_feed(url, f"Lokal: {place} ({plz})", "Lokales", priority=2)
    db.set_setting("last_status", f"Lokale Rubrik für {place} (PLZ {plz}) eingerichtet.")
    return RedirectResponse("/", status_code=303)


@app.post("/feeds/local/repair")
def feeds_local_repair():
    """Aktualisiert bereits gespeicherte Lokal-Feed-URLs auf das aktuelle
    Abfrageformat (z.B. wenn sich local_news_feed_url() seit dem Einrichten
    des Feeds geaendert hat - ein App-Update allein aendert nichts an bereits
    in der Datenbank gespeicherten URLs)."""
    repaired = 0
    for f in db.feeds_by_category("Lokales"):
        if "news.google.com" not in f["url"]:
            continue
        m = re.search(r"\((\d{5})\)", f["name"] or "")
        if not m:
            continue
        place = local_news.resolve_plz_de(m.group(1))
        if not place:
            continue
        new_url = local_news.local_news_feed_url(place)
        if new_url != f["url"] and db.update_feed_url(f["id"], new_url):
            repaired += 1
    db.set_setting(
        "last_status",
        f"{repaired} lokale Feed-URL(s) auf das aktuelle Format aktualisiert."
        if repaired
        else "Alle lokalen Feed-URLs waren bereits aktuell.",
    )
    return RedirectResponse("/", status_code=303)


@app.post("/feeds/{feed_id}/toggle")
def feeds_toggle(feed_id: int):
    db.toggle_feed(feed_id)
    return RedirectResponse("/", status_code=303)


@app.post("/feeds/{feed_id}/delete")
def feeds_delete(feed_id: int):
    db.delete_feed(feed_id)
    return RedirectResponse("/", status_code=303)


@app.post("/feeds/{feed_id}/priority")
def feeds_priority(feed_id: int, priority: int = Form(...)):
    db.set_priority(feed_id, max(1, min(3, priority)))
    return RedirectResponse("/", status_code=303)


@app.post("/settings/category-order")
def save_category_order(order: str = Form("")):
    cats = [c.strip() for c in order.split(",") if c.strip()]
    db.set_setting("category_order", json.dumps(cats))
    db.set_setting("last_status", "Rubrik-Reihenfolge gespeichert.")
    return RedirectResponse("/", status_code=303)


@app.post("/settings/retention")
def save_retention(days: int = Form(...)):
    days = max(1, min(365, days))
    db.set_setting("retention_days", str(days))
    db.set_setting("last_status", f"Ausgaben werden künftig {days} Tage aufbewahrt.")
    return RedirectResponse("/", status_code=303)


@app.post("/settings/local-unlimited")
def save_local_unlimited(enabled: str = Form("")):
    db.set_setting("local_unlimited", "1" if enabled else "0")
    db.set_setting(
        "last_status",
        "Zeigt künftig alle lokalen Schlagzeilen." if enabled else "Lokale Rubrik wieder wie andere Rubriken begrenzt.",
    )
    return RedirectResponse("/", status_code=303)


@app.post("/generate")
def generate_now():
    with generator.generation_lock() as acquired:
        if not acquired:
            db.set_setting("last_status", "Eine Generierung läuft bereits - bitte kurz warten.")
            return RedirectResponse("/", status_code=303)
        return _generate_now_locked()


def _generate_now_locked():
    feeds = [dict(f) for f in db.enabled_feeds()]
    if not feeds:
        db.set_setting("last_status", "Keine aktiven Feeds - bitte zuerst einen Feed hinzufügen und anhaken.")
        return RedirectResponse("/", status_code=303)

    result = generator.build_edition(
        feeds, category_order=get_category_order(), local_unlimited=get_local_unlimited()
    )
    db.set_setting("feed_stats", json.dumps(result.get("feed_stats", [])))
    generator.cleanup_old_editions(get_retention_days())

    if result["article_count"] > 0:
        db.set_setting("last_run", result["date"])
        db.set_setting(
            "last_status",
            f"Ausgabe vom {result['date']} mit {result['article_count']} Artikel(n) "
            f"in {result['section_count']} Rubriken erstellt.",
        )
    else:
        db.set_setting(
            "last_status",
            "Es konnte kein Artikel aus den aktiven Feeds geladen werden. "
            "Details je Feed siehst du unten in der Feed-Tabelle.",
        )
    return RedirectResponse("/", status_code=303)


@app.get("/lesen")
def lesen():
    """Kurze, gut merkbare Lese-URL fürs Tablet - unabhängig von der Verwaltungsseite."""
    if not has_edition():
        return RedirectResponse("/", status_code=303)
    return RedirectResponse("/zeitung/latest/", status_code=307)


@app.get("/lesen.pdf")
def lesen_pdf():
    if not has_edition():
        return RedirectResponse("/", status_code=303)
    return RedirectResponse("/zeitung/latest/zeitung.pdf", status_code=307)


@app.get("/archiv", response_class=HTMLResponse)
def archiv(request: Request):
    dates = list_editions()
    return templates.TemplateResponse(request, "archiv.html", {"dates": dates})


@app.get("/read/{edition_date}")
def get_read(edition_date: str):
    return db.get_read_slugs(edition_date)


@app.post("/read/{edition_date}/{slug}")
def post_read(edition_date: str, slug: str):
    db.mark_read(edition_date, slug)
    return {"ok": True}


# Erst NACH den eigenen Routen mounten, damit /lesen und /archiv nicht vom
# StaticFiles-Mount verschluckt werden.
app.mount("/zeitung", StaticFiles(directory=str(OUTPUT_DIR), html=True), name="zeitung")
