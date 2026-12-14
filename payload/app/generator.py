import html as html_module
import ipaddress
import json
import os
import re
import shutil
import socket
import urllib.parse
import urllib.request
from contextlib import contextmanager
from fcntl import flock, LOCK_EX, LOCK_NB, LOCK_UN
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import Path

import feedparser
import trafilatura
from jinja2 import Environment, FileSystemLoader
from trafilatura.settings import use_config

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "output"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# Trafilatura wartet standardmaessig bis zu 30s pro Artikel - bei vielen Feeds
# und ein paar langsamen/toten Seiten summiert sich das schnell auf mehrere
# Minuten. 12s reicht fuer normale Nachrichtenseiten und haelt die
# Gesamtgenerierung in einem vorhersehbaren Rahmen. Ausserdem ein normaler
# Browser-User-Agent statt trafilaturas Standard, da manche Seiten (u.a.
# Google-Redirects) erkennbare Bot-User-Agents mit leeren/degradierten
# Antworten abspeisen.
TRAFILATURA_CONFIG = use_config()
TRAFILATURA_CONFIG.set("DEFAULT", "DOWNLOAD_TIMEOUT", "12")
TRAFILATURA_CONFIG.set("DEFAULT", "USER_AGENTS", USER_AGENT)

PAPER_NAME = "LichtValleyZeitung"

WEEKDAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MONTHS_DE = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]

IMAGE_MAX_BYTES = 6 * 1024 * 1024
IMAGE_MAX_WIDTH = 1000
IMAGE_MIN_WIDTH = 200
IMAGE_MIN_HEIGHT = 150
IMAGE_TIMEOUT = 8
FEED_TIMEOUT = 15
FEED_MAX_BYTES = 5 * 1024 * 1024


def url_scheme_allowed(url):
    """Nur http/https mit Host sind als Feed-/Artikel-URL zulaessig."""
    try:
        parts = urllib.parse.urlparse(url or "")
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def url_is_public(url):
    """SSRF-Schutz: nur oeffentlich erreichbare Ziele fetchen.

    Blockiert Loopback/privat/link-local/reserviert. Per Env
    ZEITUNG_ALLOW_PRIVATE_FEEDS=1 (z. B. selbst gehostete Feeds im LAN)
    abschaltbar. Redirects auf private Ziele koennen Bibliotheken intern
    folgen - Restrisiko bei bösartigen Feed-Anbietern bleibt dokumentiert."""
    if not url_scheme_allowed(url):
        return False
    if os.environ.get("ZEITUNG_ALLOW_PRIVATE_FEEDS") == "1":
        return True
    host = urllib.parse.urlparse(url).hostname
    try:
        ip = ipaddress.ip_address(host)
        addrs = [ip]
    except ValueError:
        try:
            addrs = [ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)]
        except (socket.gaierror, UnicodeError):
            return False
    return bool(addrs) and all(
        not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified)
        for a in addrs
    )


@contextmanager
def generation_lock():
    """Exklusives flock: Timer,〈/generate〉 und manuelle Laeufe duerfen
    sich nicht gegenseitig Ausgabeverzeichnis/DB ueberschreiben."""
    lock_dir = BASE_DIR / "data"
    lock_dir.mkdir(parents=True, exist_ok=True)
    fh = open(lock_dir / "generate.lock", "w")
    try:
        try:
            flock(fh, LOCK_EX | LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        try:
            flock(fh, LOCK_UN)
        except OSError:
            pass
        fh.close()


def format_date_de(dt: datetime) -> str:
    return f"{WEEKDAYS_DE[dt.weekday()]}, {dt.day}. {MONTHS_DE[dt.month - 1]} {dt.year}"


UMLAUT_MAP = str.maketrans({
    "ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss",
})


def slugify(text: str, maxlen: int = 60) -> str:
    text = text.translate(UMLAUT_MAP)
    text = re.sub(r"[^\w\s-]", "", text.lower())
    text = re.sub(r"[\s_-]+", "-", text).strip("-")
    return text[:maxlen] or "artikel"


def strip_html(raw_html: str) -> str:
    """Grobe Fallback-Bereinigung, falls trafilatura ein kurzes Snippet nicht mag."""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_module.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


URL_RE = re.compile(r"https?://\S+")


def clean_paragraph(text: str) -> str:
    """Entfernt nackte Links aus Fliesstext (z.B. Bildquellen-URLs, die manche
    Feeds/Seiten als sichtbaren Text statt als Tag-Attribut liefern)."""
    text = URL_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def feed_summary_html(entry) -> str:
    if entry.get("content"):
        return entry["content"][0].get("value", "") or ""
    return entry.get("summary", "") or entry.get("description", "") or ""


def feed_image(entry):
    media = entry.get("media_content") or entry.get("media_thumbnail")
    if media and media[0].get("url"):
        return media[0]["url"]
    for link in entry.get("links", []):
        if str(link.get("type", "")).startswith("image/") and link.get("href"):
            return link["href"]
    return None


def fetch_candidates(feeds, max_per_feed=8, local_max_per_feed=None):
    """feeds: list of dicts with url/name/category.
    Gibt (candidates, feed_stats) zurueck - feed_stats erlaubt es, in der
    Verwaltung pro Feed zu zeigen, was beim letzten Lauf passiert ist.
    local_max_per_feed: falls gesetzt, gilt fuer Feeds der Rubrik 'Lokales'
    ein hoeheres Limit als fuer alle anderen (siehe 'Alle lokalen
    Schlagzeilen anzeigen' in der Verwaltung)."""
    candidates = []
    seen_links = set()
    feed_stats = []
    for feed in feeds:
        entries_found = 0
        error = None
        parsed = None
        try:
            if not url_is_public(feed["url"]):
                raise ValueError("Feed-URL blockiert (nicht http/https oder kein öffentliches Ziel)")
            req = urllib.request.Request(feed["url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=FEED_TIMEOUT) as resp:
                if not url_is_public(resp.geturl()):
                    raise ValueError("Feed-Redirect auf nicht-öffentliches Ziel blockiert")
                raw = resp.read(FEED_MAX_BYTES + 1)
            if len(raw) > FEED_MAX_BYTES:
                raise ValueError("Feed zu groß (>5 MB)")
            parsed = feedparser.parse(raw)
            entries_found = len(parsed.entries)
            if getattr(parsed, "bozo", False) and not parsed.entries:
                error = str(parsed.get("bozo_exception")) or "Feed konnte nicht gelesen werden"
        except Exception as e:
            error = str(e)

        stat = {
            "url": feed["url"],
            "entries": entries_found,
            "error": error,
            "taken": 0,
            "articles": 0,
            "candidates": [],
        }
        feed_stats.append(stat)

        if parsed is None:
            if error:
                print(f"Feed nicht lesbar ({feed['url']}): {error}")
            continue
        if error:
            print(f"Feed liefert keine Einträge ({feed['url']}): {error}")

        is_local = feed.get("category") == "Lokales"
        limit = local_max_per_feed if (is_local and local_max_per_feed) else max_per_feed

        feed_title = feed.get("name") or getattr(parsed.feed, "title", "") or feed["url"]
        for entry in parsed.entries[:limit]:
            link = entry.get("link")
            if not link or link in seen_links:
                continue
            seen_links.add(link)
            stat["taken"] += 1
            candidates.append(
                {
                    "link": link,
                    "title": entry.get("title", "Ohne Titel"),
                    "category": feed.get("category") or "Allgemein",
                    "source": feed_title,
                    "publisher": (entry.get("source") or {}).get("title"),
                    "feed_url": feed["url"],
                    "published": entry.get("published", ""),
                    "priority": feed.get("priority") or 1,
                    "fallback_html": feed_summary_html(entry),
                    "fallback_image": feed_image(entry),
                }
            )
    print(f"{len(candidates)} Artikel-Kandidaten aus {len(feeds)} Feed(s) gefunden.")
    return candidates, feed_stats


def extract_article(candidate, min_chars=200):
    paragraphs = []
    image_url = candidate.get("fallback_image")
    title = candidate["title"]
    author = None
    full_text = False

    try:
        downloaded = trafilatura.fetch_url(candidate["link"], config=TRAFILATURA_CONFIG) if url_is_public(candidate["link"]) else None
    except Exception:
        downloaded = None

    if downloaded:
        try:
            result = trafilatura.extract(
                downloaded,
                output_format="json",
                with_metadata=True,
                include_images=True,
                favor_precision=True,
            )
        except Exception:
            result = None
        if result:
            try:
                data = json.loads(result)
            except (json.JSONDecodeError, TypeError):
                data = {}
            text = data.get("text") or ""
            if len(text) >= min_chars:
                paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
                title = data.get("title") or title
                author = data.get("author")
                image_url = data.get("image") or image_url
                full_text = True

    if not paragraphs and candidate.get("fallback_html"):
        # Volltext nicht erreichbar/blockiert (JS-Seite, Paywall, ...) - RSS-eigenen Text nutzen,
        # damit der Artikel trotzdem als Teaser mit Link zum Original erscheint.
        text = strip_html(candidate["fallback_html"])
        if len(text) > 40:
            paragraphs = [text]

    if not paragraphs and "news.google.com" in candidate["link"]:
        # Google News liefert strukturell weder Volltext (nur Redirect-Links,
        # die ohne JS oft ins Leere laufen) noch nutzbare Snippets im Feed
        # selbst. Damit lokale/Google-News-Feeds nicht komplett leer bleiben,
        # zumindest die Schlagzeile mit Link zur Quelle zeigen.
        source = candidate.get("publisher") or candidate.get("source") or "Google News"
        paragraphs = [
            f"Kurzmeldung von {source}. Der vollständige Artikel ist über "
            f"\"Original lesen\" oben erreichbar."
        ]

    if not paragraphs:
        return None, "Kein Text extrahierbar (Seite blockiert Zugriff oder liefert kein Snippet)"

    paragraphs = [clean_paragraph(p) for p in paragraphs]
    paragraphs = [p for p in paragraphs if len(p) >= 15]

    if not paragraphs:
        return None, "Nach Bereinigung kein Text übrig"

    excerpt = paragraphs[0][:220]
    clean = {k: v for k, v in candidate.items() if k not in ("fallback_html", "fallback_image")}
    article = {
        **clean,
        "title": title,
        "excerpt": excerpt,
        "paragraphs": paragraphs,
        "author": author,
        "image_url": image_url,
        "full_text": full_text,
    }
    return article, ("Volltext" if full_text else "Kurzmeldung")


def score_article(article):
    length_score = min(len(article.get("paragraphs", [])), 12)
    priority_score = (article.get("priority") or 1) * 6
    return length_score + priority_score


def download_image(url, out_dir, filename):
    """Laedt ein Bild lokal herunter und speichert es normalisiert als JPEG.
    Liefert einen relativen Pfad (z.B. 'images/artikel-1.jpg') oder None."""
    if not url:
        return None
    if not url_is_public(url):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=IMAGE_TIMEOUT) as resp:
            if not url_is_public(resp.geturl()):
                return None
            content_type = resp.headers.get("Content-Type", "")
            if not content_type.startswith("image/"):
                return None
            raw = resp.read(IMAGE_MAX_BYTES + 1)
            if len(raw) > IMAGE_MAX_BYTES:
                return None
    except Exception:
        return None

    try:
        from PIL import Image

        Image.MAX_IMAGE_PIXELS = 25_000_000
        img = Image.open(BytesIO(raw))
        img.load()

        if img.width < IMAGE_MIN_WIDTH or img.height < IMAGE_MIN_HEIGHT:
            # Zu klein, um ein echtes Artikelfoto zu sein - meist Logo/Icon.
            return None

        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            # Transparenz sauber auf weiss compositen statt sie beim
            # RGB-Konvertieren wegzuwerfen (sonst werden durchsichtige
            # Bereiche schwarz statt weiss).
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")

        if img.width > IMAGE_MAX_WIDTH:
            ratio = IMAGE_MAX_WIDTH / float(img.width)
            img = img.resize((IMAGE_MAX_WIDTH, max(1, int(img.height * ratio))))
        images_dir = out_dir / "images"
        images_dir.mkdir(exist_ok=True)
        rel_path = f"images/{filename}.jpg"
        img.save(images_dir / f"{filename}.jpg", "JPEG", quality=82)
        return rel_path
    except Exception:
        return None


DUPLICATE_TITLE_THRESHOLD = 0.72


def title_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


def deduplicate_articles(articles, threshold=DUPLICATE_TITLE_THRESHOLD):
    """Entfernt Artikel, deren Titel einem bereits behaltenen Artikel sehr
    aehnlich ist - typischerweise dieselbe dpa/Agentur-Meldung, die ueber
    mehrere Feeds gleichzeitig hereinkommt. Bei einem Duplikat gewinnt der
    hoeher bewertete (Prioritaet/Textlaenge), der Rest wird verworfen."""
    kept = []
    dropped = 0
    for a in sorted(articles, key=score_article, reverse=True):
        is_dup = any(title_similarity(a["title"], k["title"]) >= threshold for k in kept)
        if is_dup:
            dropped += 1
            continue
        kept.append(a)
    if dropped:
        print(f"{dropped} Duplikat(e) anhand aehnlicher Titel entfernt.")
    return kept


def cleanup_old_editions(retention_days=30):
    """Loescht archivierte Ausgaben (inkl. Bilder/PDF), die aelter als
    retention_days sind, damit der Speicher nicht unbegrenzt waechst."""
    if not OUTPUT_DIR.exists():
        return 0
    cutoff = datetime.now().date() - timedelta(days=retention_days)
    removed = 0
    for p in OUTPUT_DIR.iterdir():
        if not p.is_dir() or p.name == "latest":
            continue
        try:
            folder_date = datetime.strptime(p.name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if folder_date < cutoff:
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
    if removed:
        print(f"{removed} alte Ausgabe(n) aelter als {retention_days} Tage aufgeraeumt.")
    return removed


def category_sort_key(cat, order):
    """order: Liste von Rubriknamen in gewuenschter Reihenfolge (Drag&Drop in der
    Verwaltung). Rubriken darin kommen zuerst in dieser Reihenfolge, unbekannte
    Rubriken folgen alphabetisch, 'Allgemein' steht am Ende, sofern nicht explizit
    einsortiert."""
    if cat in order:
        return (0, order.index(cat), "")
    if cat == "Allgemein":
        return (2, 0, "")
    return (1, 0, cat.lower())


def build_edition(
    feeds,
    category_order=None,
    per_category_cap=6,
    max_articles=40,
    max_candidates=80,
    local_unlimited=False,
):
    category_order = category_order or []

    # "Alle lokalen Schlagzeilen anzeigen": Lokal-Feeds werden viel tiefer
    # ausgelesen und in der finalen Ausgabe nicht auf die uebliche
    # Rubrik-Obergrenze gedeckelt.
    local_max_per_feed = 40 if local_unlimited else None
    if local_unlimited:
        max_candidates = max(max_candidates, 140)
        max_articles = max(max_articles, 60)

    candidates, feed_stats = fetch_candidates(feeds, local_max_per_feed=local_max_per_feed)
    candidates = candidates[:max_candidates]
    stats_by_url = {s["url"]: s for s in feed_stats}

    def _process(c):
        article, reason = extract_article(c)
        return c, article, reason

    results = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for c, article, reason in pool.map(_process, candidates):
            results.append((c, article, reason))
            s = stats_by_url.get(c.get("feed_url"))
            if s is not None:
                status = "full" if (article and article.get("full_text")) else ("headline" if article else "rejected")
                s["candidates"].append({"title": c["title"], "link": c["link"], "status": status, "reason": reason})

    extracted = [article for _, article, _ in results if article]
    print(f"{len(extracted)} von {len(candidates)} Kandidaten als Artikel übernommen.")

    for s in feed_stats:
        s["articles"] = sum(1 for cand in s["candidates"] if cand["status"] in ("full", "headline"))

    if not extracted:
        print("Keine Artikel verwertbar - keine Ausgabe erstellt.")
        return {"date": None, "article_count": 0, "section_count": 0, "feed_stats": feed_stats}

    extracted = deduplicate_articles(extracted)

    # Aufmacher: aus der laut Rubrik-Reihenfolge zuerst stehenden Rubrik (mit
    # Artikeln), dort der bestbewertete. So fuehrt "Technik zuerst" auch
    # wirklich zu einer Technik-Schlagzeile, statt dass eine andere Rubrik per
    # Prioritaet/Textlaenge querschiesst. Ohne gesetzte Reihenfolge (oder wenn
    # keine der geordneten Rubriken Artikel hat): der global bestbewertete
    # Artikel, wie bisher.
    extracted.sort(key=score_article, reverse=True)
    best_per_category = {}
    for a in extracted:
        best_per_category.setdefault(a["category"], a)

    lead = None
    for cat in category_order:
        if cat in best_per_category:
            lead = best_per_category[cat]
            break
    if lead is None:
        lead = extracted[0]

    # Nach Rubrik gruppieren (jede Rubrik bekommt spaeter ihre eigene(n) Seite(n)),
    # pro Rubrik gedeckelt, damit keine einzelne Rubrik die ganze Ausgabe dominiert.
    # "Lokales" bekommt bei aktiviertem local_unlimited eine deutlich hoehere
    # Obergrenze, damit tatsaechlich (fast) alle gefundenen Schlagzeilen erscheinen.
    by_category = OrderedDict()
    for a in extracted:
        by_category.setdefault(a["category"], []).append(a)

    capped = []
    for cat, arts in by_category.items():
        cap = 30 if (local_unlimited and cat == "Lokales") else per_category_cap
        capped.extend(arts[:cap])
    if len(capped) > max_articles:
        if local_unlimited:
            # "Alle lokalen Schlagzeilen anzeigen" darf nicht durch die
            # allgemeine Obergrenze wieder zunichte gemacht werden - Lokales
            # bleibt komplett erhalten, nur die uebrigen Rubriken werden gekappt.
            protected = [a for a in capped if a["category"] == "Lokales"]
            rest = [a for a in capped if a["category"] != "Lokales"]
            rest.sort(key=score_article, reverse=True)
            budget = max(0, max_articles - len(protected))
            capped = protected + rest[:budget]
        else:
            capped.sort(key=score_article, reverse=True)
            capped = capped[:max_articles]

    # Finale Rubrik-Gruppen (nach gespeicherter Reihenfolge, sonst alphabetisch,
    # "Allgemein" ans Ende) und finale Artikel-Reihenfolge fuer Blaettern/Vor-Zurueck.
    categories_sorted = sorted(
        {a["category"] for a in capped},
        key=lambda c: category_sort_key(c, category_order),
    )
    sections_all = []
    for cat in categories_sorted:
        arts = sorted([a for a in capped if a["category"] == cat], key=score_article, reverse=True)
        sections_all.append((cat, arts))

    articles = [a for _, arts in sections_all for a in arts]

    for i, a in enumerate(articles):
        a["slug"] = f"artikel-{i + 1}-{slugify(a['title'])}"

    # Rubrik-Sektionen ohne den bereits auf der Titelseite gezeigten Aufmacher,
    # leere Rubriken (nur Aufmacher) werden uebersprungen.
    sections = []
    for cat, arts in sections_all:
        rest = [a for a in arts if a["slug"] != lead["slug"]]
        if rest:
            sections.append((cat, rest))

    now = datetime.now()
    date_display = format_date_de(now)
    time_display = now.strftime("%H:%M")
    edition_date = now.strftime("%Y-%m-%d")
    out_dir = OUTPUT_DIR / edition_date
    out_dir.mkdir(parents=True, exist_ok=True)

    # Sprungmarken fuer die Rubrik-Navigation: jede Rubrik zeigt auf ihren
    # ersten (wichtigsten) Artikel - von dort aus fuehrt Weiterwischen durch
    # die restlichen Artikel dieser Rubrik.
    rubric_nav = [(cat, arts[0]["slug"] + ".html") for cat, arts in sections_all]

    # Bilder parallel herunterladen und lokal ablegen.
    def _fetch_image(a):
        a["image"] = download_image(a.get("image_url"), out_dir, a["slug"])
        a.pop("image_url", None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_fetch_image, articles))

    front_html = env.get_template("front_page.html").render(
        paper_name=PAPER_NAME,
        date_display=date_display,
        time_display=time_display,
        edition_date=edition_date,
        lead=lead,
        sections=sections,
        rubric_nav=rubric_nav,
    )
    (out_dir / "index.html").write_text(front_html, encoding="utf-8")

    art_tpl = env.get_template("article.html")
    total = len(articles)
    for i, a in enumerate(articles):
        prev_link = articles[i - 1]["slug"] + ".html" if i > 0 else "index.html"
        next_link = articles[i + 1]["slug"] + ".html" if i < len(articles) - 1 else "index.html"
        html = art_tpl.render(
            paper_name=PAPER_NAME,
            a=a,
            prev_link=prev_link,
            next_link=next_link,
            date_display=date_display,
            time_display=time_display,
            edition_date=edition_date,
            page_num=i + 1,
            total_pages=total,
            rubric_nav=rubric_nav,
        )
        (out_dir / f"{a['slug']}.html").write_text(html, encoding="utf-8")

    print_html = env.get_template("print.html").render(
        paper_name=PAPER_NAME,
        date_display=date_display,
        time_display=time_display,
        lead=lead,
        sections=sections,
    )
    pdf_path = out_dir / "zeitung.pdf"
    try:
        from weasyprint import HTML

        HTML(string=print_html, base_url=str(out_dir)).write_pdf(str(pdf_path))
    except Exception as e:  # PDF ist ein Extra, Web-Ausgabe soll trotzdem funktionieren
        print(f"PDF-Erstellung fehlgeschlagen: {e}")

    latest_link = OUTPUT_DIR / "latest"
    tmp_link = OUTPUT_DIR / f".latest.tmp.{os.getpid()}"
    tmp_link.unlink(missing_ok=True)
    tmp_link.symlink_to(out_dir.name)
    os.replace(tmp_link, latest_link)

    return {
        "date": edition_date,
        "article_count": len(articles),
        "section_count": len(sections_all),
        "feed_stats": feed_stats,
    }
