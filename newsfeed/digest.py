"""Costruzione del digest giornaliero (struttura JSON, indipendente dalla presentazione).

Passi:
  1. filtro per finestra temporale e parole escluse;
  2. titoli non inglesi → inglese (solo per il raggruppamento);
  3. raggruppamento in storie e ranking (cluster.py), scartando le storie "solo titolo" con titolo teaser;
  4. per ogni storia: leggibile o solo titolo, quale articolo linkare, traduzione nella lingua di lettura.
"""
from __future__ import annotations

import gzip
import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .classify import (KIND_LABELS, Profile, better_lead, is_off_topic, pick_region, region_scores,
                       route_institutional, story_kind)
from .cluster import Story, build_stories, tokenize
from .models import Article, Config
from .translate import Translator, lang_name, translated_link

log = logging.getLogger(__name__)

ACCESS_RANK = {"free": 0, "unknown": 1, "partial": 2, "paywall": 3}
# inizi tipici dei titoli che invitano a cliccare senza dire la notizia (in inglese: si applica al titolo
# originale se inglese, altrimenti alla sua traduzione inglese)
_TEASER = re.compile(
    r"^(why|how|what|who|when|where|which|whose|is|are|was|were|can|could|should|will|would|does|do|did|has|have|"
    r"here'?s|here is|inside|the case for|opinion|podcast|video|watch|listen|quiz|letters?|live|explainer|review|"
    r"analysis|comment|newsletter|in pictures|photos?|the week|the big)\b[\s:,-]",
    re.I,
)


def is_informative(title: str) -> bool:
    """Il titolo da solo dice la notizia? No se è una domanda, un teaser ("Why…", "How…", "Inside…") o troppo corto."""
    t = (title or "").strip().strip("\"'“”«»")
    if not t or t.endswith("?") or _TEASER.match(t + " "):
        return False
    return len(tokenize(t)) >= 4


def _filter(articles: list[Article], keywords: list[str]) -> list[Article]:
    kws = [k.lower() for k in keywords if k.strip()]
    if not kws:
        return articles
    return [a for a in articles if not any(k in a.title.lower() for k in kws)]


def _is_junk(a: Article) -> bool:
    """Titoli che non sono notizie: "AP News Search", "On Our Radar", "Newsletter"… (meno di 3 parole
    significative). Si giudica solo sul testo inglese (originale o tradotto), per non scartare per errore
    titoli in alfabeti diversi non ancora tradotti."""
    if _PODCAST.search(a.title) or "/podcast" in a.link.lower():
        return True  # puntate di podcast: non sono notizie
    text = a.title if a.lang in ("", "en") else a.title_en
    return text is not None and len(tokenize(text)) < 3


_PODCAST = re.compile(r"^\s*(ep\.?|episodio|episode|puntata|folge|épisode)\s*\d+\b", re.I)


def _subscriber(a: Article, profiles: dict | None) -> bool:
    p = (profiles or {}).get(a.link)
    return p is not None and p.status == "paywall_page"


def _readable(st: Story) -> bool:
    return any(a.access == "free" for a in st.articles)


def lead_pool(articles, display: str) -> list:
    """Articoli gratuiti nell'ordine di preferenza di default (testata principale, lingua di lettura, inglese, peso,
    il primo uscito). Funziona sia con Article sia con i dizionari del digest."""
    def g(a, k, d=None):
        return a.get(k, d) if isinstance(a, dict) else getattr(a, k, d)

    def lang_pref(a):
        return 2 if g(a, "lang") == display else 1 if g(a, "lang") in ("en", "") else 0

    pool = [a for a in articles if g(a, "access") == "free"]
    return sorted(pool, key=lambda a: (g(a, "role", "news") == "news", lang_pref(a), g(a, "weight", 1.0),
                                       -_ts(g(a, "published"))), reverse=True)


def _ts(p) -> float:
    if isinstance(p, str):
        return datetime.fromisoformat(p).timestamp()
    return p.timestamp() if p else 0.0


def _lead(st: Story, display: str, profiles: dict[str, Profile] | None = None) -> Article:
    """Articolo da mostrare e linkare: per le storie leggibili il migliore gratuito (preferendo la lingua di
    lettura, poi l'inglese), sostituito dalla fonte più completa se i testi misurati lo giustificano
    (classify.better_lead); per quelle solo titolo il titolo più informativo."""
    def lang_pref(a):
        return 2 if a.lang == display else 1 if a.lang in ("en", "") else 0

    if _readable(st):
        pool = lead_pool(st.articles, display)
        return better_lead(pool[0], pool, profiles) if profiles else pool[0]
    return max(st.articles, key=lambda a: (is_informative(a.title_en or a.title),
                                           len(tokenize(a.title_en or a.title)) >= 6, lang_pref(a), a.weight))


def _link_tr(a: Article, cfg: Config) -> str | None:
    s = cfg.settings
    if (not s.translate_links or a.access != "free" or not a.lang or a.lang == s.display_language
            or a.lang in s.keep_original_links_for or "news.google.com" in a.link):
        return None
    return translated_link(a.link, a.lang, s.display_language)


def _pivot_titles(articles: list[Article], tr: Translator, cached_only: bool = False) -> None:
    by_lang: dict[str, list[Article]] = defaultdict(list)
    for a in articles:
        if a.lang and a.lang != "en" and a.title_en is None:
            by_lang[a.lang].append(a)
    for lang, arts in by_lang.items():
        titles = [a.title for a in arts]
        res = tr.cached(titles, lang, "en") if cached_only else tr.translate(titles, lang, "en")
        for a, t in zip(arts, res):
            a.title_en = t


def _translate_display(stories: list[tuple[Story, Article]], cfg: Config, tr: Translator | None,
                       quality: bool = True) -> dict:
    """Ritorna {(lang, testo): traduzione} per titoli e sommari da mostrare."""
    target = cfg.settings.display_language
    want: dict[tuple[str, bool], set[str]] = defaultdict(set)  # (lingua, alta qualità) -> testi
    pivot: dict[str, str] = {}  # testo originale -> traduzione inglese già nota
    for st, lead in stories:
        for a in st.articles[:40]:
            if a.lang and a.lang != target:
                want[(a.lang, quality and a is lead)].add(a.title)
                if a is not lead and a.summary:
                    want[(a.lang, False)].add(a.summary)
                if a.title_en:
                    pivot[a.title] = a.title_en
        if lead.summary and lead.lang and lead.lang != target:
            # i sommari vanno a DeepL solo se deepl_scope lo prevede (il piano gratuito non basta per tutto)
            want[(lead.lang, quality and cfg.settings.deepl_scope == "headlines+summaries")].add(lead.summary)
    out: dict[tuple[str, str], str] = {}
    if tr is None:
        return out
    for (lang, quality), texts in want.items():
        texts = sorted(texts)
        if quality and tr.deepl:
            res = tr.translate(texts, lang, target, prefer_quality=True)
        elif lang != "en" and tr.nllb is None and all(t in pivot for t in texts):
            # solo con Argos: riusa la traduzione inglese già fatta per il raggruppamento (un passaggio in meno).
            # NLLB traduce direttamente dalla lingua originale, che è più fedele.
            res = tr.translate([pivot[t] for t in texts], "en", target)
        else:
            res = tr.translate(texts, lang, target)
        for t, r in zip(texts, res):
            if r:
                out[(lang, t)] = r
    return out


def _story_to_dict(st: Story, lead: Article, cfg: Config, tl: dict, profiles: dict[str, Profile] | None = None
                   ) -> dict:
    target = cfg.settings.display_language
    profiles = profiles or {}
    kind, chars, avg = story_kind(st.articles, lead, profiles, cfg.settings.short_story_chars)

    def show(a: Article, text: str) -> str:
        return tl.get((a.lang, text), text) if a.lang and a.lang != target else text

    readable = _readable(st)
    best_access = min((a.access for a in st.articles), key=lambda x: ACCESS_RANK.get(x, 9))
    summary_src = lead if lead.summary else next((a for a in st.articles if a.summary), lead)
    return {
        "headline": show(lead, lead.title),
        "headline_orig": lead.title,
        "lang": lead.lang,
        "lang_name": lang_name(lead.lang),
        "translated": bool(lead.lang and lead.lang != target and (lead.lang, lead.title) in tl),
        "outlet": lead.outlet,
        "link": lead.link,
        "link_tr": _link_tr(lead, cfg) if readable else None,
        "readable": readable,
        "access": best_access,
        "image": (st.image if lead.image is None else lead.image) if cfg.settings.show_images else None,
        "summary": show(summary_src, summary_src.summary) if summary_src.summary else "",
        "kind": kind,
        "kind_label": KIND_LABELS.get(kind or ""),
        "chars": chars,
        "avg_chars": avg,
        "score": round(st.score, 3),
        "n_outlets": len(st.outlets),
        "first_published": st.first_published.isoformat(),
        "last_published": st.last_published.isoformat(),
        "articles": [
            {"source": a.source, "outlet": a.outlet, "title": show(a, a.title), "title_orig": a.title,
             "lang": a.lang, "lang_name": lang_name(a.lang), "access": a.access, "paywall": a.access != "free",
             "link": a.link, "link_tr": _link_tr(a, cfg), "published": a.published.isoformat(),
             "role": a.role, "weight": a.weight, "image": a.image, "kind": a.kind,
             "chars": profiles[a.link].chars if a.link in profiles else None,
             "editorial": profiles[a.link].editorial if a.link in profiles else None,
             "summary": (show(a, a.summary) if a.summary else "")[:400]}
            for a in st.articles[:40]
        ],
    }


def _off_topic(st: Story, lead: Article, tl: dict, topics: list[str]) -> bool:
    """Tema fuori ambito (sport): giudicato su titolo e sommario della fonte principale (originale, traduzione
    italiana, traduzione inglese) e sui titoli inglesi delle prime altre testate."""
    if not topics:
        return False
    texts = [lead.title, lead.summary, lead.title_en or "", tl.get((lead.lang, lead.title), ""),
             tl.get((lead.lang, lead.summary), "")]
    texts += [a.title_en or (a.title if a.lang in ("en", "it", "") else "") for a in st.articles[:6] if a is not lead]
    return is_off_topic(texts, topics)


def _region_of(st: Story, lead: Article, tl: dict, region_ids: set[str]) -> str:
    """Area geografica della storia (classify.region_scores); "altri" se nessuna area è riconosciuta."""
    lead_texts = [lead.title, lead.title_en or "", lead.summary, tl.get((lead.lang, lead.title), ""),
                  tl.get((lead.lang, lead.summary), "")]
    others = [a.title_en or a.title for a in st.articles[:12] if a is not lead]
    r = pick_region(region_scores(lead_texts, others))
    return r if r in region_ids else ("altri" if "altri" in region_ids else next(iter(region_ids)))


def _regions(cfg: Config) -> tuple[str, list[str]]:
    s = cfg.settings
    regions = [sec.id for sec in cfg.sections if sec.region]
    return (s.regions_from if regions and s.regions_from in cfg.section_ids() else ""), regions


def _caps(cfg: Config, per_region: int | None = None) -> dict[str, int]:
    """Tetti per sezione; la sezione d'origine delle aree li somma (le storie si dividono dopo)."""
    src, regions = _regions(cfg)
    caps = {sid: (per_region or cfg.max_stories(sid)) for sid in cfg.section_ids()}
    if src:
        caps[src] = sum(per_region or cfg.max_stories(r) for r in regions)
    return caps


def _route(cfg: Config, articles: list[Article]) -> list[Article]:
    s = cfg.settings
    known = set(cfg.section_ids())
    if s.reports_section not in known:
        return articles
    return route_institutional(articles, set(s.reports_from) & known, s.reports_section, s.report_sources)


def build_digest(cfg: Config, articles: list[Article], failed_sources: list[dict], now: datetime | None = None,
                 translator: Translator | None = None, profiles: dict[str, Profile] | None = None) -> dict:
    s = cfg.settings
    now = now or datetime.now(timezone.utc)
    known = set(cfg.section_ids())
    # ogni sezione ha la sua finestra (es. analisi 72 h, notizie 30 h)
    articles = [a for a in articles if a.section in known and a.published
                and a.published >= now - timedelta(hours=cfg.window(a.section))]
    articles = _filter(articles, s.exclude_keywords)

    if translator is not None:
        _pivot_titles(articles, translator)
    articles = _route(cfg, [a for a in articles if not _is_junk(a) and not _subscriber(a, profiles)])

    def keep(st: Story) -> bool:
        # storie leggibili: sempre; solo titolo: solo se almeno un titolo dice la notizia da solo
        return (not s.hide_teaser_titles or _readable(st)
                or any(is_informative(a.title_en or a.title) for a in st.articles))

    by_section = build_stories(
        articles, cfg.sections, now,
        threshold=s.similarity_threshold,
        half_life_hours=s.half_life_hours,
        max_per_section=_caps(cfg),
        coherence=s.cluster_coherence,
        keep=keep,
        max_per_outlet={sid: cfg.max_per_outlet(sid) for sid in known},
    )
    leads = {id(st): _lead(st, s.display_language, profiles) for v in by_section.values() for st in v}
    pairs = [(st, leads[id(st)]) for v in by_section.values() for st in v]
    tl = _translate_display(pairs, cfg, translator) if s.translate else {}
    dropped = 0
    for sid in by_section:
        kept = [st for st in by_section[sid] if not _off_topic(st, leads[id(st)], tl, s.exclude_topics)]
        dropped += len(by_section[sid]) - len(kept)
        by_section[sid] = kept
    if dropped:
        log.info("Storie escluse per tema (%s): %d", ", ".join(s.exclude_topics), dropped)
    src, regions = _regions(cfg)
    if src:  # politica internazionale → aree geografiche (Italia, Europa, USA…), ognuna col suo tetto
        for st in by_section.pop(src, []):
            by_section[_region_of(st, leads[id(st)], tl, set(regions))].append(st)
        for r in regions:
            by_section[r] = by_section[r][: cfg.max_stories(r)]
        by_section[src] = []
        log.info("Storie per area: %s", {r: len(by_section[r]) for r in regions})

    local = now.astimezone(ZoneInfo(s.timezone))
    stats_tr = dict(translator.stats, unavailable=translator.unavailable) if translator else None
    return {
        "date": local.date().isoformat(),
        "generated_at": now.isoformat(timespec="seconds"),
        "timezone": s.timezone,
        "window_hours": s.window_hours,
        "display_language": s.display_language,
        "stats": {
            "articles": len(articles),
            "outlets": len({a.outlet for a in articles}),
            "languages": sorted({a.lang for a in articles if a.lang}),
            "sources_ok": len(cfg.sources) - len(failed_sources),
            "sources_configured": len(cfg.sources),
            "stories_shown": sum(len(v) for v in by_section.values()),
            "readable": sum(_readable(st) for v in by_section.values() for st in v),
            "failed_sources": failed_sources,
            "translation": stats_tr,
        },
        "sidebar_section": s.sidebar_section,
        "sections": [
            {"id": sec.id, "title": sec.title, "rank": sec.rank, "window_hours": cfg.window(sec.id),
             "stories": [_story_to_dict(st, leads[id(st)], cfg, tl, profiles) for st in by_section[sec.id]]}
            for sec in cfg.sections if not sec.hidden
        ],
    }


def build_library(cfg: Config, articles: list[Article], now: datetime, translator: Translator | None = None,
                  profiles: dict[str, Profile] | None = None) -> dict[str, list[dict]]:
    """Tutte le storie degli ultimi `retention_days` giorni, sezione per sezione, giorno per giorno (dal più
    recente). Ogni giorno è raggruppato a parte; entro il giorno l'ordine è quello della sezione (copertura o
    orario). Al massimo `library_per_day` storie per sezione e giorno."""
    s = cfg.settings
    tz = ZoneInfo(s.timezone)
    known = set(cfg.section_ids())
    since = now - timedelta(days=s.retention_days)
    arts = [a for a in articles if a.section in known and a.published and a.published >= since]
    arts = _filter(arts, s.exclude_keywords)
    if translator is not None:
        _pivot_titles(arts, translator, cached_only=True)  # la finestra recente è già tradotta
    arts = _route(cfg, [a for a in arts if not _is_junk(a) and not _subscriber(a, profiles)])

    def keep(st: Story) -> bool:
        return (not s.hide_teaser_titles or _readable(st)
                or any(is_informative(a.title_en or a.title) for a in st.articles))

    by_day: dict = defaultdict(list)
    for a in arts:
        by_day[a.published.astimezone(tz).date()].append(a)
    lib: dict[str, list[tuple]] = {sid: [] for sid in known}
    for day in sorted(by_day, reverse=True):
        day_end = min(now, datetime.combine(day + timedelta(days=1), datetime.min.time(), tz))
        by_section = build_stories(
            by_day[day], cfg.sections, day_end,
            threshold=s.similarity_threshold, half_life_hours=s.half_life_hours,
            max_per_section=_caps(cfg, s.library_per_day),
            coherence=s.cluster_coherence, keep=keep,
            max_per_outlet={sid: cfg.max_per_outlet(sid) for sid in known},
        )
        for sid, stories in by_section.items():
            for st in stories:
                lib[sid].append((day, st, _lead(st, s.display_language, profiles)))
    pairs = [(st, lead) for items in lib.values() for _, st, lead in items]
    tl = _translate_display(pairs, cfg, translator, quality=False) if s.translate else {}
    lib = {sid: [x for x in items if not _off_topic(x[1], x[2], tl, s.exclude_topics)] for sid, items in lib.items()}
    src, regions = _regions(cfg)
    if src:
        per_day: dict = defaultdict(int)
        for day, st, lead in lib.pop(src, []):
            r = _region_of(st, lead, tl, set(regions))
            if per_day[(r, day)] < s.library_per_day:
                lib.setdefault(r, []).append((day, st, lead))
                per_day[(r, day)] += 1
        lib[src] = []
    lib = {sid: items for sid, items in lib.items() if not cfg.section(sid).hidden}
    return {sid: [dict(_story_to_dict(st, lead, cfg, tl, profiles), day=day.isoformat()) for day, st, lead in items]
            for sid, items in lib.items()}


def save_digest(digest: dict, archive_dir: Path) -> Path:
    """Salva il digest compresso (~10 volte più piccolo: l'archivio sta nel repository)."""
    archive_dir.mkdir(parents=True, exist_ok=True)
    path = archive_dir / f"{digest['date']}.json.gz"
    data = json.dumps(digest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path.write_bytes(gzip.compress(data, mtime=0))
    (archive_dir / f"{digest['date']}.json").unlink(missing_ok=True)  # vecchio formato non compresso
    return path


def load_digests(archive_dir: Path) -> list[dict]:
    """Tutti i digest archiviati, dal più recente (formati .json.gz e .json)."""
    if not archive_dir.exists():
        return []
    by_date: dict[str, Path] = {}
    for f in archive_dir.glob("????-??-??.json*"):
        date = f.name[:10]
        if f.name.endswith(".json.gz") or date not in by_date:
            by_date[date] = f
    out = []
    for date in sorted(by_date, reverse=True):
        f = by_date[date]
        raw = gzip.decompress(f.read_bytes()) if f.suffix == ".gz" else f.read_bytes()
        out.append(json.loads(raw.decode("utf-8")))
    return out
