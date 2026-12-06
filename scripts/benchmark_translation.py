"""Confronto fra modelli di traduzione NLLB sullo stesso campione di testi veri del database.

Uso (lo lancia il workflow "Confronto modelli di traduzione", a mano):
    python scripts/benchmark_translation.py --models 600M,1.3B --per-lang 40 --out bench

Per ogni lingua prende a caso (seme fisso) `per-lang` titoli e `per-lang // 2` sommari degli ultimi giorni, li
traduce in italiano con ciascun modello usando la stessa pipeline del sito (frasi, virgolettati, cinese via
inglese) senza cache, e misura il tempo. Produce:
  - bench/report.html: per ogni testo l'originale e le traduzioni come "A" e "B" in ordine casuale (confronto
    alla cieca: quale modello è quale è scritto in fondo, in una sezione chiusa); puoi segnare la migliore;
  - bench/risultati.csv: tutte le traduzioni;
  - riepilogo dei tempi nel log e nella pagina del workflow (GITHUB_STEP_SUMMARY).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import random
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from newsfeed.store import Store  # noqa: E402
from newsfeed.translate import NLLB_MODELS, NLLBEngine, Translator, lang_name  # noqa: E402

LANGS = ["zh", "ar", "ru", "ja", "fa", "uk", "tr", "de", "fr", "es", "en"]


def sample(db: Path, per_lang: int, seed: int = 7) -> list[dict]:
    conn = sqlite3.connect(db)
    rnd = random.Random(seed)
    out = []
    for lang in LANGS:
        rows = conn.execute("SELECT title, summary FROM articles WHERE lang = ? ORDER BY published DESC LIMIT 2000",
                            (lang,)).fetchall()
        cjk = lang in ("zh", "ja", "ko")  # stessa informazione in molti meno caratteri
        lo_t, lo_s, hi_s = (8, 30, 250) if cjk else (25, 80, 600)
        titles = [t for t, _ in rows if t and len(t) > lo_t]
        sums = [s for _, s in rows if s and lo_s < len(s) < hi_s]
        for t in rnd.sample(titles, min(per_lang, len(titles))):
            out.append({"lang": lang, "kind": "titolo", "text": t})
        for s_ in rnd.sample(sums, min(per_lang // 2, len(sums))):
            out.append({"lang": lang, "kind": "sommario", "text": s_})
    return out


def run_model(label: str, items: list[dict], models_dir: Path) -> tuple[dict[int, str], dict[str, float]]:
    engine = NLLBEngine(models_dir, repo=NLLB_MODELS[label])
    engine._load()  # scarica e carica fuori dal cronometro
    with Store(":memory:") as st:
        tr = Translator(st.conn, models_dir, engine="nllb", nllb=engine, time_budget=10 ** 6)
        res, secs = {}, {}
        for lang in LANGS:
            idx = [i for i, it in enumerate(items) if it["lang"] == lang]
            if not idx or lang == "it":
                continue
            t0 = time.monotonic()
            got = tr.translate([items[i]["text"] for i in idx], lang, "it")
            secs[lang] = time.monotonic() - t0
            for i, g in zip(idx, got):
                res[i] = g or ""
    return res, secs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="600M,1.3B")
    ap.add_argument("--per-lang", type=int, default=40)
    ap.add_argument("--db", default="data/news.db")
    ap.add_argument("--models-dir", default="models")
    ap.add_argument("--out", default="bench")
    a = ap.parse_args()
    labels = [m.strip() for m in a.models.split(",") if m.strip()]
    for m in labels:
        if m not in NLLB_MODELS:
            sys.exit(f"modello sconosciuto {m!r}: scegli fra {list(NLLB_MODELS)}")
    items = sample(Path(a.db), a.per_lang)
    if not items:
        sys.exit("nessun testo nel database: serve almeno un giro del workflow principale")
    print(f"Campione: {len(items)} testi in {len({i['lang'] for i in items})} lingue")

    results, timing = {}, {}
    for m in labels:
        print(f"Modello {m}…", flush=True)
        results[m], timing[m] = run_model(m, items, Path(a.models_dir))

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    chars = {lang: sum(len(it["text"]) for it in items if it["lang"] == lang) for lang in LANGS}
    # riepilogo tempi
    lines = ["| Lingua | testi | " + " | ".join(f"{m} (s)" for m in labels) + " | " +
             " | ".join(f"{m} (car/s)" for m in labels) + " |",
             "|---|---|" + "---|" * (2 * len(labels))]
    for lang in LANGS:
        n = sum(1 for it in items if it["lang"] == lang)
        if not n:
            continue
        lines.append(f"| {lang_name(lang)} | {n} | " +
                     " | ".join(f"{timing[m].get(lang, 0):.1f}" for m in labels) + " | " +
                     " | ".join(f"{chars[lang] / max(timing[m].get(lang, 1e-9), 1e-9):.0f}" for m in labels) + " |")
    tot = {m: sum(timing[m].values()) for m in labels}
    lines.append(f"| **Totale** | {len(items)} | " + " | ".join(f"**{tot[m]:.0f}**" for m in labels) + " | " +
                 " | ".join(f"**{sum(chars.values()) / max(tot[m], 1e-9):.0f}**" for m in labels) + " |")
    summary = "## Confronto modelli di traduzione\n\n" + "\n".join(lines) + "\n"
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(os.environ["GITHUB_STEP_SUMMARY"]).write_text(summary, encoding="utf-8")

    # CSV completo
    with open(out / "risultati.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["lingua", "tipo", "originale"] + labels)
        for i, it in enumerate(items):
            w.writerow([it["lang"], it["kind"], it["text"]] + [results[m].get(i, "") for m in labels])

    # report alla cieca (A/B in ordine casuale per riga)
    rnd = random.Random(11)
    rows, key = [], []
    for i, it in enumerate(items):
        order = labels[:]
        rnd.shuffle(order)
        cells = "".join(f'<td><label><input type="radio" name="r{i}" value="{chr(65 + k)}"> <b>{chr(65 + k)}</b></label> '
                        f'{html.escape(results[m].get(i, ""))}</td>' for k, m in enumerate(order))
        rows.append(f'<tr><td class="l">{html.escape(lang_name(it["lang"]))}<br><small>{it["kind"]}</small></td>'
                    f'<td class="o">{html.escape(it["text"])}</td>{cells}</tr>')
        key.append({"riga": i + 1, **{chr(65 + k): m for k, m in enumerate(order)}})
    page = f"""<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><title>Confronto traduzioni</title>
<style>body{{font:15px/1.45 Georgia,serif;margin:24px;max-width:1400px}}table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #ddd;padding:8px;vertical-align:top}}td.l{{font:12px Arial;color:#666;width:80px}}
td.o{{width:28%;color:#444}}th{{text-align:left;font:12px Arial;text-transform:uppercase;color:#666}}
#score{{position:sticky;top:0;background:#fff;padding:10px 0;font:14px Arial;border-bottom:2px solid #000}}</style>
</head><body><h1>Confronto traduzioni (alla cieca)</h1>
<p>Per ogni riga scegli la traduzione migliore. A e B sono assegnate a caso a ogni riga: quale modello è quale
lo trovi in fondo, ma guardalo solo dopo.</p>
<div id="score">Scelte: <span id="n">0</span> / {len(items)}</div>
<table><tr><th>Lingua</th><th>Originale</th>{"".join(f"<th>{chr(65 + k)}</th>" for k in range(len(labels)))}</tr>
{"".join(rows)}</table>
<details><summary>Soluzione e conteggio (solo alla fine)</summary><p id="res"></p></details>
<script>const KEY={json.dumps(key)};
function upd(){{const c={{}};let n=0;KEY.forEach((k,i)=>{{const v=document.querySelector('input[name=r'+i+']:checked');
if(v){{n++;c[k[v.value]]=(c[k[v.value]]||0)+1}}}});document.getElementById('n').textContent=n;
document.getElementById('res').textContent=Object.entries(c).map(([m,x])=>m+': '+x+' preferenze').join(' · ')||'nessuna scelta';}}
document.addEventListener('change',upd);</script></body></html>"""
    (out / "report.html").write_text(page, encoding="utf-8")
    print(f"Scritti {out / 'report.html'} e {out / 'risultati.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
