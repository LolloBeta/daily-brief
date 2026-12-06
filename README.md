# Daily Brief — digest giornaliero di politica internazionale ed economia

Ogni giorno scarica le notizie da **212 feed RSS in 15 lingue** (elenco in `fonti.xlsx`), traduce i titoli in
italiano, raggruppa gli articoli che parlano della stessa storia anche se sono in lingue diverse, li ordina per quante
testate indipendenti la coprono, separa quelli **leggibili per intero** da quelli **a pagamento (solo titolo)** e pubblica:

- una pagina impaginata come un quotidiano online (`site/index.html`), leggibile da telefono, chiara/scura automatica;
- un archivio dei giorni precedenti (`site/archive/`);
- un **feed Atom** (`site/feed.xml`) con un elemento al giorno, da aggiungere a un lettore RSS.

Sezioni: **Politica internazionale**, **Economia e mercati** (ordinate per copertura), **Analisi e approfondimenti**,
**Banche centrali e istituzioni**, **Dati e statistiche** (ordinate per orario).

---

## 1. Pubblicarlo su GitHub (consigliato)

Risultato: un indirizzo fisso tipo `https://tuonome.github.io/daily-brief/`, aggiornato da solo alle 06:17 e alle
17:17 (ora italiana invernale), senza tenere acceso il computer. Gratis. Serve un account GitHub; non serve git.

**Passo 1. Crea il repository**
1. Vai su <https://github.com/new>.
2. *Repository name*: `daily-brief` (o quello che vuoi: finirà nell'indirizzo).
3. Seleziona **Public**. GitHub Pages è gratuito solo per i repository pubblici; nota che anche `fonti.xlsx`
   sarà visibile.
4. Non spuntare nulla (né README, né .gitignore, né licenza). **Create repository**.

**Passo 2. Carica i file**
1. Nella pagina del repository vuoto clicca **uploading an existing file**.
2. Apri la cartella `newsfeed` estratta dallo zip, seleziona **tutto il contenuto** (Ctrl+A: anche la cartella
   `.github`) e trascinalo nella pagina. Devono finire nella radice del repository, non dentro una sottocartella
   `newsfeed/`.
3. In basso **Commit changes**.
4. Controlla che esista il file `.github/workflows/daily-brief.yml` (clicca su `.github` → `workflows`).
   Se manca (alcuni sistemi nascondono le cartelle che iniziano col punto): **Add file → Create new file**,
   come nome scrivi `.github/workflows/daily-brief.yml`, incolla il contenuto del file dallo zip, **Commit changes**.

**Passo 3. Attiva Pages e i permessi**
1. **Settings → Pages** → *Build and deployment* → *Source*: **GitHub Actions**.
2. **Settings → Actions → General** → *Workflow permissions*: **Read and write permissions** → **Save**.

**Passo 4. Imposta l'indirizzo nel config**
1. Apri `config.yaml` nel repository → icona matita (*Edit*).
2. Riga `base_url`: metti `"https://TUONOME.github.io/daily-brief/"` (il tuo nome utente e il nome del repo).
3. **Commit changes**.

**Passo 5. Primo avvio**
1. Scheda **Actions** → a sinistra **Daily brief** → **Run workflow** → **Run workflow**.
2. Dopo 1-3 minuti il giro diventa verde. Clicca sul giro: nel riquadro *deploy* c'è il link al sito.
3. Il sito è su `https://TUONOME.github.io/daily-brief/`, il feed su `…/feed.xml`.

**Passo 6 (facoltativo). Traduzioni migliori con DeepL**
Senza fare nulla, la traduzione usa un motore open source locale (Argos): gratis e senza limiti, qualità discreta.
Per titoli e sommari tradotti meglio: crea un account su <https://www.deepl.com/pro-api> (piano *API Free*,
500.000 caratteri al mese), copia la chiave (finisce con `:fx`), poi nel repository **Settings → Secrets and
variables → Actions → New repository secret**, nome `DEEPL_API_KEY`, valore la chiave. Il programma usa DeepL solo
per i testi mostrati in pagina e si ferma a `deepl_monthly_budget` (450.000) caratteri al mese, poi torna ad Argos.

**Passo 7 (consigliato). Sito privato e articoli da leggere nel sito**
**Settings → Secrets and variables → Actions → New repository secret**, nome `SITE_PASSWORD`, valore una password
a tua scelta (lunga: è l'unica protezione). Dal giro successivo:
- ogni pagina del sito è cifrata: chi la apre vede solo la richiesta di password; tu la inserisci una volta per
  dispositivo ("Ricorda su questo dispositivo");
- gli articoli gratuiti si leggono **dentro il sito**, in una pagina articolo (occhiello, titolo, catenaccio, testata,
  foto, testo), tradotti in italiano, con "originale" sotto ogni paragrafo per vedere il testo nella lingua di partenza.
Senza `SITE_PASSWORD` il sito resta pubblico e il testo degli articoli non viene mai scaricato né pubblicato.

**Passo 8 (facoltativo). Pulsante "Aggiorna ora" nel sito**
Il sito si aggiorna da solo ogni 8 ore (06:17, 14:17, 22:17 in inverno). In alto c'è "Aggiorna ora": senza
configurazione apre la pagina di GitHub dove premere *Run workflow*. Per avviare l'aggiornamento direttamente dal sito:
1. <https://github.com/settings/personal-access-tokens/new> → *Fine-grained token*; *Repository access*: **Only select
   repositories** → `daily-brief`; *Permissions → Repository permissions → Actions*: **Read and write**; scadenza a scelta.
2. Copia il token e salvalo come secret `DISPATCH_TOKEN` (come al passo 6).
Il token finisce solo dentro le pagine cifrate (serve la password per leggerlo) e permette soltanto di avviare,
annullare o rilanciare i workflow di questo repository. Senza `SITE_PASSWORD` non viene mai inserito nel sito.

**Passo 9 (facoltativo). Registro degli accessi**
Registra chi apre il sito: data e ora, pagine lette, dispositivo (codice casuale salvato nel browser, nessun
cookie), browser, indirizzo IP e città approssimativa. Gira su Cloudflare (Workers + database D1, piano gratuito,
nessun dominio). I dati si cancellano da soli dopo 90 giorni. Nella pagina di accesso compare un avviso per i visitatori.
1. Account gratuito su cloudflare.com.
2. Token API: Profilo → API Tokens → Create token → modello *Edit Cloudflare Workers*; nella Account policy
   aggiungi **D1 → Edit** e scegli il tuo account; elimina la Zone policy (senza dominio non serve); scadenza 1 anno.
3. Secret su GitHub: `CLOUDFLARE_API_TOKEN` (il token), `CLOUDFLARE_ACCOUNT_ID` (lo trovi in Workers & Pages, a
   destra) e `ADMIN_PASSWORD` (una password tua, diversa da quella del sito: protegge la pagina degli accessi).
4. Al giro successivo il workflow pubblica il registro (`worker/`) e il sito invia gli accessi.
   La pagina riservata è `…/daily-brief/accessi/`: riepilogo, dispositivi (con un nome che scrivi tu),
   accessi per giorno, pagine più lette, ultimi accessi, **Scarica CSV**, ed "Escludi questo dispositivo".
In alternativa i dati si vedono anche dal pannello Cloudflare: Storage & databases → D1 → daily-brief-accessi.

**Se qualcosa va storto**
- Giro rosso sul passo *Archivia il digest* → permessi del passo 3.2 non salvati.
- Giro rosso su *deploy* → Source di Pages non impostata su "GitHub Actions" (passo 3.1).
- La pagina mostra in fondo "Fonti non raggiunte": sono feed che da GitHub non rispondono (URL cambiato, sito che
  blocca i server). Correggili o toglili dal foglio (sezione 3). Il resto funziona comunque.
- Gli orari pianificati di GitHub possono slittare di qualche minuto, a volte di più nelle ore di punta.
- Il primo giro dura di più: scarica i modelli di traduzione (stima ~100 MB per lingua, 15 modelli). Dal secondo
  giro sono nella cache. Nel log del passo *Scarica feed, traduci…* la riga `Traduzioni:` dice quanti testi sono
  stati tradotti, quanti presi dalla cache e quali lingue non erano disponibili.

Dove finiscono i dati: `data/news.db` (database degli articoli) vive nella cache di GitHub Actions;
`archive/AAAA-MM-GG.json.gz` (un file compresso per giorno) viene salvato nel repository a ogni giro. Il commit quotidiano
evita anche che GitHub disattivi i workflow pianificati dopo 60 giorni senza attività.

---

## 2. Usarlo sul tuo computer

Serve Python ≥ 3.10.

```bash
cd newsfeed
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt

python -m newsfeed check          # stato di ogni feed: HTTP, n. articoli, età dell'ultimo articolo
python -m newsfeed run            # scarica, raggruppa, genera il sito in site/
```
Poi apri `site/index.html` nel browser.

| comando | cosa fa |
|---|---|
| `run` | `fetch` + `build` |
| `fetch` | scarica i feed e salva gli articoli in `data/news.db` |
| `build` | costruisce il digest e rigenera il sito |
| `check` | diagnostica dei feed (exit code 1 se almeno un feed è rotto) |
| `import-sources fonti.xlsx` | rigenera `sources.yaml` dal foglio Excel |
| `check-translation` | scarica i modelli e traduce una frase di prova per ogni lingua delle fonti |

---

## 3. Le fonti: `fonti.xlsx` → `sources.yaml`

Il foglio è la fonte di verità. Per aggiungere, togliere o correggere un feed:
1. modifica `fonti.xlsx` (stesse colonne: Fonte, Sezione, Area, Focus, Accesso articoli, Lingua, URL feed RSS, Tipo…);
2. `python -m newsfeed import-sources fonti.xlsx` → riscrive `sources.yaml`;
3. `python -m newsfeed check`;
4. su GitHub: carica `fonti.xlsx` e `sources.yaml` aggiornati (*Add file → Upload files*, sovrascrivono i vecchi).

Come ogni riga viene assegnata (in quest'ordine):

| condizione nel foglio | sezione | ruolo |
|---|---|---|
| Sezione contiene "modello" | saltata (è un esempio da personalizzare) | — |
| Focus = Statistiche e dati | Dati e statistiche | normale |
| Tipo = Istituzione | Banche centrali e istituzioni | normale |
| Tipo = think tank, rivista, newsletter, blog, op-ed, centro di ricerca; o Focus = Demografia | Analisi e approfondimenti | normale |
| Tipo = Aggregatore (Google News per argomento) | secondo l'Area | **aggregator** |
| Area = Misto | — | **support** |
| Area = Politica internazionale / Economia | Politica internazionale / Economia e mercati | normale |

Esito sull'attuale foglio (213 righe): 80 politica internazionale (di cui 21 *support*), 45 economia,
51 analisi, 25 istituzioni, 11 dati; 1 riga saltata (la ricerca Google News "modello").

Accesso (colonna "Accesso articoli"): Gratis e "Gratis + extra a pagamento" → **leggibile** (142 feed);
Paywall parziale (46), Paywall (22) e "Dipende dalla fonte" (2) → **solo titolo**. Il paywall parziale (NYT,
Repubblica, El País…) a volte lascia leggere: è classificato "solo titolo" per prudenza, il link funziona comunque.

**Ruoli**
- **support** — feed generalisti (La Stampa, Il Fatto, Il Post "tutto", Axios, Japan Times…). Contano come
  conferma: se una storia è già coperta da un feed di sezione, aggiungono una testata al conteggio; da soli **non
  creano storie**. Così cronaca, sport e spettacolo restano fuori senza filtri a parole chiave.
- **aggregator** — Google News per argomento: ogni articolo viene attribuito alla testata originale
  (elemento `<source>` del feed), non a "Google News".
- Tutti i feed `news.google.com` (Reuters, AP, think tank senza feed proprio): il suffisso " - Testata" del titolo
  viene tolto prima del confronto; questi feed non hanno sommario né immagine.

Peso nel punteggio: 1.0 per i feed normali, 0.7 per support e aggregator. Più feed della stessa testata
(es. FT World/Markets/Global Economy) contano **una volta**.

Lingue: inglese 137 feed, italiano 30, tedesco 10, russo 7, francese 6, cinese 4, spagnolo 4, polacco 3,
giapponese 3, arabo 2, ucraino, persiano, ebraico, turco, portoghese 1 ciascuno. Per tenerne solo alcune:
`languages: ["en", "it", "de"]` in `config.yaml`.

---

## 3bis. Traduzione e leggibilità

**Titoli e sommari.** Tutti i titoli e i sommari mostrati sono in italiano (`display_language: it`). Passando il
mouse su un titolo tradotto compare l'originale ("Originale in tedesco: …"). Nell'elenco "+ Fonti" ogni articolo
ha la sigla della lingua (DE, RU, ZH…) e il simbolo € se è a pagamento.

**Raggruppamento tra lingue.** Prima del raggruppamento ogni titolo non inglese viene tradotto in inglese (solo per
uso interno): così "Waffenruhe-Gespräche…" (Tagesschau) e "Ceasefire talks…" (BBC) finiscono nella stessa storia e
contano come due testate.

**Leggibili e solo titolo.**
- Una storia è *leggibile* se almeno una testata che la riporta è gratuita: il titolo e "Leggi in italiano →"
  portano a quell'articolo (preferendo, a parità, quelli già in italiano, poi in inglese).
- Altrimenti è *solo titolo*: finisce nel riquadro grigio "Solo titolo" in fondo alla sezione (o in "In breve"),
  con testata, lingua e simbolo €. Le storie solo titolo il cui titolo **non dice la notizia** vengono scartate:
  domande ("…?"), titoli teaser ("Why…", "How…", "Inside…", "Opinion:", "Live:", "Podcast"…) o con meno di 4
  parole significative (`hide_teaser_titles: false` per tenerle).
- Apertura, spalla e "Ultime ore" mostrano solo storie leggibili.
- Titoli che non sono notizie ("AP News Search", "On Our Radar", "Newsletter"…: meno di 3 parole significative
  in inglese) vengono scartati.
- Nelle sezioni ordinate per orario ogni fonte occupa al massimo 3 posti (`max_per_outlet_recency`): senza questo
  limite, nel primo giro reale la sezione Analisi era fatta per metà da NBER e per metà da Crisis Group.

**Articolo tradotto al clic.** Per gli articoli leggibili non in italiano, "Leggi in italiano →" apre la pagina
originale tradotta al volo da Google Traduttore (`translate.google.com/translate?sl=<lingua>&tl=it&u=<url>`); accanto
c'è sempre il nome della testata, la lingua di partenza ("tradotto dal tedesco", "dall'arabo"…) e il link "originale". È la traduzione automatica dell'intera
pagina: fedele alla struttura e al contenuto dell'originale, ma con gli errori tipici della traduzione automatica (nomi
propri, cifre, sfumature): per un passaggio che conta, verifica sull'originale.
Perché non una traduzione fatta dal programma e salvata nel sito: il sito è pubblico, e ripubblicare il testo
completo (anche tradotto) di articoli altrui violerebbe il diritto d'autore delle testate. Con il link la traduzione
avviene solo quando la apri tu, e il testo resta sul sito della testata.
Per leggere certe lingue senza traduzione: `keep_original_links_for: ["en"]`.

**Motori.** *NLLB-200* (predefinito, `translation_engine: nllb`): modello di Meta, versione distillata da 600M
parametri, quantizzata int8 per CTranslate2 (~600 MB, da Hugging Face, poi in cache). Traduce **direttamente** fra
200 lingue (tedesco→italiano senza passare dall'inglese) e nei benchmark pubblicati è vicino a OPUS-MT su EN-FR/ES e
nettamente meglio dei modelli Argos sulle lingue con alfabeti diversi. Licenza CC-BY-NC 4.0: uso personale, non
commerciale. Le traduzioni già fatte con Argos vengono rifatte con NLLB. Ogni giro traduce al massimo per
`translation_time_budget` secondi (30 min), in ordine di priorità: prima pagina, poi sezioni dal giorno più recente, poi
i testi completi; il resto al giro dopo. *Argos* resta come riserva se NLLB non è disponibile. *DeepL* (facoltativo,
passo 6 della sezione 1): migliore, usato per i titoli principali (`deepl_scope: headlines`) entro il budget
mensile. Nel primo giro reale titoli e sommari principali da tradurre erano ~20.000 caratteri per giro: con i sommari
(`headlines+summaries`) il piano gratuito da 500.000 caratteri/mese non basterebbe. Ogni traduzione è salvata
nel database: un titolo già visto non viene ritradotto.

---

## 3quinquies. Pagine di sezione e pagine interne

- **Menu**: Prima pagina, Mondo, Economia, Analisi, Banche centrali, Dati. Ogni sezione ha una pagina in stile
  quotidiano con **tutte le storie degli ultimi `retention_days` (10) giorni**, dalla più recente, divise per giorno:
  occhiello, titolo, catenaccio, firma (testata · data · n. testate), foto a destra; a lato "Le più riprese".
  Al massimo `library_per_day` (50) storie per sezione e per giorno; `section_page_size` (30) per pagina.
- **Ogni storia ha la sua pagina interna** (con `SITE_PASSWORD`), anche quelle a pagamento o di siti che bloccano
  la lettura automatica. Il testo completo viene, in ordine: dal feed stesso, se lo include (nessuna richiesta in più);
  dalla pagina dell'articolo (solo gratuiti, rispettando robots.txt, max `full_text_max` nuove per giro); altrimenti la
  pagina mostra titolo e sommario tradotti e **dice perché** il testo non c'è (robots.txt, 403, paywall, PDF…).
  In fondo: le altre testate con titolo e sommario tradotti.
- Alcune testate (es. France 24, alcuni siti russi) bloccano i programmi automatici o lo chiedono con robots.txt: per
  quelle il testo completo nel sito non è possibile senza aggirare il blocco, cosa che il programma non fa.

## 3septies. Temi esclusi

`exclude_topics: [sport]` (predefinito): alcuni feed generalisti mescolano sport e politica. Una storia è esclusa
se titolo e sommario (originale, traduzione italiana e inglese) totalizzano almeno 3 punti: 2 per termine
inequivocabile (NBA, Champions League, tennis, Formula 1…), 1 per termine sportivo generico (partita, squadra,
semifinale…), 1 per un risultato tipo "102-88". Un solo termine non basta: "FIFA" in una notizia politica resta.
Il log riporta quante storie sono state escluse. Per disattivarlo: `exclude_topics: []`.

## 3sexies. Report, fonte più completa, editoriali

- **Report e statistiche → sezione Dati.** Paper, rapporti e bollettini di banche centrali e agenzie (riconosciuti
  dalla fonte in `report_sources`, dall'indirizzo — `/working-paper/`, `.pdf`, `/publications/` — o dal titolo —
  "Working Paper", "Bollettino", "Monatsbericht"…) escono da "Banche centrali" e vanno in "Dati e statistiche" con
  l'etichetta **Analisi**; i comunicati statistici hanno l'etichetta **Dati**. In "Banche centrali" restano
  decisioni, comunicati e discorsi. Avvisi di routine (concorsi, cambi di riferimento, autorizzazioni a fusioni)
  vengono scartati.
- **Sintesi dai PDF.** Per i report la pagina interna mostra l'abstract o la sezione "Sintesi / Key findings /
  Zusammenfassung…" del PDF (o i primi paragrafi veri, saltando copertina, avvertenze, JEL), tradotta, con l'avviso
  che non è il testo integrale. Al massimo `pdf_max_mb` (15) MB e `pdf_max_pages` (20) pagine lette; robots.txt
  rispettato. Se la pagina del report è solo una scheda, si segue il PDF collegato dallo stesso sito.
- **Fonte più completa.** Per le storie con più testate si misura il testo di altre `lead_candidates` (3) testate
  gratuite. Una fonte diventa la principale se è almeno 1,5 volte (e 1500 caratteri) più lunga di quella di default,
  o se è l'unica leggibile nel sito; italiano e inglese hanno un vantaggio (×1,25 e ×1,1). La pagina lo dice.
- **Tipo di storia** (occhiello): *Breve* se la media dei testi è sotto `short_story_chars` (2500 caratteri, ~400
  parole: va bene il lancio d'agenzia), *Approfondimento* se il testo principale è lungo, *Commento* se è un
  editoriale, *Analisi*/*Dati* per i report. Tempo di lettura a ~200 parole/minuto.
- **Editoriali**: indirizzo o titolo (/opinion/, /commento/, "Kommentar"…) oppure analisi del testo (en, it, de, fr,
  es; ≥250 parole): prima persona + 1,5 × espressioni prescrittive + 2 × domande − verbi di attribuzione, per 1000
  parole, escluse le citazioni; soglia 8. Un editoriale non diventa la fonte di una notizia. Il log di ogni giro
  riporta la distribuzione dei punteggi ("Punteggio editoriale…") per tarare la soglia.

## 3quater. Lettura nel sito

Attiva solo con `SITE_PASSWORD` (passo 7). Per ogni storia leggibile in pagina (fino a `full_text_max`, 80):
1. si controlla `robots.txt` del sito: se vieta i programmi automatici, l'articolo resta un link esterno;
2. si scarica la pagina (una sola richiesta, nessun tentativo di aggirare paywall o blocchi) e se ne estrae il testo
   con *trafilatura*; se il testo è più corto di 600 caratteri (anteprima, muro dei cookie) resta un link esterno;
3. il testo è tradotto paragrafo per paragrafo col motore locale (la traduzione resta in cache);
4. la pagina articolo viene cifrata come il resto del sito.

Il testo degli articoli sta solo nel database (cache di GitHub Actions) e, cifrato, nel sito: non finisce mai nel
repository. Restano pubblici, come prima, l'archivio `archive/*.json.gz` (titoli e sommari dei feed) e `feed.xml`.
Il link "Traduzione Google" in cima a ogni articolo resta come alternativa: per le lingue dove il motore locale è debole
(cinese, giapponese, arabo, persiano, ebraico) di solito traduce meglio.

Cifratura: AES-256-GCM, chiave ricavata dalla password con PBKDF2-SHA256 a 600.000 iterazioni; la pagina viene decifrata
nel browser (Web Crypto). Sul dispositivo si salva la chiave ricavata, non la password. Il "sale" è in
`archive/salt.txt` (pubblico per costruzione). Per cambiare password basta cambiare il secret.

## 3ter. Tempi e peso della pagina

**Le immagini non pesano sullo scaricamento.** Il programma non scarica nessuna immagine: legge solo l'indirizzo che
il feed stesso contiene. Le immagini le carica il tuo browser quando apri la pagina, direttamente dai siti delle
testate, e solo quelle visibili (`loading="lazy"`).

Peso della pagina (misurato sulla simulazione con 212 fonti; immagini stimate a ~80 KB l'una):

| cosa | peso |
|---|---|
| HTML (compresso gzip da GitHub Pages) | ~12 KB (77 KB non compresso) |
| font (solo la prima visita, poi in cache) | ~186 KB |
| immagini nella prima schermata (~5) | ~400 KB |
| tutte le immagini scorrendo la pagina (~15) | ~1,2 MB |

Tempo di trasferimento (dati / banda; aggiungi ~0,2–0,5 s per aprire le connessioni ai siti delle immagini):

| connessione | prima schermata (~0,6 MB) | pagina intera (~1,4 MB) | senza immagini (~0,2 MB) |
|---|---|---|---|
| fibra 100 Mbit/s | < 0,1 s | ~0,1 s | < 0,1 s |
| ADSL 10 Mbit/s | ~0,5 s | ~1,1 s | ~0,2 s |
| 4G buono 20 Mbit/s | ~0,25 s | ~0,6 s | < 0,1 s |
| 4G debole / 3G 2 Mbit/s | ~2,4 s | ~5,6 s | ~0,8 s |

Durata di un giro (stime, da verificare con i log del primo giro):

| fase | su GitHub Actions | sul tuo computer |
|---|---|---|
| scaricare i 212 feed (~15–30 MB in tutto, 16 in parallelo) | 20–60 s: conta la lentezza dei server, non la banda | 30–90 s (fibra) · 1–2 min (4G) |
| modelli di traduzione, **solo la prima volta** (~1,5 GB stimati) | 1–5 min | ~2 min (100 Mbit/s) · ~10 min (20 Mbit/s) · ~20 min (10 Mbit/s) |
| tradurre i titoli (CPU, non dipende dalla connessione) | primo giro 1–3 min, poi 20–60 s (solo i titoli nuovi) | simile, dipende dal processore |
| raggruppare e generare il sito | < 1 s (misurato) | < 1 s |

---

## 4. Come funziona

### Raggruppamento in storie
Ogni articolo diventa un insieme di token (titolo + prime 25 parole del sommario), dopo:
- rimozione di stopword (inglese, italiano, tedesco, francese);
- normalizzazioni: `Federal Reserve → fed`, `Beijing/Chinese → china`, `US/U.S./American → usa`, `UK/British → gbr`,
  `EU/European → eunion`, `holds/unchanged/steady → hold`, `talks/negotiations → talk`… (`PHRASES` e `SYNONYMS`
  in `newsfeed/cluster.py`). Le sigle maiuscole vengono riconosciute prima del minuscolo ("US" ≠ "us").

Similarità: coseno tra vettori binari pesati IDF,

$$\text{sim}(A,B)=\frac{\sum_{t\in A\cap B}\text{idf}(t)^2}{\sqrt{\sum_{t\in A}\text{idf}(t)^2\;\sum_{t\in B}\text{idf}(t)^2}},\qquad \text{idf}(t)=\ln\!\left(1+\frac{N}{\text{df}(t)}\right)$$

calcolata sui soli titoli (se condividono ≥ 2 token) e su titolo+sommario; vale la maggiore. Sopra la soglia
(`similarity_threshold`, 0.30) c'è un arco tra i due articoli. Poi:

1. **Veti**: mai uniti due titoli che nominano banche centrali diverse ("Fed holds rates" / "ECB holds rates") o
   paesi diversi senza nessuno in comune ("UK inflation falls" / "US inflation falls"; l'UE conta come paese).
2. **Unione per similarità decrescente con controllo di coerenza**: due gruppi già formati si uniscono solo se i
   loro centroidi hanno coseno ≥ `cluster_coherence` × soglia (0.6 × 0.30). Senza questo, con migliaia di
   articoli, si formano catene A≈B≈C≈D con A e D estranei.
3. **Sommari boilerplate** (lo stesso testo su ≥ 3 articoli della stessa fonte) ignorati.
4. Le sezioni ordinate per orario (analisi, istituzioni, dati) sono raggruppate a parte e solo per titoli quasi
   identici (soglia 0.6): un comunicato o un'analisi non viene assorbito da una storia di cronaca.

**Qualità misurata** (test in `tests/test_pipeline.py`):

| prova | risultato |
|---|---|
| 26 titoli etichettati a mano, senza sommario: 10 coppie "stessa storia" e distrattori con parole in comune | precisione 1.00 (8/8 coppie unite corrette), recall 0.80 (8/10) |
| 3.000-4.500 testi casuali con vocabolario a distribuzione di Zipf (stress test per le catene) | gruppo più grande: 3 articoli (552 senza il controllo di coerenza) |
| 9 titoli diversi sulla stessa decisione della Fed + 3 distrattori | ≥ 6 uniti, nessun intruso |
| 175 feed simulati, ~900 articoli | intero giro (raggruppamento + sito) in < 1 s; lo scaricamento dipende dalla rete |

Precisione = quota delle coppie unite che sono davvero la stessa storia; recall = quota delle coppie vere che
vengono unite. Sono campioni piccoli: indicano l'ordine di grandezza. Gli errori restano visibili: ogni storia ha
"+ Fonti (N)" con i titoli originali di tutte le testate.

### Ordinamento
Sezioni "per copertura":

$$\text{score} = \Big(\sum_{\text{testate distinte}} w_{\text{testata}}\Big)\cdot 0.5^{\,h/12}$$

con *h* = ore dall'articolo più recente della storia. Esempi con pesi 1:

| storia | calcolo | score |
|---|---|---|
| 5 testate, ultimo articolo 6 h fa | 5 × 0.5^0.5 | 3.54 |
| 2 testate, 2 h fa | 2 × 0.5^(1/6) | 1.78 |
| 1 testata, 1 h fa | 1 × 0.5^(1/12) | 0.94 |
| 2 testate, 20 h fa | 2 × 0.5^(5/3) | 0.63 |

Ogni storia va nella sezione con più peso tra i suoi articoli (i feed *support* non votano); a parità vince la
`priority` più alta. Sezioni "per orario": le più recenti, ognuna con la sua finestra (`window_hours`: analisi 72 h,
istituzioni e dati 48 h, notizie 30 h).

### Impaginazione
- masthead centrato (nome, data, statistiche del giro, menu delle sezioni in maiuscoletto);
- **prima pagina**: apertura con immagine grande, due storie di spalla, colonna "In breve" (6 storie) e ultime
  notizie della `sidebar_section` (istituzioni);
- **Ultime ore**: le 4 storie più recenti non ancora in pagina;
- sezioni per copertura: 4 schede con immagine + elenco a due colonne; sezioni per orario: cronologia.

Ogni storia compare una sola volta. Font incluse (Source Serif 4, Libre Franklin; SIL Open Font License, in
`newsfeed/static/fonts/`). Immagini: quelle fornite dai feed, caricate dal sito della testata; se mancano o non si
caricano la scheda passa al solo testo (`show_images: false` le disattiva). Colori: variabili CSS in
`newsfeed/render.py` (`--red`, `--ink`, `--paper`…).

---

## 5. Parametri (`config.yaml`)

`window_hours` (30), `half_life_hours` (12), `similarity_threshold` (0.30: alzala se vedi storie diverse unite,
abbassala se vedi doppioni), `cluster_coherence` (0.6), `max_stories_per_section` (15), `languages`,
`exclude_keywords` (es. `["calcio", "serie a"]`), `sidebar_section`, `show_images`, `base_url`.
Per sezione: `rank` (coverage/recency), `priority`, `window_hours`, `max_stories`.

## Struttura

```
config.yaml                  parametri e sezioni
fonti.xlsx                   elenco delle fonti (modificabile)
sources.yaml                 generato da fonti.xlsx con import-sources
newsfeed/
  fetch.py                   download parallelo, parsing, Google News, immagini
  store.py                   database SQLite
  cluster.py                 tokenizzazione, similarità, raggruppamento, ranking
  digest.py                  digest giornaliero → archive/AAAA-MM-GG.json
  render.py                  sito HTML + feed Atom
  importer.py                foglio Excel → sources.yaml
  translate.py               traduzione (Argos locale, DeepL facoltativo), cache, link Google Traduttore
  fulltext.py                testo completo degli articoli gratuiti (robots.txt, trafilatura, cache)
  classify.py                report → Dati, editoriali, fonte più completa, tipo di storia
  access.py                  registro accessi: segnale dalle pagine, pagina riservata accessi/
  pages.py                   pagine interne: testo dal feed o dalla pagina, oppure sommario con il motivo
  crypto.py                  cifratura delle pagine e pagina di accesso con password
  vendor/apply_bpe.py        tokenizzatore BPE per alcuni modelli Argos (licenza MIT)
  static/fonts/              font incluse e licenze
.github/workflows/           esecuzione pianificata + GitHub Pages
tests/test_pipeline.py       38 test + tests/test_classify.py 7 (pytest; uno apre il sito cifrato in un browser vero, se c'è playwright)
```

Test: `pip install pytest && python -m pytest -q`.

## Limiti noti

- **Traduzione non ancora provata con i modelli veri**: i modelli si scaricano da argos-net.com, che non era
  raggiungibile dall'ambiente in cui è stato scritto il codice. Il codice ripete passo per passo quello della libreria
  argostranslate ed è testato con un motore finto; la prova vera è il primo giro (o `python -m newsfeed
  check-translation`). Se una lingua non si traduce, i suoi titoli restano in originale e il resto funziona.
- La qualità di Argos è discreta per tedesco, francese, spagnolo, russo; più debole per giapponese, cinese, arabo,
  persiano ed ebraico, e il passaggio per l'inglese verso l'italiano perde qualche sfumatura. DeepL è nettamente meglio.
- Il proxy di Google Traduttore non è un servizio garantito: alcuni siti (paywall, banner dei cookie, protezioni
  anti-bot) non si aprono tradotti. C'è sempre il link "originale".
- I feed "Feed di terzi" (RSSHub, AnyFeeder, wor.jp per Caixin, Quotidiano del Popolo, Nikkei) non sono ufficiali e
  possono smettere di funzionare.

- Gli URL dei feed vengono dal foglio: la colonna *Verifica* dice come sono stati controllati. Quelli
  "Pattern documentato" (Google News) e "Feeder.co" non sono stati scaricati direttamente: il primo `check`
  dirà quali rispondono davvero.
- Google News può limitare le richieste dai server di GitHub; in quel caso quei feed compaiono tra le fonti non
  raggiunte.
- Paywall: FT, Economist, WSJ, Bloomberg danno titolo e sommario; l'articolo richiede l'abbonamento.

## Da fare (proposte)

- **Cernita delle notizie**: un modo per scegliere cosa vedere (segnare storie come lette o non interessanti,
  temi o testate da mettere in primo piano o nascondere).
- **Propaganda e fonti dubbie**: etichetta oggettiva per i media controllati da governi ("Media di Stato ·
  Russia"); un media di Stato non diventa la fonte principale se ce n'è un'altra; avviso quando una storia è
  riportata solo da media governativi.
- **Logo e icona**: icona per la scheda del browser e per la schermata Home del telefono, anteprima nei link condivisi.
- **Siti a pagamento**: solo canali legittimi per uso personale (feed per abbonati, newsletter ricevute via email).
- **Ultim'ora**: un giro leggero ogni ora (solo titoli delle agenzie: ANSA, Reuters, AP; eventualmente account
  scelti su Bluesky, che ha un'API aperta e gratuita) per una striscia "Ultim'ora" in cima al sito. X no: i suoi
  termini vietano lo scraping e l'API ufficiale è a pagamento per ogni post letto.
- **Fonti senza feed** (es. Pagella Politica): leggere l'elenco degli articoli dalla pagina del sito (rispettando
  robots.txt) per avere anche il testo completo; oggi arrivano via Google News, solo titolo e sommario.
- **Dominio** (facoltativo, ~10 €/anno) per un indirizzo più semplice.
- **Traduzione**: valutare un modello più grande (NLLB 1.3B) per cinese, arabo e russo, se i tempi del giro lo permettono.

