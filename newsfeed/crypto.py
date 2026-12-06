"""Protezione del sito con password.

Ogni pagina HTML viene compressa e cifrata (AES-256-GCM); la chiave si ricava dalla password con PBKDF2-SHA256
(600.000 iterazioni). Al suo posto viene pubblicata una piccola pagina che chiede la password e decifra nel browser
(Web Crypto API): il testo in chiaro non è mai pubblicato. Chi apre il sito senza password vede solo il modulo.

La chiave ricavata (non la password) si può ricordare sul dispositivo: dopo la prima volta le pagine si aprono da
sole. Il "sale" è pubblico per costruzione (serve a ricavare la chiave) e sta in archive/salt.txt; cambiando
password cambia la chiave e ogni dispositivo la richiede di nuovo.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import os
from html import escape
from pathlib import Path

ITERATIONS = 600_000


def load_salt(path: Path) -> bytes:
    if path.exists():
        return base64.b64decode(path.read_text().strip())
    salt = os.urandom(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(base64.b64encode(salt).decode() + "\n")
    return salt


def derive_key(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS, 32)


class PageLocker:
    def __init__(self, password: str, salt: bytes, title: str, notice: str = ""):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        self.salt = salt
        self.aes = AESGCM(derive_key(password, salt))
        self.title = title
        self.notice = notice

    def lock(self, html: str) -> str:
        iv = os.urandom(12)
        data = self.aes.encrypt(iv, gzip.compress(html.encode("utf-8"), mtime=0), None)
        b64 = lambda b: base64.b64encode(b).decode()
        return LOADER.replace("%TITLE%", escape(self.title)).replace("%SALT%", b64(self.salt)) \
            .replace("%IV%", b64(iv)).replace("%ITER%", str(ITERATIONS)).replace("%DATA%", b64(data)) \
            .replace("%NOTICE%", f'<p class="note">{escape(self.notice)}</p>' if self.notice else "")


LOADER = """<!DOCTYPE html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>%TITLE%</title>
<style>
:root{--ink:#111;--muted:#6e6e6e;--rule:#dcdcdc;--red:#d0161c;--paper:#fff}
@media (prefers-color-scheme:dark){:root{--ink:#f0efea;--muted:#9a978f;--rule:#2e2d2a;--red:#ff4a45;--paper:#121212}}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.5 Georgia,"Times New Roman",serif}
#gate{display:none;max-width:360px;margin:16vh auto 0;padding:0 24px;text-align:center}
h1{font:700 44px/1 Georgia,serif;letter-spacing:-.02em;margin:0 0 8px}h1 span{color:var(--red)}
p{font:400 14px/1.5 -apple-system,"Segoe UI",Arial,sans-serif;color:var(--muted);margin:0 0 22px}
input[type=password]{width:100%;box-sizing:border-box;font:16px Arial,sans-serif;padding:11px 12px;border:1px solid var(--rule);
 background:transparent;color:var(--ink);border-radius:2px}
label{display:block;font:13px Arial,sans-serif;color:var(--muted);margin:12px 0 18px;text-align:left}
button{width:100%;font:600 14px Arial,sans-serif;letter-spacing:.05em;text-transform:uppercase;padding:12px;border:0;
 background:var(--ink);color:var(--paper);cursor:pointer}
#err{color:var(--red);font:13px Arial,sans-serif;min-height:18px;margin-top:12px}
p.note{font-size:12px;margin:18px 0 0}
</style></head><body>
<form id="gate"><h1>%TITLE%<span>.</span></h1><p>Sito privato. Inserisci la password.</p>
<input type="password" id="pw" autocomplete="current-password" placeholder="Password" required autofocus>
<label><input type="checkbox" id="rem" checked> Ricorda su questo dispositivo</label>
<button type="submit">Entra</button><div id="err"></div>%NOTICE%</form>
<script>
const P={salt:"%SALT%",iv:"%IV%",iter:%ITER%,data:"%DATA%"};
const b64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const enc=a=>btoa(String.fromCharCode.apply(null,a));
const K="dailybrief-key-"+P.salt;
async function show(raw){
  const key=await crypto.subtle.importKey("raw",raw,"AES-GCM",false,["decrypt"]);
  const plain=await crypto.subtle.decrypt({name:"AES-GCM",iv:b64(P.iv)},key,b64(P.data));
  const html=await new Response(new Blob([plain]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
  document.open();document.write(html);document.close();
}
async function derive(pw){
  const base=await crypto.subtle.importKey("raw",new TextEncoder().encode(pw),"PBKDF2",false,["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits({name:"PBKDF2",salt:b64(P.salt),iterations:P.iter,hash:"SHA-256"},base,256));
}
function stored(){try{return localStorage.getItem(K)||sessionStorage.getItem(K)}catch(e){return null}}
(async()=>{
  const s=stored();
  if(s){try{await show(b64(s));return}catch(e){try{localStorage.removeItem(K);sessionStorage.removeItem(K)}catch(_){}}}
  document.getElementById("gate").style.display="block";
})();
document.getElementById("gate").addEventListener("submit",async ev=>{
  ev.preventDefault();const err=document.getElementById("err");err.textContent="Verifica…";
  const raw=await derive(document.getElementById("pw").value);
  try{
    const key=await crypto.subtle.importKey("raw",raw,"AES-GCM",false,["decrypt"]);
    await crypto.subtle.decrypt({name:"AES-GCM",iv:b64(P.iv)},key,b64(P.data));
  }catch(e){err.textContent="Password errata.";return}
  try{(document.getElementById("rem").checked?localStorage:sessionStorage).setItem(K,enc(raw))}catch(e){}
  await show(raw);
});
</script></body></html>
"""
