import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import db
import generator

RETENTION_DEFAULT = 30


def get_category_order():
    raw = db.get_setting("category_order")
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []


def get_retention_days():
    raw = db.get_setting("retention_days")
    try:
        return max(1, int(raw)) if raw else RETENTION_DEFAULT
    except (TypeError, ValueError):
        return RETENTION_DEFAULT


def get_local_unlimited():
    return db.get_setting("local_unlimited") == "1"


if __name__ == "__main__":
    with generator.generation_lock() as acquired:
        if not acquired:
            print("Generierung läuft bereits (Timer/Web) - breche ab.")
            sys.exit(0)
        _main_locked()


def _main_locked():
    db.init_db()

    # Dieses Skript laeuft zweimal taeglich (Haupttermin + Wiederholung, siehe
    # zeitung-generate.timer). Ist die heutige Ausgabe schon da, nichts tun -
    # die Wiederholung greift nur, wenn der erste Versuch komplett fehlschlug.
    edition_date = datetime.now().strftime("%Y-%m-%d")
    today_index = generator.OUTPUT_DIR / edition_date / "index.html"
    if today_index.exists():
        print(f"Ausgabe vom {edition_date} existiert bereits - kein erneuter Versuch noetig.")
        sys.exit(0)

    feeds = [dict(f) for f in db.enabled_feeds()]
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
        print(f"Ausgabe {result['date']} erstellt mit {result['article_count']} Artikeln.")
    else:
        db.set_setting(
            "last_status",
            "Es konnte kein Artikel aus den aktiven Feeds geladen werden. "
            "Details je Feed siehst du unten in der Feed-Tabelle.",
        )
        print("Keine Artikel gefunden - keine Ausgabe erstellt.")
