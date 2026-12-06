#!/usr/bin/env bash
# Pubblica il registro degli accessi su Cloudflare (Workers + D1) e scrive l'indirizzo in $GITHUB_OUTPUT (endpoint=…).
# Senza CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID non fa nulla: il sito funziona lo stesso, senza registro.
# Richiede un token con i permessi del modello "Edit Cloudflare Workers" + D1 Edit.
set -euo pipefail
out() { [ -n "${GITHUB_OUTPUT:-}" ] && echo "$1" >> "$GITHUB_OUTPUT" || echo "$1"; }

if [ -z "${CLOUDFLARE_API_TOKEN:-}" ] || [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
  echo "Registro accessi: CLOUDFLARE_API_TOKEN/CLOUDFLARE_ACCOUNT_ID non impostati, salto."
  exit 0
fi
export CI=true WRANGLER_SEND_METRICS=false
cd "$(dirname "$0")/../worker"
API="https://api.cloudflare.com/client/v4/accounts/${CLOUDFLARE_ACCOUNT_ID}"
AUTH=(-H "Authorization: Bearer ${CLOUDFLARE_API_TOKEN}" -H "Content-Type: application/json")
# configurazione generata accanto all'originale (stessa cartella, per i percorsi relativi) ma non tracciata da git:
# la copia di lavoro resta pulita e il commit dell'archivio non si blocca
CONF=".wrangler.gen.toml"
cp wrangler.toml "$CONF"
WR=(npx --yes wrangler@4)
WC=(-c "$CONF")
NAME="daily-brief-accessi"

# 1) sottodominio workers.dev dell'account (si crea al primo giro)
sub=$(curl -fsS "${AUTH[@]}" "$API/workers/subdomain" 2>/dev/null \
      | python3 -c 'import json,sys; print((json.load(sys.stdin).get("result") or {}).get("subdomain") or "")' || true)
if [ -z "$sub" ]; then
  want="dailybrief-${CLOUDFLARE_ACCOUNT_ID:0:6}"
  echo "Registro accessi: creo il sottodominio ${want}.workers.dev"
  sub=$(curl -fsS -X PUT "${AUTH[@]}" "$API/workers/subdomain" --data "{\"subdomain\":\"${want}\"}" \
        | python3 -c 'import json,sys; print((json.load(sys.stdin).get("result") or {}).get("subdomain") or "")')
fi
[ -n "$sub" ] || { echo "Registro accessi: sottodominio workers.dev non disponibile"; exit 1; }

# 2) database D1 (si crea al primo giro) e tabelle
db_id() { "${WR[@]}" d1 list --json 2>/dev/null | python3 -c '
import json,sys
for d in json.load(sys.stdin):
    if d.get("name") == sys.argv[1]: print(d.get("uuid") or d.get("database_id") or ""); break' "$NAME"; }
id=$(db_id || true)
if [ -z "$id" ]; then
  echo "Registro accessi: creo il database D1 ${NAME}"
  "${WR[@]}" d1 create "$NAME" >/dev/null
  id=$(db_id)
fi
[ -n "$id" ] || { echo "Registro accessi: database D1 non trovato"; exit 1; }
sed -i "s/__D1_ID__/${id}/" "$CONF"
"${WR[@]}" d1 execute "$NAME" "${WC[@]}" --remote --file schema.sql >/dev/null

# 3) pubblicazione: il sito ammesso è quello di GitHub Pages del proprietario del repository
owner=$(echo "${GITHUB_REPOSITORY:-lollobeta/x}" | cut -d/ -f1 | tr '[:upper:]' '[:lower:]')
"${WR[@]}" deploy "${WC[@]}" --var "ALLOWED_ORIGIN:https://${owner}.github.io" >/dev/null
if [ -n "${ADMIN_PASSWORD:-}" ]; then
  printf '%s' "$ADMIN_PASSWORD" | "${WR[@]}" secret put ADMIN_PASSWORD "${WC[@]}" >/dev/null
else
  echo "Registro accessi: ADMIN_PASSWORD non impostata, la pagina degli accessi non potrà leggere i dati."
fi
endpoint="https://${NAME}.${sub}.workers.dev"
echo "Registro accessi pubblicato: ${endpoint}"
out "endpoint=${endpoint}"
