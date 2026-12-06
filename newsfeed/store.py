"""Archivio SQLite degli articoli scaricati.

Serve a due cose:
  1. accumulare articoli tra più esecuzioni nella stessa giornata (i feed molto attivi
     tengono solo gli ultimi ~30-50 item, quindi un solo download al giorno ne perde alcuni);
  2. datare con `first_seen` gli articoli il cui feed non riporta la data di pubblicazione.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Article

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    link       TEXT PRIMARY KEY,
    source     TEXT NOT NULL,
    outlet     TEXT NOT NULL,
    section    TEXT NOT NULL,
    title      TEXT NOT NULL,
    summary    TEXT NOT NULL DEFAULT '',
    published  TEXT,            -- ISO 8601 UTC, NULL se il feed non la fornisce
    first_seen TEXT NOT NULL,   -- ISO 8601 UTC, prima volta che l'abbiamo visto
    weight     REAL NOT NULL DEFAULT 1.0,
    paywall    INTEGER NOT NULL DEFAULT 0,
    image      TEXT,
    role       TEXT NOT NULL DEFAULT 'news',
    lang       TEXT NOT NULL DEFAULT '',
    access     TEXT NOT NULL DEFAULT 'free',
    content    TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS translations (
    src    TEXT NOT NULL,
    tgt    TEXT NOT NULL,
    text   TEXT NOT NULL,
    result TEXT NOT NULL,
    engine TEXT NOT NULL,
    created TEXT NOT NULL,
    PRIMARY KEY (src, tgt, text)
);
CREATE TABLE IF NOT EXISTS usage (
    month  TEXT NOT NULL,
    engine TEXT NOT NULL,
    chars  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (month, engine)
);
CREATE INDEX IF NOT EXISTS idx_articles_time ON articles (COALESCE(published, first_seen));
"""


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds") if dt else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class Store:
    def __init__(self, path: str | Path):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(articles)")}
        # database creati da versioni precedenti
        if "image" not in cols:
            self.conn.execute("ALTER TABLE articles ADD COLUMN image TEXT")
        if "role" not in cols:
            self.conn.execute("ALTER TABLE articles ADD COLUMN role TEXT NOT NULL DEFAULT 'news'")
        if "lang" not in cols:
            self.conn.execute("ALTER TABLE articles ADD COLUMN lang TEXT NOT NULL DEFAULT ''")
        if "access" not in cols:
            self.conn.execute("ALTER TABLE articles ADD COLUMN access TEXT NOT NULL DEFAULT 'free'")
        if "content" not in cols:
            self.conn.execute("ALTER TABLE articles ADD COLUMN content TEXT NOT NULL DEFAULT ''")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def upsert(self, articles: list[Article], now: datetime | None = None) -> int:
        """Inserisce o aggiorna articoli. Ritorna il numero di articoli nuovi."""
        now_s = _iso(now or datetime.now(timezone.utc))
        before = self.count()
        self.conn.executemany(
            """
            INSERT INTO articles (link, source, outlet, section, title, summary, published, first_seen, weight, paywall, image, role, lang, access, content)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(link) DO UPDATE SET
                title     = excluded.title,
                summary   = CASE WHEN excluded.summary <> '' THEN excluded.summary ELSE articles.summary END,
                published = COALESCE(articles.published, excluded.published),
                source    = excluded.source,
                outlet    = excluded.outlet,
                section   = excluded.section,
                weight    = excluded.weight,
                paywall   = excluded.paywall,
                image     = COALESCE(excluded.image, articles.image),
                role      = excluded.role,
                lang      = excluded.lang,
                access    = excluded.access,
                content   = CASE WHEN excluded.content <> '' THEN excluded.content ELSE articles.content END
            """,
            [
                (a.link, a.source, a.outlet, a.section, a.title, a.summary, _iso(a.published), now_s, a.weight, int(a.paywall), a.image, a.role, a.lang, a.access, a.content)
                for a in articles
            ],
        )
        self.conn.commit()
        return self.count() - before

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]

    def window(self, since: datetime) -> list[Article]:
        """Articoli pubblicati (o, se senza data, visti per la prima volta) dopo `since`."""
        rows = self.conn.execute(
            """
            SELECT source, outlet, section, title, link, summary, COALESCE(published, first_seen), weight, paywall, image, role, lang, access, content
            FROM articles WHERE COALESCE(published, first_seen) >= ?
            """,
            (_iso(since),),
        ).fetchall()
        return [
            Article(source=r[0], outlet=r[1], section=r[2], title=r[3], link=r[4], summary=r[5],
                    published=_dt(r[6]), weight=r[7], paywall=bool(r[8]), image=r[9], role=r[10], lang=r[11], access=r[12],
                    content=r[13])
            for r in rows
        ]

    def prune(self, retention_days: int, now: datetime | None = None) -> int:
        cutoff = _iso((now or datetime.now(timezone.utc)) - timedelta(days=retention_days))
        cur = self.conn.execute("DELETE FROM articles WHERE COALESCE(published, first_seen) < ?", (cutoff,))
        self.conn.commit()
        return cur.rowcount
