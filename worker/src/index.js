// Registro degli accessi del Daily Brief (Cloudflare Workers + D1).
//
//   POST /hit            dal sito, dopo lo sblocco: {d: id dispositivo, p: pagina}. Registra anche IP, città,
//                        browser (User-Agent). Accetta solo richieste dal sito (ALLOWED_ORIGIN).
//   GET  /admin/data     solo per il proprietario (Authorization: Bearer ADMIN_PASSWORD): accessi e nomi.
//   POST /admin/label    nome di un dispositivo {d, name} (vuoto = toglie il nome).
//   cron giornaliero     cancella gli accessi più vecchi di RETENTION_DAYS (90).
//
// Nessun cookie: l'id del dispositivo è un codice casuale creato dal sito e salvato nel browser.

const json = (obj, status = 200, extra = {}) =>
  new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json", ...extra } });

function cors(env, origin) {
  const ok = origin && origin === env.ALLOWED_ORIGIN;
  return ok ? { "Access-Control-Allow-Origin": origin, "Vary": "Origin",
                "Access-Control-Allow-Headers": "Authorization, Content-Type",
                "Access-Control-Allow-Methods": "GET, POST, OPTIONS" } : {};
}

async function sameSecret(a, b) {
  // confronto a tempo costante (sugli hash, così anche lunghezze diverse non trapelano)
  const enc = new TextEncoder();
  const [x, y] = await Promise.all([crypto.subtle.digest("SHA-256", enc.encode(a)),
                                    crypto.subtle.digest("SHA-256", enc.encode(b))]);
  const u = new Uint8Array(x), v = new Uint8Array(y);
  let diff = 0;
  for (let i = 0; i < u.length; i++) diff |= u[i] ^ v[i];
  return diff === 0;
}

async function isAdmin(request, env) {
  if (!env.ADMIN_PASSWORD) return false;
  const h = request.headers.get("Authorization") || "";
  if (!h.startsWith("Bearer ")) return false;
  return sameSecret(h.slice(7), env.ADMIN_PASSWORD);
}

const clip = (s, n) => (typeof s === "string" ? s.slice(0, n) : "");

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const origin = request.headers.get("Origin") || "";
    const ch = cors(env, origin);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: ch });

    if (url.pathname === "/hit" && request.method === "POST") {
      if (origin !== env.ALLOWED_ORIGIN) return new Response("origin", { status: 403 });
      let body = {};
      try { body = JSON.parse(await request.text()); } catch (e) { return new Response("bad", { status: 400 }); }
      const dev = clip(body.d, 40), path = clip(body.p, 300);
      if (!/^[a-z0-9-]{4,40}$/.test(dev)) return new Response("bad", { status: 400 });
      const cf = request.cf || {};
      await env.DB.prepare(
        "INSERT INTO hits (ts, device, path, ip, country, region, city, ua) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
      ).bind(new Date().toISOString(), dev, path, request.headers.get("CF-Connecting-IP") || "",
             cf.country || "", cf.region || "", cf.city || "",
             clip(request.headers.get("User-Agent") || "", 400)).run();
      return new Response(null, { status: 204, headers: ch });
    }

    if (url.pathname.startsWith("/admin/")) {
      if (!(await isAdmin(request, env))) {
        await new Promise((r) => setTimeout(r, 800)); // rallenta i tentativi a caso
        return json({ error: "password" }, 401, ch);
      }
      if (url.pathname === "/admin/data" && request.method === "GET") {
        const days = Math.min(Math.max(parseInt(url.searchParams.get("days") || "30", 10) || 30, 1), 365);
        const since = new Date(Date.now() - days * 86400e3).toISOString();
        const hits = await env.DB.prepare(
          "SELECT ts, device, path, ip, country, region, city, ua FROM hits WHERE ts >= ? ORDER BY ts DESC LIMIT 20000"
        ).bind(since).all();
        const labels = await env.DB.prepare("SELECT device, name FROM labels").all();
        return json({ hits: hits.results, labels: labels.results, retention: Number(env.RETENTION_DAYS || 90) },
                    200, ch);
      }
      if (url.pathname === "/admin/label" && request.method === "POST") {
        let body = {};
        try { body = await request.json(); } catch (e) { return json({ error: "bad" }, 400, ch); }
        const dev = clip(body.d, 40), name = clip((body.name || "").trim(), 60);
        if (!dev) return json({ error: "bad" }, 400, ch);
        if (name) {
          await env.DB.prepare("INSERT INTO labels (device, name) VALUES (?, ?) " +
                               "ON CONFLICT(device) DO UPDATE SET name = excluded.name").bind(dev, name).run();
        } else {
          await env.DB.prepare("DELETE FROM labels WHERE device = ?").bind(dev).run();
        }
        return json({ ok: true }, 200, ch);
      }
    }
    return new Response("Daily Brief — registro accessi", { status: 404, headers: ch });
  },

  async scheduled(event, env) {
    const days = Number(env.RETENTION_DAYS || 90);
    const cutoff = new Date(Date.now() - days * 86400e3).toISOString();
    await env.DB.prepare("DELETE FROM hits WHERE ts < ?").bind(cutoff).run();
  },
};
