import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("SONGBOX_DB", Path(__file__).parent / "songdiary.db"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    display_name TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS invites (
    code TEXT PRIMARY KEY,
    created_by INTEGER REFERENCES users(id) ON DELETE CASCADE,
    used_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT DEFAULT (datetime('now')),
    used_at TEXT
);

CREATE TABLE IF NOT EXISTS songs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    itunes_id TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    artist TEXT NOT NULL,
    album TEXT,
    artwork_url TEXT,
    preview_url TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    rating REAL,
    review TEXT,
    listened_on TEXT NOT NULL,
    is_relisten INTEGER NOT NULL DEFAULT 0,
    tags TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS lists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS list_items (
    list_id INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
    song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    PRIMARY KEY (list_id, song_id)
);

CREATE TABLE IF NOT EXISTS discussion_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    parent_id INTEGER REFERENCES discussion_posts(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_logs_user ON logs(user_id);
CREATE INDEX IF NOT EXISTS idx_logs_listened_on ON logs(listened_on DESC);
CREATE INDEX IF NOT EXISTS idx_logs_song ON logs(song_id);
CREATE INDEX IF NOT EXISTS idx_lists_user ON lists(user_id);
CREATE INDEX IF NOT EXISTS idx_disc_song ON discussion_posts(song_id);
CREATE INDEX IF NOT EXISTS idx_disc_parent ON discussion_posts(parent_id);
CREATE INDEX IF NOT EXISTS idx_disc_user ON discussion_posts(user_id);
"""


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


SONG_META_COLUMNS = [
    ("composer", "TEXT"),
    ("raag", "TEXT"),
    ("tala", "TEXT"),
    ("bpm", "INTEGER"),
]


def init_db():
    """
    Creates tables. If upgrading from the pre-auth schema (no users table), the
    user-scoped tables (logs, lists, list_items, discussion_posts) are dropped
    and recreated so they can be rebuilt with a user_id column. The songs
    catalog is preserved. Also idempotently adds composer/raag/tala/bpm columns
    to songs for existing databases.
    """
    with get_conn() as conn:
        has_users = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if not has_users:
            for t in ("list_items", "lists", "logs", "discussion_posts"):
                conn.execute(f"DROP TABLE IF EXISTS {t}")
        conn.executescript(SCHEMA)
        existing = {r[1] for r in conn.execute("PRAGMA table_info(songs)").fetchall()}
        for name, col_type in SONG_META_COLUMNS:
            if name not in existing:
                conn.execute(f"ALTER TABLE songs ADD COLUMN {name} {col_type}")

        existing_dp = {r[1] for r in conn.execute("PRAGMA table_info(discussion_posts)").fetchall()}
        if "author_name" not in existing_dp:
            conn.execute("ALTER TABLE discussion_posts ADD COLUMN author_name TEXT")

        conn.execute(
            "INSERT OR IGNORE INTO users (username, password_hash, display_name) VALUES (?, ?, ?)",
            ("_guest", "!unusable", "Guest"),
        )


def upsert_song(itunes_id, title, artist, album, artwork_url, preview_url):
    with get_conn() as conn:
        cur = conn.execute(
            "SELECT id FROM songs WHERE itunes_id = ?", (itunes_id,)
        )
        row = cur.fetchone()
        if row:
            return row["id"]
        cur = conn.execute(
            """INSERT INTO songs (itunes_id, title, artist, album, artwork_url, preview_url)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (itunes_id, title, artist, album, artwork_url, preview_url),
        )
        return cur.lastrowid
