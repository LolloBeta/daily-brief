"""Importa l'elenco delle fonti da un foglio Excel e scrive `sources.yaml`.

Colonne lette (per nome, l'ordine non conta): Fonte, Sezione, Area, Focus, Accesso articoli, Lingua,
URL feed RSS, Tipo, Verifica, Note. Le righe vuote vengono ignorate.

Accesso (colonna "Accesso articoli"): Gratis / Gratis + extra → free (leggibile); Paywall parziale → partial;
Paywall → paywall; Dipende dalla fonte → unknown. Solo `free` conta come "leggibile per intero".

Regole di assegnazione (in quest'ordine):
  1. Sezione che contiene "modello"            → saltata (è un esempio da personalizzare, non un feed)
  2. Focus = "Statistiche e dati"               → sezione `dati`
  3. Tipo  = "Istituzione"                      → sezione `istituzioni`
  4. Tipo  = think tank / rivista / newsletter / blog / op-ed / centro di ricerca, o Focus = "Demografia"
                                                → sezione `analisi`
  5. Tipo  = "Aggregatore" (Google News per argomento)
                                                → role `aggregator`, sezione secondo l'Area
  6. Area  = "Misto"                            → role `support`: feed generalista che conferma la copertura
                                                  di una storia ma non ne crea una da solo (filtra cronaca, sport…)
  7. Area  = "Politica internazionale"/"Economia" → sezione `geopolitica`/`economia`
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ANALYSIS_TYPES = {
    "think tank", "rivista", "rivista online", "rivista / think tank", "rivista di geopolitica", "newsletter",
    "commenti / op-ed", "blog", "centro di ricerca", "dati / ricerca",
}
AREA_TO_SECTION = {"politica internazionale": "geopolitica", "economia": "economia", "misto": "geopolitica"}
REQUIRED = ["Fonte", "Sezione", "Area", "URL feed RSS", "Tipo"]
ACCESS_MAP = {  # colonna "Accesso articoli"
    "gratis": "free",
    "gratis + extra a pagamento": "free",
    "paywall parziale": "partial",
    "paywall": "paywall",
    "dipende dalla fonte": "unknown",
}


def _norm(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def classify(row: dict) -> tuple[str, str] | None:
    """Ritorna (sezione, role) oppure None se la riga va saltata."""
    sezione, area, focus, tipo = (_norm(row.get(k)).lower() for k in ("Sezione", "Area", "Focus", "Tipo"))
    if "modello" in sezione:
        return None
    if focus == "statistiche e dati":
        return "dati", "news"
    if tipo == "istituzione":
        return "istituzioni", "news"
    if tipo in ANALYSIS_TYPES or focus == "demografia":
        return "analisi", "news"
    if tipo == "aggregatore":
        return AREA_TO_SECTION.get(area, "geopolitica"), "aggregator"
    if area == "misto":
        return "geopolitica", "support"
    return AREA_TO_SECTION.get(area, "geopolitica"), "news"


def read_rows(xlsx: Path, sheet: str | None = None) -> list[dict]:
    from openpyxl import load_workbook  # dipendenza usata solo dall'import

    wb = load_workbook(xlsx, read_only=True, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = [_norm(h) for h in next(rows)]
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise ValueError(f"Colonne mancanti nel foglio {ws.title!r}: {missing}")
    out = [dict(zip(header, r)) for r in rows]
    return [r for r in out if _norm(r.get("Fonte")) and _norm(r.get("URL feed RSS"))]


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_sources(rows: list[dict]) -> tuple[list[dict], list[str]]:
    per_fonte = Counter(_norm(r["Fonte"]) for r in rows)
    sources, skipped, seen_urls = [], [], set()
    for r in rows:
        fonte, sezione, url = _norm(r["Fonte"]), _norm(r.get("Sezione")), _norm(r["URL feed RSS"])
        cls = classify(r)
        if cls is None:
            skipped.append(f"{fonte} — {sezione} (modello da personalizzare)")
            continue
        if url in seen_urls:
            skipped.append(f"{fonte} — {sezione} (URL duplicato)")
            continue
        seen_urls.add(url)
        section, role = cls
        outlet = re.sub(r"\s*\(via Google News\)\s*", "", fonte).strip()
        name = f"{fonte} — {sezione}" if per_fonte[fonte] > 1 and sezione else fonte
        sources.append({
            "name": name,
            "outlet": outlet,
            "section": section,
            "role": role,
            "url": url,
            "lang": _norm(r.get("Lingua")).lower(),
            "access": ACCESS_MAP.get(_norm(r.get("Accesso articoli")).lower(), "unknown"),
            "weight": 0.7 if role in ("support", "aggregator") else 1.0,
            "_note": " · ".join(x for x in (_norm(r.get("Tipo")), _norm(r.get("Verifica")), _norm(r.get("Note"))) if x),
        })
    return sources, skipped


def write_sources_yaml(sources: list[dict], path: Path, origin: str) -> None:
    lines = [
        f"# Generato da `python -m newsfeed import-sources {origin}` — non modificare a mano:",
        "# aggiorna il foglio Excel e rilancia l'import. Per escludere una fonte toglila dal foglio",
        "# (oppure aggiungi `enabled: false` alla sua riga qui, ma il prossimo import lo sovrascrive).",
        f"# {len(sources)} fonti. Commento sopra ogni fonte: tipo · verifica · note dal foglio.",
        "sources:",
    ]
    order = ["geopolitica", "economia", "istituzioni", "dati", "analisi"]
    for sec in order + sorted({s["section"] for s in sources} - set(order)):
        group = [s for s in sources if s["section"] == sec]
        if not group:
            continue
        lines.append(f"\n  # ===== {sec} ({len(group)}) =====")
        for s in group:
            if s["_note"]:
                lines.append(f"  # {s['_note']}")
            fields = [f"name: {_q(s['name'])}", f"outlet: {_q(s['outlet'])}", f"section: {s['section']}"]
            if s["role"] != "news":
                fields.append(f"role: {s['role']}")
            if s["lang"]:
                fields.append(f"lang: {_q(s['lang'])}")
            fields.append(f"access: {s['access']}")
            if s["weight"] != 1.0:
                fields.append(f"weight: {s['weight']}")
            fields.append(f"url: {_q(s['url'])}")
            lines.append("  - {" + ", ".join(fields) + "}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def import_sources(xlsx: Path, out: Path, sheet: str | None = None) -> tuple[list[dict], list[str]]:
    rows = read_rows(xlsx, sheet)
    sources, skipped = build_sources(rows)
    write_sources_yaml(sources, out, xlsx.name)
    return sources, skipped
