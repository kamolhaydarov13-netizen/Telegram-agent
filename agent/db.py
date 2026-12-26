"""SQLite baza: kanallar, postlar, hisobotlar, sozlamalar."""
import json
import sqlite3
import threading
from contextlib import contextmanager

from .config import DB_PATH

_lock = threading.RLock()
_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_conn.row_factory = sqlite3.Row
_conn.execute("PRAGMA journal_mode=WAL")
_conn.execute("PRAGMA foreign_keys=ON")

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    id INTEGER PRIMARY KEY,              -- Telegram kanal ID (-100 siz)
    username TEXT,
    title TEXT,
    about TEXT,
    is_private INTEGER DEFAULT 0,
    invite_link TEXT,
    participants INTEGER,
    last_msg_id INTEGER DEFAULT 0,
    total_posts INTEGER DEFAULT 0,
    added_at TEXT DEFAULT (datetime('now')),
    synced_at TEXT,
    active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS posts (
    channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
    msg_id INTEGER NOT NULL,
    date TEXT,
    text TEXT,
    views INTEGER,
    forwards INTEGER,
    replies INTEGER,
    reactions INTEGER,
    reactions_detail TEXT,
    media_type TEXT,
    media_file TEXT,
    media_size INTEGER,
    grouped_id INTEGER,
    fwd_from TEXT,
    links TEXT,
    hashtags TEXT,
    ai_category TEXT,
    ai_summary TEXT,
    ai_sentiment TEXT,
    exported INTEGER DEFAULT 0,
    PRIMARY KEY (channel_id, msg_id)
);
CREATE INDEX IF NOT EXISTS ix_posts_date ON posts(channel_id, date);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER,                  -- NULL = umumiy hisobot
    created_at TEXT DEFAULT (datetime('now')),
    content TEXT
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""
_conn.executescript(SCHEMA)
_conn.commit()


@contextmanager
def tx():
    with _lock:
        try:
            yield _conn
            _conn.commit()
        except Exception:
            _conn.rollback()
            raise


def rows(sql: str, params=()) -> list[dict]:
    with _lock:
        return [dict(r) for r in _conn.execute(sql, params).fetchall()]


def row(sql: str, params=()) -> dict | None:
    with _lock:
        r = _conn.execute(sql, params).fetchone()
        return dict(r) if r else None


def execute(sql: str, params=()) -> int:
    with tx() as c:
        return c.execute(sql, params).rowcount


def kv_get(k: str, default=None):
    r = row("SELECT v FROM kv WHERE k=?", (k,))
    return json.loads(r["v"]) if r else default


def kv_set(k: str, v) -> None:
    execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))


# ---------- kanallar ----------
def upsert_channel(ch: dict) -> None:
    with tx() as c:
        c.execute(
            """INSERT INTO channels(id, username, title, about, is_private, invite_link, participants, active)
               VALUES(:id, :username, :title, :about, :is_private, :invite_link, :participants, 1)
               ON CONFLICT(id) DO UPDATE SET username=excluded.username, title=excluded.title,
                 about=excluded.about, is_private=excluded.is_private,
                 invite_link=COALESCE(excluded.invite_link, channels.invite_link),
                 participants=excluded.participants, active=1""",
            ch,
        )


def channels(active_only: bool = True) -> list[dict]:
    q = "SELECT * FROM channels" + (" WHERE active=1" if active_only else "") + " ORDER BY title COLLATE NOCASE"
    return rows(q)


def channel(cid: int) -> dict | None:
    return row("SELECT * FROM channels WHERE id=?", (cid,))


def find_channel(key: str) -> dict | None:
    """ID, @username yoki nom bo'yicha qidiradi."""
    key = key.strip().lstrip("@")
    if key.lstrip("-").isdigit():
        n = int(key)
        if str(n).startswith("-100"):
            n = int(str(n)[4:])
        return channel(n)
    return row(
        "SELECT * FROM channels WHERE lower(username)=lower(?) OR title LIKE ? ORDER BY active DESC LIMIT 1",
        (key, f"%{key}%"),
    )


def delete_channel(cid: int) -> None:
    execute("DELETE FROM channels WHERE id=?", (cid,))


# ---------- postlar ----------
POST_COLS = [
    "channel_id", "msg_id", "date", "text", "views", "forwards", "replies", "reactions",
    "reactions_detail", "media_type", "media_file", "media_size", "grouped_id", "fwd_from", "links", "hashtags",
]


def save_posts(items: list[dict]) -> int:
    if not items:
        return 0
    cols = ",".join(POST_COLS)
    ph = ",".join(":" + c for c in POST_COLS)
    # media_file/media_size: qayta yangilashda yuklab olingan fayl yo'qolmasin
    upd = ",".join(
        f"{c}=COALESCE(excluded.{c}, posts.{c})" if c in ("media_file", "media_size") else f"{c}=excluded.{c}"
        for c in POST_COLS[2:]
    )
    with tx() as c:
        c.executemany(
            f"INSERT INTO posts({cols}) VALUES({ph}) ON CONFLICT(channel_id,msg_id) DO UPDATE SET {upd}, exported=0",
            items,
        )
    return len(items)


def finish_sync(cid: int, last_msg_id: int) -> None:
    execute(
        """UPDATE channels SET last_msg_id=MAX(last_msg_id, ?), synced_at=datetime('now'),
           total_posts=(SELECT COUNT(*) FROM posts WHERE channel_id=?) WHERE id=?""",
        (last_msg_id, cid, cid),
    )


def posts(cid: int | None = None, q: str = "", limit: int = 50, offset: int = 0, order: str = "date") -> list[dict]:
    where, params = [], []
    if cid:
        where.append("p.channel_id=?")
        params.append(cid)
    if q:
        where.append("(p.text LIKE ? OR p.ai_summary LIKE ? OR p.ai_category LIKE ? OR p.hashtags LIKE ?)")
        params += [f"%{q}%"] * 4
    order_sql = {"views": "p.views DESC", "reactions": "p.reactions DESC"}.get(order, "p.date DESC")
    sql = (
        "SELECT p.*, c.title AS channel_title, c.username AS channel_username, c.is_private "
        "FROM posts p JOIN channels c ON c.id=p.channel_id"
        + (" WHERE " + " AND ".join(where) if where else "")
        + f" ORDER BY {order_sql} LIMIT ? OFFSET ?"
    )
    return rows(sql, params + [limit, offset])


def count_posts(cid: int | None = None, q: str = "") -> int:
    where, params = [], []
    if cid:
        where.append("channel_id=?")
        params.append(cid)
    if q:
        where.append("(text LIKE ? OR ai_summary LIKE ? OR ai_category LIKE ? OR hashtags LIKE ?)")
        params += [f"%{q}%"] * 4
    return row("SELECT COUNT(*) AS n FROM posts" + (" WHERE " + " AND ".join(where) if where else ""), params)["n"]


def posts_without_ai(limit: int = 200) -> list[dict]:
    return rows(
        "SELECT channel_id, msg_id, text, media_type FROM posts WHERE ai_category IS NULL "
        "AND (length(trim(coalesce(text,'')))>0) ORDER BY date DESC LIMIT ?",
        (limit,),
    )


def set_ai(items: list[dict]) -> None:
    with tx() as c:
        c.executemany(
            "UPDATE posts SET ai_category=:category, ai_summary=:summary, ai_sentiment=:sentiment, exported=0 "
            "WHERE channel_id=:channel_id AND msg_id=:msg_id",
            items,
        )


def channel_stats(cid: int) -> dict:
    s = row(
        """SELECT COUNT(*) AS posts, MIN(date) AS first_date, MAX(date) AS last_date,
                  COALESCE(SUM(views),0) AS total_views, CAST(COALESCE(AVG(views),0) AS INT) AS avg_views,
                  COALESCE(SUM(forwards),0) AS total_forwards, COALESCE(SUM(reactions),0) AS total_reactions,
                  SUM(media_type IS NOT NULL) AS with_media,
                  SUM(media_type='photo') AS photos, SUM(media_type='video') AS videos,
                  SUM(media_type='document') AS documents
           FROM posts WHERE channel_id=?""",
        (cid,),
    )
    s["categories"] = rows(
        "SELECT ai_category AS name, COUNT(*) AS n FROM posts WHERE channel_id=? AND ai_category IS NOT NULL "
        "GROUP BY ai_category ORDER BY n DESC LIMIT 10",
        (cid,),
    )
    s["by_month"] = rows(
        "SELECT substr(date,1,7) AS month, COUNT(*) AS n, COALESCE(SUM(views),0) AS views FROM posts "
        "WHERE channel_id=? GROUP BY month ORDER BY month DESC LIMIT 12",
        (cid,),
    )
    return s


def global_stats() -> dict:
    return row(
        """SELECT (SELECT COUNT(*) FROM channels WHERE active=1) AS channels,
                  (SELECT COUNT(*) FROM posts) AS posts,
                  (SELECT COUNT(*) FROM posts WHERE media_file IS NOT NULL) AS media_files,
                  (SELECT COUNT(*) FROM posts WHERE ai_category IS NOT NULL) AS ai_done,
                  (SELECT COUNT(*) FROM posts WHERE exported=0) AS not_exported,
                  (SELECT COUNT(*) FROM reports) AS reports"""
    )


def save_report(cid: int | None, content: str) -> int:
    with tx() as c:
        return c.execute("INSERT INTO reports(channel_id, content) VALUES(?,?)", (cid, content)).lastrowid


def reports(limit: int = 30) -> list[dict]:
    return rows(
        "SELECT r.*, c.title AS channel_title FROM reports r LEFT JOIN channels c ON c.id=r.channel_id "
        "ORDER BY r.id DESC LIMIT ?",
        (limit,),
    )


def post_link(p: dict) -> str:
    uname = p.get("channel_username") or (channel(p["channel_id"]) or {}).get("username")
    if uname:
        return f"https://t.me/{uname}/{p['msg_id']}"
    return f"https://t.me/c/{p['channel_id']}/{p['msg_id']}"
