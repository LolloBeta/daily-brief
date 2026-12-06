"""Strutture dati e caricamento della configurazione."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Source:
    name: str
    section: str
    url: str
    outlet: str
    weight: float = 1.0
    paywall: bool = False
    lang: str = ""
    # free = articoli leggibili gratis; partial = paywall a consumo / misto; paywall = abbonamento;
    # unknown = dipende dall'articolo (aggregatori)
    access: str = "free"
    # news       = fonte normale;
    # support    = feed generalista ("Misto"): conferma la copertura di una storia ma non ne crea una da solo;
    # aggregator = feed che raccoglie più testate (Google News): la testata di ogni articolo è quella originale.
    role: str = "news"


ROLES = ("news", "support", "aggregator")
ACCESS = ("free", "partial", "paywall", "unknown")


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    rank: str = "coverage"            # "coverage" | "recency"
    priority: int = 0                 # spareggio quando una storia è coperta in egual misura da feed di sezioni diverse
    window_hours: float | None = None # finestra propria (es. analisi: 72 h); default = settings.window_hours
    max_stories: int | None = None    # default = settings.max_stories_per_section
    max_per_outlet: int | None = None # solo sezioni "recency": max storie della stessa testata (default settings)
    short: str | None = None          # etichetta breve per il menu (default = title)
    region: bool = False              # area geografica: riceve le storie di `regions_from` secondo il luogo
    hidden: bool = False              # sezione solo di origine (fonti), non mostrata: es. geopolitica


@dataclass
class Settings:
    site_title: str = "Daily brief"
    timezone: str = "Europe/Rome"
    window_hours: float = 30
    half_life_hours: float = 12
    similarity_threshold: float = 0.30
    cluster_coherence: float = 0.6
    max_stories_per_section: int = 25
    max_per_outlet_recency: int = 3   # analisi/istituzioni/dati: evita che una sola fonte (es. NBER) riempia la sezione
    retention_days: int = 10
    feed_entries: int = 14
    timeout_seconds: float = 20
    max_workers: int = 16
    base_url: str = ""
    sources_file: str = ""            # file YAML con l'elenco delle fonti (generato da `import-sources`)
    languages: list[str] = field(default_factory=list)  # es. ["en", "it"]; vuoto = tutte
    sidebar_section: str = ""         # sezione mostrata nella colonna laterale della prima pagina
    show_images: bool = True
    exclude_keywords: list[str] = field(default_factory=list)
    # --- traduzione ---
    translate: bool = True            # traduce titoli e sommari nella lingua di lettura
    display_language: str = "it"      # lingua in cui leggere titoli e articoli
    translate_links: bool = True      # i link agli articoli leggibili aprono la traduzione automatica (Google)
    keep_original_links_for: list[str] = field(default_factory=list)  # es. ["en"]: link diretti per queste lingue
    translation_beam_size: int = 2    # qualità/velocità del motore locale (1 = più veloce)
    deepl_monthly_budget: int = 450_000  # caratteri/mese da usare con DeepL (se c'è la chiave), poi motore locale
    deepl_scope: str = "headlines"    # "headlines" = solo titoli principali; "headlines+summaries" = anche i sommari
    hide_teaser_titles: bool = True
    # --- lettura nel sito ---
    site_password_env: str = "SITE_PASSWORD"  # variabile d'ambiente / secret con la password del sito
    full_text: bool = True            # con password: testo completo degli articoli gratuiti dentro il sito
    full_text_max: int = 400          # pagine di articoli scaricate per giro (le altre al giro dopo)
    lead_candidates: int = 3          # altre testate della stessa storia di cui misurare il testo (scelta della fonte)
    short_story_chars: int = 2500     # lunghezza media sotto cui una storia è "breve" (lancio d'agenzia, ~400 parole)
    exclude_topics: list[str] = field(default_factory=lambda: ["sport"])  # storie escluse per tema
    reports_section: str = "dati"     # dove vanno paper, report e statistiche di banche centrali e agenzie
    regions_from: str = "geopolitica" # le sue storie vengono distribuite nelle sezioni geografiche (region: true)
    reports_from: list[str] = field(default_factory=lambda: ["istituzioni"])  # sezioni da cui spostarli
    report_sources: list[str] = field(default_factory=list)  # fonti che pubblicano solo report (nome, anche parziale)
    pdf_max_mb: float = 15            # PDF più grandi non vengono scaricati
    pdf_max_pages: int = 20           # pagine lette per la sintesi
    library_per_day: int = 50         # pagine di sezione: max storie per sezione e per giorno (ultimi retention_days)
    section_page_size: int = 30       # storie per pagina nelle pagine di sezione
    translation_engine: str = "nllb"  # "nllb" (consigliato) o "argos"
    translation_time_budget: int = 1800  # secondi massimi di traduzione per giro; il resto al giro dopo
    github_repo: str = ""             # "utente/repository" per il pulsante "Aggiorna ora" (in Actions è automatico)   # nascondi gli articoli a pagamento il cui titolo da solo non dice la notizia


@dataclass
class Config:
    settings: Settings
    sections: list[Section]
    sources: list[Source]
    root: Path  # cartella del file di configurazione: tutti i percorsi sono relativi a questa

    @property
    def db_path(self) -> Path:
        return self.root / "data" / "news.db"

    @property
    def models_dir(self) -> Path:
        return self.root / "models"

    @property
    def archive_dir(self) -> Path:
        return self.root / "archive"

    @property
    def site_dir(self) -> Path:
        return self.root / "site"

    def section_ids(self) -> list[str]:
        return [s.id for s in self.sections]

    def section(self, sid: str) -> Section:
        return next(s for s in self.sections if s.id == sid)

    def window(self, sid: str) -> float:
        w = self.section(sid).window_hours if sid in self.section_ids() else None
        return w or self.settings.window_hours

    def max_stories(self, sid: str) -> int:
        return self.section(sid).max_stories or self.settings.max_stories_per_section

    def max_per_outlet(self, sid: str) -> int | None:
        sec = self.section(sid)
        if sec.rank != "recency":
            return None
        return sec.max_per_outlet or self.settings.max_per_outlet_recency


@dataclass
class Article:
    source: str
    outlet: str
    section: str
    title: str
    link: str
    summary: str
    published: datetime | None  # UTC, timezone-aware; None se il feed non la fornisce
    weight: float = 1.0
    paywall: bool = False
    image: str | None = None  # URL dell'immagine fornita dal feed (se presente)
    role: str = "news"
    lang: str = ""
    access: str = "free"
    title_en: str | None = None  # traduzione inglese del titolo, usata solo per il raggruppamento
    content: str = ""            # testo completo se il feed lo include (paragrafi separati da riga vuota)
    kind: str | None = None      # "report" (paper, rapporti) | "dati" (statistiche) | None (notizia); non salvato


def load_config(path: str | Path) -> Config:
    path = Path(path).resolve()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    known = set(Settings.__dataclass_fields__)
    s_raw = raw.get("settings") or {}
    unknown = set(s_raw) - known
    if unknown:
        raise ValueError(f"Impostazioni sconosciute in {path.name}: {sorted(unknown)}")
    settings = Settings(**s_raw)

    sections = [Section(**s) for s in raw.get("sections") or []]
    if not sections:
        raise ValueError("La configurazione deve definire almeno una sezione.")
    ids = {s.id for s in sections}
    for s in sections:
        if s.rank not in ("coverage", "recency"):
            raise ValueError(f"Sezione {s.id}: rank deve essere 'coverage' o 'recency'.")

    items = list(raw.get("sources") or [])
    if settings.sources_file:
        sf = path.parent / settings.sources_file
        items = list((yaml.safe_load(sf.read_text(encoding="utf-8")) or {}).get("sources") or []) + items
    langs = {l.lower() for l in settings.languages}

    sources = []
    for item in items:
        if item.get("enabled") is False:
            continue
        if item.get("section") not in ids:
            raise ValueError(f"Fonte {item.get('name')!r}: sezione {item.get('section')!r} non definita.")
        role = item.get("role", "news")
        if role not in ROLES:
            raise ValueError(f"Fonte {item.get('name')!r}: role deve essere uno di {ROLES}.")
        lang = str(item.get("lang", "")).lower()
        access = item.get("access") or ("paywall" if item.get("paywall") else "free")
        if access not in ACCESS:
            raise ValueError(f"Fonte {item.get('name')!r}: access deve essere uno di {ACCESS}.")
        if langs and lang and not (set(lang.split("/")) & langs):
            continue
        sources.append(
            Source(
                name=item["name"],
                section=item["section"],
                url=item["url"],
                outlet=item.get("outlet") or item["name"],
                weight=float(item.get("weight", 1.0)),
                paywall=access == "paywall",
                lang=lang,
                role=role,
                access=access,
            )
        )
    names = [s.name for s in sources]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise ValueError(f"Nomi delle fonti duplicati nella configurazione: {sorted(dup)}")
    if settings.sidebar_section and settings.sidebar_section not in ids:
        raise ValueError(f"sidebar_section {settings.sidebar_section!r} non è una sezione definita.")
    return Config(settings=settings, sections=sections, sources=sources, root=path.parent)
