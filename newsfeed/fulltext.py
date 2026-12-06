"""Testo completo degli articoli gratuiti, per leggerli dentro il sito (solo se il sito è protetto da password).

Regole:
* solo articoli marcati come gratuiti (access = free) e solo quelli delle storie mostrate in pagina;
* si rispetta robots.txt di ogni sito (RFC 9309): se il sito non vuole programmi automatici su quella pagina,
  l'articolo resta un link esterno;
* nessun tentativo di aggirare paywall o blocchi: se la pagina risponde con un errore o il testo estratto è troppo
  corto (anteprima, muro dei cookie), l'articolo resta un link esterno;
* il testo resta nel database locale e, cifrato, nelle pagine del sito: non finisce mai nel repository.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

from .fetch import USER_AGENT

log = logging.getLogger(__name__)
logging.getLogger("trafilatura").setLevel(logging.CRITICAL)  # i suoi errori su pagine strane non servono nel log
ROBOTS_AGENT = "personal-newsfeed"

SCHEMA = """
CREATE TABLE IF NOT EXISTS fulltext (
    link    TEXT PRIMARY KEY,
    status  TEXT NOT NULL,     -- ok | robots | http_<code> | short | error
    blocks  TEXT NOT NULL,     -- JSON: [["p"|"h", testo], ...]
    image   TEXT,
    fetched TEXT NOT NULL
);
"""


@dataclass
class FullText:
    link: str
    status: str
    blocks: list[tuple[str, str]]  # ("p", paragrafo) | ("h", sottotitolo)
    image: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def chars(self) -> int:
        return sum(len(t) for _, t in self.blocks)


def page_id(link: str) -> str:
    return hashlib.sha1(link.encode("utf-8")).hexdigest()[:12]


class Robots:
    """robots.txt per host, con cache. 4xx → nessuna regola (consentito); 5xx o rete → non consentito."""

    def __init__(self, session: requests.Session, timeout: float):
        self.session, self.timeout = session, timeout
        self._cache: dict[str, RobotFileParser | bool] = {}
        self._lock = threading.Lock()

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        with self._lock:
            entry = self._cache.get(host)
        if entry is None:
            try:
                r = self.session.get(host + "/robots.txt", timeout=self.timeout, headers={"User-Agent": USER_AGENT})
                if 400 <= r.status_code < 500:
                    entry = True
                elif r.status_code >= 500:
                    entry = False
                else:
                    rp = RobotFileParser()
                    rp.parse(r.text.splitlines())
                    entry = rp
            except requests.RequestException:
                entry = False
            with self._lock:
                self._cache[host] = entry
        if isinstance(entry, bool):
            return entry
        return entry.can_fetch(ROBOTS_AGENT, url)


_DATEISH = re.compile(r"\b(19|20)\d{2}\b|\d{1,2}[:.]\d{2}|\b(release|embargo|updated|aggiornato|published|"
                      r"pubblicato|veröffentlicht|stand)\b", re.I)
# inviti in coda all'articolo che nel sito non hanno senso (video, newsletter, social, "leggi anche"…)
_CTA = re.compile(
    r"^(guarda|ascolta|leggi anche|leggi tutto|iscriviti|seguici|clicca|abbonati|scarica l'app|per approfondire|"
    r"watch|listen|read more|read also|sign up|subscribe|follow us|click here|download our|"
    r"lesen sie auch|mehr zum thema|abonnieren|folgen sie|lire aussi|abonnez|suivez|regardez|"
    r"lea también|suscríbete|síguenos|siga|assine)\b|youtube|newsletter|podcast|whatsapp|telegram channel",
    re.I)
_EMAIL_MASK = re.compile(r"\s*\[email(?:&#160;|\s)*protected\]\s*", re.I)


def _norm(t: str) -> str:
    return re.sub(r"\W+", " ", t).strip().lower()


def clean_blocks(blocks: list[tuple[str, str]], title: str) -> list[tuple[str, str]]:
    """Toglie il titolo ripetuto e le righe di servizio iniziali (data, "For release at…", "Aggiornato alle…")
    prima del primo vero paragrafo, e la scritta "[email protected]" con cui alcuni siti nascondono le email."""
    t = _norm(title)
    out: list[tuple[str, str]] = []
    started = False
    for kind, text in blocks:
        text = _EMAIL_MASK.sub(" ", text).strip()
        if not text or (t and _norm(text) == t):
            continue
        if not started:
            if kind == "p" and len(text) >= 120:
                started = True
            elif len(text) < 90 and (_DATEISH.search(text) or kind == "h"):
                continue  # data, orario, "per il rilascio", sottotitolo prima del testo
        out.append((kind, text))
    # inviti finali: "Guarda il video qui sotto…", "Iscriviti alla newsletter…", "Leggi anche…"
    while out and len(out[-1][1]) < 220 and _CTA.search(out[-1][1]):
        out.pop()
    return out


def extract(html: str, url: str) -> tuple[list[tuple[str, str]], str | None]:
    import trafilatura

    xml = trafilatura.extract(html, url=url, output_format="xml", favor_precision=True, include_comments=False,
                              include_tables=False, include_images=False, with_metadata=True)
    if not xml:
        return [], None
    root = ET.fromstring(xml)
    blocks: list[tuple[str, str]] = []
    main = root.find("main")
    for el in (main if main is not None else root).iter():
        if el.tag not in ("p", "head", "item"):
            continue
        text = " ".join("".join(el.itertext()).split())
        if not text:
            continue
        if el.tag == "head":
            if el.get("rend") == "h1" and not blocks:  # il titolo è già mostrato sopra
                continue
            blocks.append(("h", text))
        else:
            blocks.append(("p", text))
    return blocks, root.get("image")


class FullTextFetcher:
    def __init__(self, conn, timeout: float = 20, workers: int = 8, min_chars: int = 600, max_chars: int = 20000):
        self.conn = conn
        self.conn.executescript(SCHEMA)
        self.timeout, self.workers = timeout, workers
        self.min_chars, self.max_chars = min_chars, max_chars

    def _cached(self, link: str) -> FullText | None:
        row = self.conn.execute("SELECT status, blocks, image FROM fulltext WHERE link=?", (link,)).fetchone()
        if not row:
            return None
        return FullText(link, row[0], [tuple(b) for b in json.loads(row[1])], row[2])

    def _save(self, ft: FullText) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO fulltext (link, status, blocks, image, fetched) VALUES (?, ?, ?, ?, ?)",
            (ft.link, ft.status, json.dumps(ft.blocks, ensure_ascii=False), ft.image,
             datetime.now(timezone.utc).isoformat(timespec="seconds")))

    def _fetch_one(self, link: str, session: requests.Session, robots: Robots) -> FullText:
        if urlsplit(link).path.lower().endswith(".pdf"):
            return FullText(link, "not_html", [])  # documenti PDF (comunicati, paper): restano link esterni
        if not robots.allowed(link):
            return FullText(link, "robots", [])
        try:
            r = session.get(link, timeout=self.timeout, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*"})
        except requests.RequestException as exc:
            log.info("Testo non scaricato (%s): %s", link, exc)
            return FullText(link, "error", [])
        if r.status_code >= 400:
            return FullText(link, f"http_{r.status_code}", [])
        if "html" not in r.headers.get("Content-Type", "text/html").lower():
            return FullText(link, "not_html", [])
        try:
            blocks, image = extract(r.text, r.url)
        except Exception as exc:  # pagina malformata
            log.info("Estrazione fallita (%s): %s", link, exc)
            return FullText(link, "error", [])
        ft = FullText(link, "ok", blocks, image)
        if ft.chars < self.min_chars:
            return FullText(link, "short", [])  # anteprima, muro dei cookie o pagina non di articolo
        total, kept = 0, []
        for b in blocks:
            if total > self.max_chars:
                break
            kept.append(b)
            total += len(b[1])
        ft.blocks = kept
        return ft

    def fetch(self, links: list[str]) -> dict[str, FullText]:
        out, todo = {}, []
        for link in dict.fromkeys(links):
            cached = self._cached(link)
            if cached is not None:
                out[link] = cached
            else:
                todo.append(link)
        if todo:
            with requests.Session() as session, ThreadPoolExecutor(max_workers=self.workers) as pool:
                robots = Robots(session, self.timeout)
                for ft in pool.map(lambda l: self._fetch_one(l, session, robots), todo):
                    out[ft.link] = ft
                    if ft.status in ("ok", "robots", "short", "not_html") or ft.status.startswith("http_4"):
                        self._save(ft)  # gli errori temporanei (rete, 5xx) si ritentano al giro dopo
            self.conn.commit()
        stats: dict[str, int] = {}
        for ft in out.values():
            stats[ft.status] = stats.get(ft.status, 0) + 1
        log.info("Testi completi: %s (%d nuovi)", stats, len(todo))
        return out
