import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "zeitung.db"


def get_conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _column_exists(conn, table, column):
    cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
    return column in cols


def init_db():
    conn = get_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS feeds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL,
            name TEXT,
            category TEXT DEFAULT 'Allgemein',
            enabled INTEGER DEFAULT 1,
            added_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS read_articles (
            edition_date TEXT NOT NULL,
            slug TEXT NOT NULL,
            read_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (edition_date, slug)
        )
        """
    )
    # Migration fuer bestehende Installationen ohne die priority-Spalte.
    if not _column_exists(conn, "feeds", "priority"):
        conn.execute("ALTER TABLE feeds ADD COLUMN priority INTEGER DEFAULT 1")
    conn.commit()
    conn.close()


def list_feeds():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM feeds ORDER BY category, name").fetchall()
    conn.close()
    return rows


def feed_exists(url):
    conn = get_conn()
    row = conn.execute("SELECT 1 FROM feeds WHERE url = ?", (url,)).fetchone()
    conn.close()
    return row is not None


def add_feed(url, name, category, priority=1):
    conn = get_conn()
    conn.execute(
        "INSERT OR IGNORE INTO feeds (url, name, category, priority) VALUES (?, ?, ?, ?)",
        (url, name or None, category or "Allgemein", priority),
    )
    conn.commit()
    conn.close()


def feeds_by_category(category):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM feeds WHERE category = ?", (category,)).fetchall()
    conn.close()
    return rows


def update_feed_url(feed_id, new_url):
    """Aendert die URL eines bestehenden Feeds (z.B. um alte gespeicherte
    Google-News-Lokal-URLs auf ein neues Abfrageformat zu migrieren)."""
    conn = get_conn()
    try:
        conn.execute("UPDATE feeds SET url = ? WHERE id = ?", (new_url, feed_id))
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        # neue URL kollidiert mit einem bereits vorhandenen Feed (UNIQUE) -
        # dann lieber den Duplikat-Eintrag entfernen als einen Fehler werfen.
        conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
        conn.commit()
        return False
    finally:
        conn.close()


def toggle_feed(feed_id):
    conn = get_conn()
    conn.execute("UPDATE feeds SET enabled = 1 - enabled WHERE id = ?", (feed_id,))
    conn.commit()
    conn.close()


def delete_feed(feed_id):
    conn = get_conn()
    conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
    conn.commit()
    conn.close()


def set_priority(feed_id, priority):
    conn = get_conn()
    conn.execute("UPDATE feeds SET priority = ? WHERE id = ?", (priority, feed_id))
    conn.commit()
    conn.close()


def enabled_feeds():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM feeds WHERE enabled = 1").fetchall()
    conn.close()
    return rows


def distinct_categories():
    conn = get_conn()
    rows = conn.execute("SELECT DISTINCT category FROM feeds ORDER BY category").fetchall()
    conn.close()
    return [r["category"] for r in rows]


def mark_read(edition_date, slug):
    conn = get_conn()
    conn.execute(
        "INSERT OR IGNORE INTO read_articles (edition_date, slug) VALUES (?, ?)",
        (edition_date, slug),
    )
    conn.commit()
    conn.close()


def get_read_slugs(edition_date):
    conn = get_conn()
    rows = conn.execute(
        "SELECT slug FROM read_articles WHERE edition_date = ?", (edition_date,)
    ).fetchall()
    conn.close()
    return [r["slug"] for r in rows]


def get_setting(key, default=None):
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_conn()
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()
    conn.close()
