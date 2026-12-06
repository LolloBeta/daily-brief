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
MIGRATIONS = ("ALTER TABLE fulltext ADD COLUMN fmt TEXT", "ALTER TABLE fulltext ADD COLUMN pages INTEGER")


@dataclass
class FullText:
    link: str
    status: str
    blocks: list[tuple[str, str]]  # ("p", paragrafo) | ("h", sottotitolo)
    image: str | None = None
    fmt: str = "html"              # html | pdf (per i PDF: sintesi, non testo integrale)
    pages: int | None = None       # pagine del PDF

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
# pagine che mostrano solo l'invito ad abbonarsi al posto del testo (il controllo di lunghezza non basta: il
# messaggio del Post, con titolo e sommario, supera i 600 caratteri)
_SUBSCRIBER = re.compile(
    r"contenuti (visibili|riservati) (solo )?agli abbonati|riservat[oa] agli abbonati|articolo riservato|"
    r"per continuare a leggere|questo contenuto è riservato|subscribers only|for subscribers|subscribe to continue|"
    r"subscribe to read|this (article|content) is (only )?(available|reserved) (to|for) (subscribers|members)|"
    r"nur für abonnenten|réservé aux abonnés|article réservé|exclusivo para suscriptores|solo para suscriptores",
    re.I)
# blocchi promozionali dentro il testo ("A Natale, regala l'abbonamento al Post…")
_PROMO = re.compile(
    r"regala l['’]abbonamento|abbonati al post|abbonati per (leggere|continuare)|sostieni il (nostro )?giornalismo|"
    r"diventa abbonat|support (our|independent) journalism|become a (member|subscriber)|subscribe (now|today) for|"
    r"unterstützen sie unseren journalismus|abonnez-vous pour", re.I)


def subscriber_only(blocks: list[tuple[str, str]]) -> bool:
    return any(_SUBSCRIBER.search(t) for _, t in blocks)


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
        if len(text) < 400 and _PROMO.search(text):
            continue  # pubblicità dell'abbonamento in mezzo al testo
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


# --- PDF: sintesi (abstract / punti principali), non il testo integrale ---------------------
_KEY_HEAD = re.compile(
    r"^\s*(\d+(\.\d+)*\.?\s+)?(abstract|summary|executive summary|non-technical summary|key (findings|messages|points|"
    r"takeaways)|highlights|overview|main findings|in brief|at a glance|sintesi|riassunto|in breve|in sintesi|"
    r"zusammenfassung|das wichtigste in kürze|auf einen blick|kurzfassung|résumé|synthèse|l['’]essentiel|en bref|"
    r"resumen|síntesis|aspectos destacados)\b\s*[:.—-]?\s*", re.I)
_BOILER = re.compile(
    r"©|\bISSN\b|\bISBN\b|\bJEL\b|^keywords?\b|^parole chiave|^schlüsselwörter|^mots[- ]clés|\bdoi\b|"
    r"all rights reserved|the views expressed|do not necessarily|non riflettono necessariamente|"
    r"geben nicht notwendigerweise|n['’]engagent|disclaimer|working papers? (describe|are)|"
    r"may be reproduced|is available (online|on the)|www\.|https?://|@", re.I)


def _pdf_paragraphs(pages_text: list[str]) -> list[tuple[str, str]]:
    """Righe del PDF → paragrafi e titoletti. Toglie intestazioni/piè di pagina ripetuti e numeri di pagina."""
    from collections import Counter
    from statistics import median

    lines_by_page = [[ln.strip() for ln in (t or "").splitlines()] for t in pages_text]
    rep = Counter(ln for page in lines_by_page for ln in set(page) if ln and len(ln) < 80)
    min_rep = max(2, -(-len(lines_by_page) // 2))  # su almeno metà delle pagine: intestazione o piè di pagina
    lines: list[str] = []
    for page in lines_by_page:
        for ln in page:
            if not ln:
                lines.append("")
            elif re.fullmatch(r"[-–\s]*\d{1,3}[-–\s]*|page \d+( of \d+)?", ln, re.I) or rep[ln] >= min_rep:
                continue
            else:
                lines.append(ln)
        lines.append("")
    lens = [len(ln) for ln in lines if len(ln) > 30]
    full = median(lens) if lens else 80
    out: list[tuple[str, str]] = []
    buf: list[str] = []

    def flush():
        if buf:
            text = " ".join(buf)
            text = re.sub(r"(\w)- (\w)", r"\1\2", text)  # parole divise a fine riga
            out.append(("p", " ".join(text.split())))
            buf.clear()

    for i, ln in enumerate(lines):
        if not ln:
            flush()
            continue
        nxt = next((x for x in lines[i + 1:i + 3] if x), "")
        first_alpha = next((c for c in ln if c.isalpha()), "")
        heading = (len(ln) < 70 and not re.search(r"[.,;]$", ln) and first_alpha.isupper()
                   and (len(nxt) > 0.6 * full or _KEY_HEAD.match(ln) is not None) and len(ln.split()) <= 9
                   and not (buf and len(buf[-1]) > 0.8 * full and not re.search(r"[.!?:]$", buf[-1])))
        if heading and _KEY_HEAD.match(ln) and len(ln) > 40:
            heading = False  # "Abstract: testo…" sulla stessa riga: è un paragrafo
        if heading:
            flush()
            out.append(("h", ln))
            continue
        buf.append(ln)
        if re.search(r"[.!?:]$", ln) and len(ln) < 0.8 * full:
            flush()
    flush()
    return out


def pdf_summary(data: bytes, max_pages: int = 20, max_chars: int = 3500) -> tuple[list[tuple[str, str]], int]:
    """Sintesi di un PDF: la sezione "Abstract"/"Sintesi"/"Key findings"… se c'è, altrimenti i primi paragrafi
    veri (saltando copertina, avvertenze, JEL, parole chiave). Ritorna (blocchi, pagine totali)."""
    import io

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    n = len(reader.pages)
    texts = []
    for page in reader.pages[:max_pages]:
        try:
            texts.append(page.extract_text() or "")
        except Exception:  # pagina malformata
            texts.append("")
    paras = _pdf_paragraphs(texts)

    def take(items, start):
        got, total = [], 0
        for kind, text in items[start:]:
            if kind == "h":
                if got and not _KEY_HEAD.match(text):
                    break
                continue
            m = _BOILER.search(text)
            if m:  # avvertenze, JEL, parole chiave: si tiene solo il testo che le precede
                cut = max(text.rfind(". ", 0, m.start()), -1)
                text = text[:cut + 1].strip() if cut > 0 else ""
            if len(text) < 80:
                continue
            got.append(("p", text))
            total += len(text)
            if total >= max_chars:
                break
        return got

    for i, (kind, text) in enumerate(paras):
        m = _KEY_HEAD.match(text)
        if not m:
            continue
        if kind == "h":
            got = take(paras, i + 1)
        else:  # "Abstract: testo" nella stessa riga
            rest = text[m.end():].strip()
            got = ([("p", rest)] if len(rest) >= 80 else []) + take(paras, i + 1)
        if sum(len(t) for _, t in got) >= 300:
            return got, n
    got = [b for b in take([("p", t) for k, t in paras if k == "p" and len(t) >= 200], 0)][:6]
    return got, n


_PDF_LINK = re.compile(r'href="([^"]+?\.pdf(?:\?[^"]*)?)"', re.I)


def pdf_link_in(html: str, base: str) -> str | None:
    """Primo PDF linkato dalla pagina dello stesso sito (pagine di paper e report che mostrano solo la scheda)."""
    from urllib.parse import urljoin

    host = urlsplit(base).netloc
    for m in _PDF_LINK.finditer(html or ""):
        url = urljoin(base, m.group(1).replace("&amp;", "&"))
        if urlsplit(url).netloc == host:
            return url
    return None


class FullTextFetcher:
    def __init__(self, conn, timeout: float = 20, workers: int = 8, min_chars: int = 600, max_chars: int = 20000,
                 pdf_max_mb: float = 15, pdf_max_pages: int = 20):
        self.conn = conn
        self.conn.executescript(SCHEMA)
        for sql in MIGRATIONS:
            try:
                self.conn.execute(sql)
            except Exception:  # colonna già presente
                pass
        self.timeout, self.workers = timeout, workers
        self.min_chars, self.max_chars = min_chars, max_chars
        self.pdf_max_bytes, self.pdf_max_pages = int(pdf_max_mb * 1024 * 1024), pdf_max_pages

    def _cached(self, link: str) -> FullText | None:
        row = self.conn.execute("SELECT status, blocks, image, fmt, pages FROM fulltext WHERE link=?",
                                (link,)).fetchone()
        if not row:
            return None
        blocks = [tuple(b) for b in json.loads(row[1])]
        if row[0] == "ok" and subscriber_only(blocks):  # salvate prima del controllo
            return FullText(link, "paywall_page", [])
        return FullText(link, row[0], blocks, row[2], row[3] or "html", row[4])

    def _save(self, ft: FullText) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO fulltext (link, status, blocks, image, fetched, fmt, pages) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ft.link, ft.status, json.dumps(ft.blocks, ensure_ascii=False), ft.image,
             datetime.now(timezone.utc).isoformat(timespec="seconds"), ft.fmt, ft.pages))

    def forget(self, link: str) -> None:
        self.conn.execute("DELETE FROM fulltext WHERE link=?", (link,))

    def _fetch_pdf(self, link: str, url: str, session: requests.Session, robots: Robots) -> FullText:
        if not robots.allowed(url):
            return FullText(link, "robots", [])
        try:
            r = session.get(url, timeout=self.timeout, stream=True,
                            headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*"})
            if r.status_code >= 400:
                return FullText(link, f"http_{r.status_code}", [])
            if int(r.headers.get("Content-Length") or 0) > self.pdf_max_bytes:
                return FullText(link, "too_big", [])
            data = bytearray()
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > self.pdf_max_bytes:
                    return FullText(link, "too_big", [])
        except requests.RequestException as exc:
            log.info("PDF non scaricato (%s): %s", url, exc)
            return FullText(link, "error", [])
        if not bytes(data[:1024]).lstrip().startswith(b"%PDF"):
            return FullText(link, "not_html", [])
        try:
            blocks, n = pdf_summary(bytes(data), self.pdf_max_pages)
        except Exception as exc:  # PDF cifrato o malformato
            log.info("PDF illeggibile (%s): %s", url, exc)
            return FullText(link, "pdf_error", [])
        if sum(len(t) for _, t in blocks) < 300:
            return FullText(link, "short", [], fmt="pdf", pages=n)
        return FullText(link, "ok", blocks, None, "pdf", n)

    def _fetch_one(self, link: str, session: requests.Session, robots: Robots, pdf_ok: bool = False) -> FullText:
        if urlsplit(link).path.lower().endswith(".pdf"):
            if pdf_ok:  # paper e report: sintesi dal PDF
                return self._fetch_pdf(link, link, session, robots)
            return FullText(link, "not_html", [])  # altri PDF (comunicati): restano link esterni
        if not robots.allowed(link):
            return FullText(link, "robots", [])
        try:
            r = session.get(link, timeout=self.timeout, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*"})
        except requests.RequestException as exc:
            log.info("Testo non scaricato (%s): %s", link, exc)
            return FullText(link, "error", [])
        if r.status_code >= 400:
            return FullText(link, f"http_{r.status_code}", [])
        ctype = r.headers.get("Content-Type", "text/html").lower()
        if "pdf" in ctype and pdf_ok:
            return self._fetch_pdf(link, link, session, robots)
        if "html" not in ctype:
            return FullText(link, "not_html", [])
        try:
            blocks, image = extract(r.text, r.url)
        except Exception as exc:  # pagina malformata
            log.info("Estrazione fallita (%s): %s", link, exc)
            return FullText(link, "error", [])
        ft = FullText(link, "ok", blocks, image)
        if subscriber_only(blocks):
            return FullText(link, "paywall_page", [])  # al posto del testo, l'invito ad abbonarsi
        if ft.chars < self.min_chars:
            # scheda di un paper o report: la sintesi sta nel PDF collegato
            pdf = pdf_link_in(r.text, r.url) if pdf_ok else None
            if pdf:
                got = self._fetch_pdf(link, pdf, session, robots)
                if got.ok:
                    got.image = image
                    return got
            return FullText(link, "short", [])  # anteprima, muro dei cookie o pagina non di articolo
        total, kept = 0, []
        for b in blocks:
            if total > self.max_chars:
                break
            kept.append(b)
            total += len(b[1])
        ft.blocks = kept
        return ft

    def fetch(self, links: list[str], pdf_ok: set[str] | None = None) -> dict[str, FullText]:
        pdf_ok = pdf_ok or set()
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
                for ft in pool.map(lambda l: self._fetch_one(l, session, robots, l in pdf_ok), todo):
                    out[ft.link] = ft
                    if ft.status in ("ok", "robots", "short", "not_html", "too_big", "pdf_error", "paywall_page") \
                            or ft.status.startswith("http_4"):
                        self._save(ft)  # gli errori temporanei (rete, 5xx) si ritentano al giro dopo
            self.conn.commit()
        stats: dict[str, int] = {}
        for ft in out.values():
            stats[ft.status] = stats.get(ft.status, 0) + 1
        log.info("Testi completi: %s (%d nuovi)", stats, len(todo))
        return out
