"""Download e parsing dei feed RSS/Atom."""
from __future__ import annotations

import calendar
import html
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests

from .models import Article, Source

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; personal-newsfeed/1.0; daily digest for personal use)"
ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5"

# Parametri di tracking da rimuovere dagli URL (per deduplicare lo stesso articolo).
_TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid|smid|smtyp|cmp|at_.*|ref|rss|ito|xtor|traffic_source|mod)$", re.I)
_TAG = re.compile(r"<[^>]+>")
_IMG = re.compile(r"""<img[^>]+src=["']([^"']+)["']""", re.I)
_IMG_EXT = re.compile(r"\.(jpe?g|png|webp|gif)(\?|$)", re.I)
_WS = re.compile(r"\s+")
_SPACE_PUNCT = re.compile(r"\s+([.,;:!?»”)\]])")


@dataclass
class FetchResult:
    source: Source
    articles: list[Article] = field(default_factory=list)
    status: int | None = None
    error: str | None = None
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None


def canonical_url(url: str) -> str:
    """Normalizza un URL: schema https, niente frammento, niente parametri di tracking."""
    parts = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)])
    scheme = "https" if parts.scheme in ("http", "https") else parts.scheme
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((scheme, parts.netloc.lower(), path, query, ""))


def clean_text(raw: str | None, limit: int | None = None) -> str:
    if not raw:
        return ""
    text = _WS.sub(" ", html.unescape(_TAG.sub(" ", raw))).strip()
    text = _SPACE_PUNCT.sub(r"\1", text)  # "forte ." → "forte."
    if limit and len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0]
        text = cut.rstrip(",;:.") + "…"
    return text


_BLOCK_BREAK = re.compile(r"(?i)<\s*(?:/p|br\s*/?|/h[1-6]|/li|/blockquote|/div)\s*>")
_HEAD_OPEN = re.compile(r"(?i)<\s*h[2-4][^>]*>")


def html_to_paragraphs(raw: str) -> str:
    """HTML del feed → testo a paragrafi separati da riga vuota; i sottotitoli <h2-4> diventano "## testo"."""
    if not raw:
        return ""
    text = _HEAD_OPEN.sub("\n\n## ", raw)
    text = _BLOCK_BREAK.sub("\n\n", text)
    paras = []
    for chunk in text.split("\n\n"):
        t = clean_text(chunk)
        if t and t != "##":
            paras.append(t)
    return "\n\n".join(paras)


def entry_content(entry, min_chars: int = 800) -> str:
    """Testo completo dell'articolo se il feed lo include (molti feed WordPress, Guardian, Le Monde…)."""
    best = ""
    for c in entry.get("content") or []:
        v = c.get("value", "")
        if len(v) > len(best):
            best = v
    text = html_to_paragraphs(best)
    return text if len(text) >= min_chars else ""


def _entry_date(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        st = entry.get(key)
        if st:
            try:
                return datetime.fromtimestamp(calendar.timegm(st), tz=timezone.utc)
            except (OverflowError, ValueError):
                continue
    return None


def _int(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _upgrade_image(url: str) -> str:
    # le miniature BBC sono a 240 px; lo stesso URL esiste a 800 px
    if "ichef.bbci.co.uk" in url:
        return re.sub(r"/(?:\d{2,3})/", "/800/", url, count=1)
    return url


def entry_image(entry) -> str | None:
    """Miglior immagine dell'item: media:content / media:thumbnail / enclosure (la più larga), poi <img> nel testo."""
    cands: list[tuple[int, str]] = []
    for m in entry.get("media_content") or []:
        url = m.get("url") or ""
        if m.get("medium") == "image" or str(m.get("type", "")).startswith("image") or _IMG_EXT.search(url):
            cands.append((_int(m.get("width")), url))
    for m in entry.get("media_thumbnail") or []:
        cands.append((_int(m.get("width")), m.get("url") or ""))
    for enc in entry.get("enclosures") or []:
        if str(enc.get("type", "")).startswith("image"):
            cands.append((0, enc.get("href") or enc.get("url") or ""))
    if not cands:
        texts = [entry.get("summary") or ""] + [c.get("value", "") for c in entry.get("content") or []]
        for t in texts:
            m = _IMG.search(t)
            if m:
                cands.append((0, html.unescape(m.group(1))))
                break
    for _, url in sorted(cands, key=lambda c: -c[0]):
        url = url.strip()
        if url.startswith("//"):
            url = "https:" + url
        if url.startswith(("http://", "https://")) and "pixel" not in url.lower():
            return _upgrade_image(url)
    return None


_GN_SUFFIX = re.compile(r"\s+[-–—|]\s+([^-–—|]{2,80})$")
# prefissi tecnici delle agenzie: ">>>ANSA/ Raid russo…", "ANSA/ …"
_WIRE_PREFIX = re.compile(r"^[\s>»]*(ANSA|AGI|Adnkronos|ASKANEWS)\s*/\s*", re.I)


def tidy_title(title: str, google: bool) -> tuple[str, str | None]:
    """Titolo ripulito e, per Google News, il nome della testata tolto dalla coda (" - Testata").
    Google News aggiunge sempre la testata in coda, anche quando non coincide con il nome della fonte del
    feed (es. " - International Monetary Fund" con fonte "IMF"): si toglie comunque."""
    tail = None
    if google:
        m = _GN_SUFFIX.search(title)
        if m and len(m.group(1).split()) <= 8:
            title, tail = title[: m.start()].strip(), m.group(1).strip()
    return _WIRE_PREFIX.sub("", title).strip(), tail


def _is_google_news(url: str) -> bool:
    return urlsplit(url).netloc.endswith("news.google.com")


def parse_feed(content: bytes, source: Source, now: datetime | None = None) -> tuple[list[Article], str | None]:
    """Converte il contenuto di un feed in articoli. Ritorna (articoli, eventuale errore di parsing)."""
    now = now or datetime.now(timezone.utc)
    parsed = feedparser.parse(content)
    if not parsed.entries:
        reason = parsed.get("bozo_exception") if parsed.bozo else None
        return [], f"feed non valido: {reason}" if reason else "nessun articolo nel feed"

    articles, seen = [], set()
    google = _is_google_news(source.url)
    for e in parsed.entries:
        title = clean_text(e.get("title"))
        outlet = source.outlet
        if google:
            # Google News aggiunge " - Testata" in coda al titolo: va tolto, altrimenti falsa il raggruppamento
            src_title = clean_text((e.get("source") or {}).get("title"))
            title, tail = tidy_title(title, True)
            src_title = src_title or tail
            if source.role == "aggregator" and src_title:
                outlet = src_title
        else:
            title, _ = tidy_title(title, False)
        link = e.get("link") or (e.get("id") if str(e.get("id", "")).startswith("http") else None)
        if not title or not link:
            continue
        link = canonical_url(link)
        if link in seen:  # alcuni feed ripetono lo stesso item
            continue
        seen.add(link)
        published = _entry_date(e)
        if published and published > now:  # fusi orari sbagliati nel feed
            published = now
        summary = "" if google else clean_text(e.get("summary") or e.get("description"), limit=600)
        if summary == title:
            summary = ""
        articles.append(
            Article(
                source=source.name if not (google and source.role == "aggregator") else f"{outlet} (Google News)",
                outlet=outlet,
                section=source.section,
                title=title,
                link=link,
                summary=summary,
                published=published,
                weight=source.weight,
                paywall=source.paywall,
                image=None if google else entry_image(e),
                content="" if google else entry_content(e),
                role=source.role,
                lang="" if "/" in source.lang else source.lang,  # "de/en": lingua mista, non si traduce
                access=source.access,
            )
        )
    return articles, None


def fetch_source(source: Source, session: requests.Session, timeout: float) -> FetchResult:
    t0 = time.monotonic()
    result = FetchResult(source=source)
    headers = {"User-Agent": USER_AGENT, "Accept": ACCEPT}
    try:
        try:
            r = session.get(source.url, timeout=timeout, headers=headers)
            if r.status_code == 406:  # il server non accetta la nostra lista di formati: chiediamo "qualsiasi"
                r = session.get(source.url, timeout=timeout, headers={**headers, "Accept": "*/*"})
        except requests.Timeout:  # server lento: un secondo tentativo con più pazienza
            r = session.get(source.url, timeout=timeout * 2, headers=headers)
        result.status = r.status_code
        if r.status_code >= 400:
            result.error = f"HTTP {r.status_code}"
        else:
            result.articles, result.error = parse_feed(r.content, source)
            if not result.error and not result.articles:
                result.error = "nessun articolo nel feed"
    except requests.RequestException as exc:
        result.error = f"{type(exc).__name__}: {exc}"[:200]
    result.seconds = time.monotonic() - t0
    if result.error:
        log.warning("%s: %s", source.name, result.error)
    else:
        log.info("%s: %d articoli (%.1fs)", source.name, len(result.articles), result.seconds)
    return result


def fetch_all(sources: list[Source], timeout: float = 20, max_workers: int = 8) -> list[FetchResult]:
    with requests.Session() as session, ThreadPoolExecutor(max_workers=max_workers) as pool:
        return list(pool.map(lambda s: fetch_source(s, session, timeout), sources))
