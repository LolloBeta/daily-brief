"""Registro degli accessi: segnale dalle pagine e pagina riservata al proprietario (/accessi/).

Il registro vero sta su Cloudflare (worker/): qui solo
* BEACON: dopo lo sblocco ogni pagina invia {id del dispositivo, pagina} al Worker. L'id è un codice casuale
  salvato nel browser (nessun cookie). Il Worker aggiunge IP, città e browser.
* la pagina /accessi/: chiede la password di amministrazione (ADMIN_PASSWORD, diversa da quella del sito),
  legge i dati dal Worker e mostra riepilogo, dispositivi (con nomi assegnabili), pagine lette, ultimi
  accessi, esportazione CSV; permette di escludere il proprio dispositivo dal registro.
"""
from __future__ import annotations

import json
from html import escape
from urllib.parse import urlsplit

NOTICE = "Il sito registra gli accessi (data, pagine lette, dispositivo, indirizzo IP) per la fase di test."

BEACON = """<script>(function(){try{var E=%ENDPOINT%;if(localStorage.getItem("db-nolog"))return;
var k="db-dev",d=localStorage.getItem(k);if(!d){var a=new Uint8Array(6);crypto.getRandomValues(a);
d=Array.from(a,function(x){return("0"+x.toString(16)).slice(-2)}).join("");localStorage.setItem(k,d)}
var b=JSON.stringify({d:d,p:location.pathname});
if(navigator.sendBeacon&&navigator.sendBeacon(E+"/hit",new Blob([b],{type:"text/plain"})))return;
fetch(E+"/hit",{method:"POST",body:b,mode:"no-cors",keepalive:true})}catch(e){}})();</script>"""


def beacon(endpoint: str) -> str:
    return BEACON.replace("%ENDPOINT%", json.dumps(endpoint.rstrip("/")))


ADMIN_CSS = """
.adm [hidden]{display:none!important}
.adm{max-width:1180px;margin:0 auto;padding:34px 24px 80px;font-family:var(--sans)}
.adm h1{font:400 44px/1.1 var(--serif);margin:0 0 6px}.adm .sub{color:var(--muted);font-size:14px;margin:0 0 28px}
.adm form.login{max-width:380px;display:flex;flex-direction:column;gap:10px;margin:20px 0}
.adm input[type=password],.adm input[type=text]{font:15px var(--sans);padding:9px 10px;border:1px solid var(--rule);
 background:transparent;color:var(--ink)}
.adm button{font:600 12.5px var(--sans);letter-spacing:.05em;text-transform:uppercase;padding:9px 14px;border:1px solid var(--ink);
 background:var(--ink);color:var(--paper);cursor:pointer}.adm button.ghost{background:transparent;color:var(--ink)}
.adm .row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 22px}
.adm .tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin:0 0 34px}
.adm .tile{border-top:2px solid var(--ink);padding:10px 0}.adm .tile b{display:block;font:400 38px/1.1 var(--serif)}
.adm .tile span{font-size:13px;color:var(--muted)}
.adm h2{font:600 13px/1 var(--sans);text-transform:uppercase;letter-spacing:.06em;margin:34px 0 10px;
 padding-bottom:8px;border-bottom:1px solid var(--ink)}
.adm table{width:100%;border-collapse:collapse;font-size:13.5px}.adm th{text-align:left;font-weight:600;color:var(--muted);
 font-size:12px;text-transform:uppercase;letter-spacing:.04em;padding:6px 8px;border-bottom:1px solid var(--rule)}
.adm td{padding:7px 8px;border-bottom:1px solid var(--rule);vertical-align:top}.adm td.n{text-align:right;font-variant-numeric:tabular-nums}
.adm td input{width:130px;font-size:13px;padding:4px 6px}.adm .mono{font-family:ui-monospace,Menlo,monospace;font-size:12.5px}
.adm .muted{color:var(--muted)}.adm .err{color:var(--red);min-height:18px;font-size:13px}
.adm .scroll{overflow-x:auto}.adm .me{background:var(--soft);padding:14px 16px;margin:30px 0 0;font-size:14px}
@media (max-width:720px){.adm .tiles{grid-template-columns:repeat(2,1fr)}}
"""

ADMIN_JS = r"""<script>
(function(){
const E=%ENDPOINT%, BASE=%BASE%, TITLES=%TITLES%, TZ=%TZ%;
const $=s=>document.querySelector(s), esc=s=>String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const KEY="db-admin";let pw=null,data=null,days=30;
function ua(u){u=u||"";
  const os=/iPhone/.test(u)?"iPhone":/iPad/.test(u)?"iPad":/Android/.test(u)?"Android":/Windows/.test(u)?"Windows":
    /CrOS/.test(u)?"ChromeOS":/Mac OS X|Macintosh/.test(u)?"macOS":/Linux/.test(u)?"Linux":"altro";
  const br=/Edg\//.test(u)?"Edge":/OPR\//.test(u)?"Opera":/SamsungBrowser/.test(u)?"Samsung":/Firefox|FxiOS/.test(u)?"Firefox":
    /CriOS|Chrome\//.test(u)?"Chrome":/Safari\//.test(u)?"Safari":"altro";
  const ty=/iPad|Tablet/.test(u)?"Tablet":/Mobi|iPhone|Android/.test(u)?"Telefono":"Computer";
  return {os,br,ty};}
function page(p){let r=p||"";if(r.startsWith(BASE))r=r.slice(BASE.length);if(r===""||r==="/")r="index.html";
  if(r.endsWith("/"))r+="index.html";return TITLES[r]||r;}
const fmt=ts=>new Date(ts).toLocaleString("it-IT",{timeZone:TZ,day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"});
const day=ts=>new Date(ts).toLocaleDateString("it-IT",{timeZone:TZ,year:"numeric",month:"2-digit",day:"2-digit"});
async function api(path,opt){opt=opt||{};opt.headers=Object.assign({"Authorization":"Bearer "+pw},opt.headers||{});
  const r=await fetch(E+path,opt);if(r.status===401)throw new Error("password");if(!r.ok)throw new Error("http "+r.status);return r.json();}
async function load(){$("#err").textContent="Carico…";
  try{data=await api("/admin/data?days="+days)}catch(e){
    $("#err").textContent=e.message==="password"?"Password di amministrazione errata.":"Registro non raggiungibile ("+e.message+").";
    if(e.message==="password"){try{localStorage.removeItem(KEY)}catch(_){};$("#login").hidden=false;$("#dash").hidden=true}return}
  $("#err").textContent="";$("#login").hidden=true;$("#dash").hidden=false;draw();}
function draw(){
  const hits=data.hits,names={};data.labels.forEach(l=>names[l.device]=l.name);
  const now=Date.now(),in7=hits.filter(h=>now-Date.parse(h.ts)<7*864e5);
  const uniq=a=>new Set(a.map(h=>h.device)).size;
  $("#tiles").innerHTML=[[in7.length,"accessi (7 giorni)"],[uniq(in7),"dispositivi (7 giorni)"],
    [hits.length,"accessi ("+days+" giorni)"],[uniq(hits),"dispositivi ("+days+" giorni)"]]
    .map(t=>'<div class="tile"><b>'+t[0]+'</b><span>'+t[1]+'</span></div>').join("");
  // dispositivi
  const dev={};hits.forEach(h=>{const d=dev[h.device]||(dev[h.device]={id:h.device,n:0,pages:new Set(),first:h.ts,last:h.ts,h:h});
    d.n++;d.pages.add(h.path);if(h.ts<d.first)d.first=h.ts;if(h.ts>d.last){d.last=h.ts;d.h=h}});
  const devs=Object.values(dev).sort((a,b)=>b.last.localeCompare(a.last));
  $("#devs").innerHTML=devs.map(d=>{const u=ua(d.h.ua);
    return '<tr><td><input type="text" data-d="'+esc(d.id)+'" value="'+esc(names[d.id]||"")+'" placeholder="nome…"></td>'+
    '<td class="mono">'+esc(d.id)+'</td><td>'+u.ty+' · '+u.os+' · '+u.br+'</td><td>'+esc([d.h.city,d.h.country].filter(Boolean).join(", "))+
    '</td><td class="mono">'+esc(d.h.ip)+'</td><td>'+fmt(d.first)+'</td><td>'+fmt(d.last)+'</td><td class="n">'+d.n+
    '</td><td class="n">'+d.pages.size+'</td></tr>'}).join("")||'<tr><td colspan="9" class="muted">Nessun accesso nel periodo.</td></tr>';
  document.querySelectorAll("#devs input").forEach(i=>i.addEventListener("change",async()=>{
    i.disabled=true;try{await api("/admin/label",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({d:i.dataset.d,name:i.value})});const l=data.labels.find(x=>x.device===i.dataset.d);
      if(l)l.name=i.value;else data.labels.push({device:i.dataset.d,name:i.value});draw()}catch(e){alertless(e)}i.disabled=false}));
  // per giorno
  const byDay={};hits.forEach(h=>{const k=day(h.ts);(byDay[k]=byDay[k]||[]).push(h)});
  $("#days").innerHTML=Object.keys(byDay).map(k=>'<tr><td>'+k+'</td><td class="n">'+byDay[k].length+'</td><td class="n">'+uniq(byDay[k])+
    '</td><td>'+[...new Set(byDay[k].map(h=>names[h.device]||h.device))].map(esc).join(", ")+'</td></tr>').join("");
  // pagine
  const pg={};hits.forEach(h=>{const p=page(h.path);(pg[p]=pg[p]||{n:0,d:new Set()}).n++;pg[p].d.add(h.device)});
  $("#pages").innerHTML=Object.entries(pg).sort((a,b)=>b[1].n-a[1].n).slice(0,40).map(([p,v])=>
    '<tr><td>'+esc(p)+'</td><td class="n">'+v.n+'</td><td class="n">'+v.d.size+'</td></tr>').join("");
  // ultimi accessi
  $("#hits").innerHTML=hits.slice(0,200).map(h=>{const u=ua(h.ua);return '<tr><td>'+fmt(h.ts)+'</td><td>'+esc(names[h.device]||h.device)+
    '</td><td>'+u.ty+' · '+u.os+'</td><td>'+esc([h.city,h.country].filter(Boolean).join(", "))+'</td><td class="mono">'+esc(h.ip)+
    '</td><td>'+esc(page(h.path))+'</td></tr>'}).join("");
  $("#ret").textContent=data.retention;}
function alertless(e){$("#err").textContent="Errore: "+e.message}
function csv(){if(!data)return;const names={};data.labels.forEach(l=>names[l.device]=l.name);
  const q=v=>'"'+String(v==null?"":v).replace(/"/g,'""')+'"';
  const rows=[["data_ora_utc","dispositivo","nome","tipo","sistema","browser","ip","citta","regione","paese","pagina","titolo","user_agent"]]
    .concat(data.hits.map(h=>{const u=ua(h.ua);return [h.ts,h.device,names[h.device]||"",u.ty,u.os,u.br,h.ip,h.city,h.region,h.country,h.path,page(h.path),h.ua]}));
  const blob=new Blob(["﻿"+rows.map(r=>r.map(q).join(";")).join("\r\n")],{type:"text/csv;charset=utf-8"});
  const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="accessi-"+new Date().toISOString().slice(0,10)+".csv";a.click();}
function me(){let d="";try{d=localStorage.getItem("db-dev")||""}catch(e){}
  const off=(()=>{try{return !!localStorage.getItem("db-nolog")}catch(e){return false}})();
  $("#me").innerHTML='Questo dispositivo: <b class="mono">'+(esc(d)||"non ancora registrato")+'</b> — '+
    (off?'escluso dal registro. <button class="ghost" id="tog">Registra di nuovo</button>':
         'registrato. <button class="ghost" id="tog">Escludi questo dispositivo dal registro</button>');
  $("#tog").onclick=()=>{try{off?localStorage.removeItem("db-nolog"):localStorage.setItem("db-nolog","1")}catch(e){}me()};}
$("#login").addEventListener("submit",ev=>{ev.preventDefault();pw=$("#apw").value;
  try{if($("#arem").checked)localStorage.setItem(KEY,pw)}catch(e){}load()});
$("#period").addEventListener("change",ev=>{days=+ev.target.value;load()});
$("#csv").onclick=csv;$("#out").onclick=()=>{try{localStorage.removeItem(KEY)}catch(e){}location.reload()};
me();try{pw=localStorage.getItem(KEY)}catch(e){}
if(pw)load();else $("#login").hidden=false;
})();
</script>"""


def render_access_page(cfg, endpoint: str, titles: dict[str, str], render_mod) -> str:
    """Pagina /accessi/: nessun dato dentro la pagina, tutto letto dal Worker con la password di amministrazione."""
    prefix = "../"
    base = urlsplit(cfg.settings.base_url or "/").path or "/"
    body = (
        '<main class="adm"><h1>Accessi</h1>'
        '<p class="sub">Registro degli accessi al sito: solo per te, serve la password di amministrazione '
        '(<code>ADMIN_PASSWORD</code>). I dati restano <span id="ret">90</span> giorni, poi si cancellano da soli.</p>'
        '<form class="login" id="login" hidden><input type="password" id="apw" placeholder="Password di amministrazione" '
        'autocomplete="current-password" required><label class="muted"><input type="checkbox" id="arem" checked> '
        'Ricorda su questo dispositivo</label><button type="submit">Apri il registro</button></form>'
        '<div class="err" id="err"></div>'
        '<div id="dash" hidden><div class="row"><label>Periodo <select id="period"><option value="7">7 giorni</option>'
        '<option value="30" selected>30 giorni</option><option value="90">90 giorni</option></select></label>'
        '<button id="csv">Scarica CSV</button><button class="ghost" id="out">Esci</button></div>'
        '<div class="tiles" id="tiles"></div>'
        '<h2>Dispositivi</h2><p class="muted" style="font-size:13px;margin:0 0 8px">Scrivi un nome accanto a un '
        'dispositivo per riconoscerlo: vale per tutti i suoi accessi. La città viene dall’indirizzo IP ed è approssimativa.</p>'
        '<div class="scroll"><table><thead><tr><th>Nome</th><th>Codice</th><th>Dispositivo</th><th>Città</th><th>IP</th>'
        '<th>Primo accesso</th><th>Ultimo</th><th>Accessi</th><th>Pagine</th></tr></thead><tbody id="devs"></tbody></table></div>'
        '<h2>Per giorno</h2><div class="scroll"><table><thead><tr><th>Giorno</th><th>Accessi</th><th>Dispositivi</th>'
        '<th>Chi</th></tr></thead><tbody id="days"></tbody></table></div>'
        '<h2>Pagine più lette</h2><div class="scroll"><table><thead><tr><th>Pagina</th><th>Aperture</th><th>Dispositivi</th>'
        '</tr></thead><tbody id="pages"></tbody></table></div>'
        '<h2>Ultimi accessi</h2><div class="scroll"><table><thead><tr><th>Quando</th><th>Chi</th><th>Dispositivo</th>'
        '<th>Città</th><th>IP</th><th>Pagina</th></tr></thead><tbody id="hits"></tbody></table></div></div>'
        '<div class="me" id="me"></div></main>'
    )
    js = (ADMIN_JS.replace("%ENDPOINT%", json.dumps(endpoint.rstrip("/"))).replace("%BASE%", json.dumps(base))
          .replace("%TITLES%", json.dumps(titles, ensure_ascii=False).replace("</", "<\\/"))
          .replace("%TZ%", json.dumps(cfg.settings.timezone)))
    html_ = render_mod._page(f"Accessi — {cfg.settings.site_title}",
                             render_mod._masthead(cfg, None, prefix, render_mod._nav(cfg, prefix)) + body + js,
                             f"{prefix}feed.xml", prefix)
    return html_.replace("</style>", ADMIN_CSS + "</style>", 1)


def page_titles(cfg, digests: list[dict], library: dict | None, pages: dict) -> dict[str, str]:
    """Percorso relativo della pagina → titolo leggibile, per la tabella "Pagine più lette"."""
    from .fulltext import page_id

    titles = {"index.html": "Prima pagina", "archive/index.html": "Archivio"}
    for sec in [x for x in cfg.sections if not x.hidden]:
        titles[f"sezione/{sec.id}/index.html"] = f"Sezione {sec.short or sec.title}"
    for d in digests[:1]:
        for sec in d["sections"]:
            for st in sec["stories"]:
                titles.setdefault(f"a/{page_id(st['link'])}.html", st["headline"])
    for stories in (library or {}).values():
        for st in stories:
            titles.setdefault(f"a/{page_id(st['link'])}.html", st["headline"])
    for d in digests:
        titles.setdefault(f"archive/{d['date']}.html", f"Archivio {d['date']}")
    return {k: v for k, v in titles.items() if not k.startswith("a/") or k[2:-5] in pages}
