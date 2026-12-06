"""CLI.

    python -m newsfeed run     # scarica i feed, aggiorna il database, genera digest e sito
    python -m newsfeed fetch   # solo download (utile se lo lanci più volte al giorno)
    python -m newsfeed build   # solo digest + sito dagli articoli già nel database
    python -m newsfeed check   # diagnostica: stato di ogni feed
    python -m newsfeed import-sources fonti.xlsx   # rigenera sources.yaml dal foglio Excel
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .digest import build_digest, build_library, load_digests, save_digest
from .access import NOTICE
from .classify import load_profiles, news_sections
from .fetch import tidy_title
from .pages import build_pages
from .fetch import fetch_all
from .models import load_config
from .render import render_site
from .crypto import PageLocker, load_salt
from .store import Store
from .translate import Translator, lang_name

log = logging.getLogger("newsfeed")


def _failed_path(cfg) -> Path:
    return cfg.db_path.parent / "last_fetch_failures.txt"


def cmd_fetch(cfg) -> list[dict]:
    s = cfg.settings
    results = fetch_all(cfg.sources, timeout=s.timeout_seconds, max_workers=s.max_workers)
    failed = [{"name": r.source.name, "error": r.error} for r in results if not r.ok]
    with Store(cfg.db_path) as store:
        new = store.upsert([a for r in results for a in r.articles])
        pruned = store.prune(s.retention_days)
    ok = sum(r.ok for r in results)
    log.info("Fonti OK: %d/%d · articoli nuovi: %d · eliminati (retention): %d", ok, len(results), new, pruned)
    _failed_path(cfg).parent.mkdir(parents=True, exist_ok=True)
    _failed_path(cfg).write_text("\n".join(f"{f['name']}\t{f['error']}" for f in failed), encoding="utf-8")
    return failed


def cmd_build(cfg, failed: list[dict] | None = None) -> Path:
    if failed is None:  # build separato: recupera gli errori dell'ultimo fetch
        p = _failed_path(cfg)
        failed = []
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if "\t" in line:
                    name, err = line.split("\t", 1)
                    failed.append({"name": name, "error": err})
    s = cfg.settings
    now = datetime.now(timezone.utc)
    with Store(cfg.db_path) as store:
        articles = store.window(now - timedelta(days=s.retention_days))
        for a in articles:  # titoli salvati prima delle regole di pulizia attuali
            a.title, _ = tidy_title(a.title, "news.google.com" in a.link)
        translator = None
        if s.translate:
            translator = Translator(store.conn, cfg.models_dir, beam_size=s.translation_beam_size,
                                    deepl_budget=s.deepl_monthly_budget, engine=s.translation_engine,
                                    time_budget=s.translation_time_budget)
        t0 = time.monotonic()
        # lunghezza ed editoriali dei testi già scaricati (sezioni assegnate prima: i report vanno in Dati)
        from .digest import _route
        _route(cfg, articles)
        profiles = load_profiles(store.conn, articles, news_sections(cfg))
        digest = build_digest(cfg, articles, failed, now, translator, profiles)   # prima pagina: priorità massima
        t1 = time.monotonic()
        library = build_library(cfg, articles, now, translator, profiles)        # pagine di sezione, ultimi giorni
        log.info("Prima pagina %.0fs · archivio di sezione %d storie in %.0fs", t1 - t0,
                 sum(len(v) for v in library.values()), time.monotonic() - t1)

        # Sito protetto da password → ogni storia ha la sua pagina interna con il testo (quando disponibile).
        # Senza password il sito resta pubblico e il testo degli articoli NON viene mai scaricato né pubblicato.
        password = os.environ.get(s.site_password_env, "")
        locker, pages = None, {}
        if password:
            access_endpoint = os.environ.get("ACCESS_ENDPOINT", "").strip()
            locker = PageLocker(password, load_salt(cfg.archive_dir / "salt.txt"), s.site_title,
                                notice=NOTICE if access_endpoint else "")
            if s.full_text:
                t0 = time.monotonic()
                order = {sid: i for i, sid in enumerate(cfg.section_ids())}
                front = [st for sec in digest["sections"] for st in sec["stories"]]
                rest = sorted(((st["day"], -order[sid], -i, st) for sid, items in library.items()
                               for i, st in enumerate(items)), key=lambda x: x[:3], reverse=True)
                by_link = {a.link: a for a in articles}
                pages = build_pages(cfg, store.conn, translator, front + [x[3] for x in rest], by_link, now,
                                    profiles)
                log.info("Pagine interne pronte in %.0fs", time.monotonic() - t0)
                # storie la cui unica fonte leggibile è una pagina per abbonati: scartate
                dropped = sum(1 for st in front + [x[3] for x in rest] if st.get("_drop"))
                for sec in digest["sections"]:
                    sec["stories"] = [st for st in sec["stories"] if not st.get("_drop")]
                library = {sid: [st for st in items if not st.get("_drop")] for sid, items in library.items()}
                if dropped:
                    log.info("Storie scartate (pagina riservata agli abbonati): %d", dropped)
        elif s.full_text:
            log.warning("%s non impostata: sito pubblico, gli articoli si aprono sul sito della testata",
                        s.site_password_env)
        # salvato dopo le pagine interne: la scelta della fonte può cambiare dopo aver misurato i testi
        path = save_digest(digest, cfg.archive_dir)
        digests = load_digests(cfg.archive_dir)
        if translator:
            log.info("Traduzioni: %s%s", {k: v for k, v in translator.stats.items() if v},
                     "" if not translator.unavailable else f" · non disponibili: {translator.unavailable}")
    refresh = {"repo": os.environ.get("GITHUB_REPOSITORY") or s.github_repo,
               "token": os.environ.get("DISPATCH_TOKEN", "") if locker is not None else "",
               "hours": 8}
    access = {"endpoint": os.environ.get("ACCESS_ENDPOINT", "").strip()} if locker is not None else None
    if access and access["endpoint"]:
        log.info("Registro accessi attivo: %s (pagina riservata: accessi/)", access["endpoint"])
    out = render_site(digests, cfg, pages, locker, library=library, refresh=refresh, access=access)
    log.info("Digest %s: %d storie da %d articoli → %s", digest["date"], digest["stats"]["stories_shown"],
             digest["stats"]["articles"], path.name)
    log.info("Sito: %s", (out / "index.html").resolve())
    return out


def cmd_check(cfg) -> int:
    now = datetime.now(timezone.utc)
    results = fetch_all(cfg.sources, timeout=cfg.settings.timeout_seconds, max_workers=cfg.settings.max_workers)
    w = max(len(s.name) for s in cfg.sources)
    print(f"{'FONTE':<{w}}  {'HTTP':>4}  {'ITEM':>4}  {'ULTIMO (h fa)':>13}  ESITO")
    bad = 0
    for r in results:
        dates = [a.published for a in r.articles if a.published]
        newest = f"{(now - max(dates)).total_seconds() / 3600:.1f}" if dates else "—"
        stale = dates and (now - max(dates)) > timedelta(days=3)
        status = r.error or ("OK (ma nessun articolo negli ultimi 3 giorni)" if stale else "OK")
        bad += bool(r.error)
        print(f"{r.source.name:<{w}}  {r.status or '—':>4}  {len(r.articles):>4}  {newest:>13}  {status}")
    print(f"\n{len(results) - bad}/{len(results)} feed funzionanti.")
    return 1 if bad else 0


SAMPLES = {
    "de": "Die Bundesregierung senkt die Wachstumsprognose für das kommende Jahr.",
    "fr": "La Banque centrale européenne maintient ses taux directeurs inchangés.",
    "es": "El Gobierno aprueba los presupuestos para el próximo año.",
    "pt": "O banco central elevou a taxa básica de juros.",
    "it": "Il governo approva la legge di bilancio per il prossimo anno.",
    "ru": "Центральный банк сохранил ключевую ставку без изменений.",
    "uk": "Уряд ухвалив бюджет на наступний рік.",
    "pl": "Rząd przyjął projekt budżetu na przyszły rok.",
    "zh": "中国央行宣布下调存款准备金率。",
    "ja": "日銀は政策金利を据え置いた。",
    "ar": "رفع البنك المركزي أسعار الفائدة.",
    "fa": "بانک مرکزی نرخ بهره را افزایش داد.",
    "he": "בנק ישראל הותיר את הריבית ללא שינוי.",
    "tr": "Merkez Bankası faiz oranlarını sabit tuttu.",
    "en": "The central bank left interest rates unchanged.",
}


def cmd_check_translation(cfg) -> int:
    """Scarica (se serve) i modelli delle lingue presenti tra le fonti e traduce una frase di prova per ciascuna."""
    langs = sorted({s.lang.split("/")[0] for s in cfg.sources if s.lang} | {"en"})
    target = cfg.settings.display_language
    bad = 0
    with Store(cfg.db_path) as store:
        tr = Translator(store.conn, cfg.models_dir, beam_size=cfg.settings.translation_beam_size,
                        engine=cfg.settings.translation_engine)
        for lang in langs:
            if lang == target:
                continue
            sample = SAMPLES.get(lang)
            if not sample:
                print(f"{lang}: nessuna frase di prova")
                continue
            t0 = time.monotonic()
            out = tr.translate([sample], lang, target)[0]
            ok = out is not None
            bad += not ok
            print(f"{lang_name(lang):<11} {'OK ' if ok else 'ERR'} {time.monotonic() - t0:5.1f}s  {out or tr.unavailable}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="newsfeed", description="Digest giornaliero di notizie da feed RSS.")
    ap.add_argument("command", choices=["run", "fetch", "build", "check", "import-sources", "check-translation"])
    ap.add_argument("xlsx", nargs="?", help="(solo import-sources) foglio Excel con le fonti")
    ap.add_argument("-c", "--config", default="config.yaml", help="percorso del file di configurazione")
    ap.add_argument("-o", "--output", default="sources.yaml", help="(solo import-sources) file YAML da scrivere")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose or args.command != "check" else logging.ERROR,
                        format="%(levelname)s %(message)s")
    if not args.verbose:
        logging.getLogger("newsfeed.fetch").setLevel(logging.WARNING)

    if args.command == "import-sources":
        from .importer import import_sources
        if not args.xlsx:
            ap.error("import-sources richiede il percorso del file .xlsx")
        sources, skipped = import_sources(Path(args.xlsx), Path(args.output))
        by = {}
        for s in sources:
            by.setdefault(s["section"], []).append(s)
        print(f"{len(sources)} fonti scritte in {args.output}:")
        for sec, items in by.items():
            roles = {r: sum(1 for s in items if s["role"] == r) for r in ("news", "support", "aggregator")}
            print(f"  {sec:<12} {len(items):>3}  ({', '.join(f'{k}: {v}' for k, v in roles.items() if v)})")
        for sk in skipped:
            print(f"  saltata: {sk}")
        return 0

    cfg = load_config(args.config)
    if args.command == "check-translation":
        return cmd_check_translation(cfg)
    if args.command == "check":
        return cmd_check(cfg)
    if args.command == "fetch":
        cmd_fetch(cfg)
    elif args.command == "build":
        cmd_build(cfg)
    else:
        cmd_build(cfg, cmd_fetch(cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
