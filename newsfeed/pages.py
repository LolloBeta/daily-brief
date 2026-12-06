"""Contenuto delle pagine interne: una per ogni storia mostrata (prima pagina e pagine di sezione).

Per l'articolo principale di ogni storia, in quest'ordine:
  1. testo completo già presente nel feed (content:encoded): nessuna richiesta in più al sito;
  2. testo estratto dalla pagina dell'articolo (solo articoli gratuiti, rispettando robots.txt; al massimo
     `full_text_max` pagine nuove per giro, le altre al giro successivo);
  3. altrimenti la pagina interna mostra titolo e sommario tradotti e spiega perché il testo non c'è.
Le traduzioni seguono lo stesso ordine di priorità e si fermano al budget di tempo del giro.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from .fulltext import FullTextFetcher, clean_blocks, page_id
from .models import Article

log = logging.getLogger(__name__)

REASONS = {
    "paywall": "l’articolo è a pagamento: qui trovi titolo e sommario",
    "robots": "il sito chiede ai programmi automatici di non leggere le sue pagine (robots.txt), e lo rispettiamo",
    "http_403": "il sito blocca la lettura automatica delle sue pagine",
    "http_401": "il sito richiede un accesso",
    "http_404": "la pagina non esiste più",
    "short": "la pagina mostra solo un’anteprima (o un banner) al posto del testo",
    "not_html": "il documento è un PDF o un file, non una pagina web",
    "gnews": "la notizia arriva da Google News, che non fornisce il collegamento diretto all’articolo",
    "queued": "il testo verrà scaricato a uno dei prossimi aggiornamenti",
    "error": "il sito non ha risposto",
}


def reason_text(code: str) -> str:
    if code in REASONS:
        return REASONS[code]
    if code.startswith("http_"):
        return f"il sito ha risposto con un errore ({code[5:]})"
    return REASONS["error"]


def _blocks_from_content(content: str) -> list[tuple[str, str]]:
    blocks = []
    for para in content.split("\n\n"):
        para = para.strip()
        if para.startswith("## "):
            blocks.append(("h", para[3:].strip()))
        elif para:
            blocks.append(("p", para))
    return blocks


def build_pages(cfg, conn, translator, stories: list[dict], articles_by_link: dict[str, Article], now: datetime) -> dict:
    """stories: storie in ordine di priorità (prima pagina, poi sezioni dal giorno più recente).
    Ritorna {id pagina: vista}."""
    s = cfg.settings
    target = s.display_language
    fetcher = FullTextFetcher(conn, timeout=s.timeout_seconds, workers=s.max_workers)
    cutoff = (now - timedelta(days=s.retention_days)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM fulltext WHERE fetched < ?", (cutoff,))

    uniq: dict[str, dict] = {}
    for st in stories:
        uniq.setdefault(st["link"], st)

    # 1) quali articoli vanno scaricati (gratuiti, senza testo nel feed, non Google News)
    to_fetch = []
    for link, st in uniq.items():
        art = articles_by_link.get(link)
        if st.get("readable") and not (art and art.content) and "news.google.com" not in link:
            to_fetch.append(link)
    cached = {l: fetcher._cached(l) for l in to_fetch}
    new = [l for l in to_fetch if cached[l] is None][: s.full_text_max]
    texts = {l: ft for l, ft in cached.items() if ft is not None}
    texts.update(fetcher.fetch(new) if new else {})

    # 2) una vista per storia
    pages: dict[str, dict] = {}
    stats = {"feed": 0, "page": 0, "summary": 0}
    for link, st in uniq.items():
        art = articles_by_link.get(link)
        blocks, source, reason, image = [], None, None, None
        if not st.get("readable"):
            reason = "paywall"
        elif art and art.content:
            blocks, source = _blocks_from_content(art.content), "feed"
        elif "news.google.com" in link:
            reason = "gnews"
        elif link in texts:
            ft = texts[link]
            if ft.ok:
                blocks, source, image = ft.blocks, "page", ft.image
            else:
                reason = ft.status
        else:
            reason = "queued"
        if blocks:
            blocks = clean_blocks(blocks, st.get("headline_orig") or "")
            if sum(len(t) for _, t in blocks) < 300:
                blocks, source, reason = [], None, "short"
        pages[page_id(link)] = {"mode": "full" if blocks else "summary", "source": source, "reason": reason,
                                "blocks": blocks, "blocks_tr": None, "image": image}
        stats["summary" if not blocks else source] += 1

    # 3) traduzione dei testi, nello stesso ordine di priorità (si ferma al budget di tempo)
    if translator is not None:
        for link, st in uniq.items():
            view = pages[page_id(link)]
            lang = st.get("lang") or ""
            if view["blocks"] and lang and lang != target:
                view["blocks_tr"] = translator.translate([t for _, t in view["blocks"]], lang, target)
    log.info("Pagine interne: %d (testo dal feed %d, dalla pagina %d, solo sommario %d)",
             len(pages), stats["feed"], stats["page"], stats["summary"])
    return pages
