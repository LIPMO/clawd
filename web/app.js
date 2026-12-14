/* Clawd — interface web */
"use strict";

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  token: localStorage.getItem("clawd_token") || "",
  view: "dashboard",
  sys: null,
  cwd: "",            // explorateur
  listing: null,
  windows: true,
  home: "",
  procs: [],
  procSort: { key: "memory", dir: -1 },
  termCwd: "",
  termHistory: JSON.parse(localStorage.getItem("clawd_history") || "[]"),
  termIdx: -1,
  wanderSince: 0,
  screen: null,       // {left, top, width, height}
};

// Jeton passé dans l'URL : http://pc:9090/#token=XXXX
if (location.hash.startsWith("#token=")) {
  state.token = decodeURIComponent(location.hash.slice(7));
  localStorage.setItem("clawd_token", state.token);
  history.replaceState(null, "", location.pathname);
}

/* ------------------------------------------------------------------ utilitaires */

function fmtBytes(n) {
  if (n == null) return "";
  const u = ["o", "Ko", "Mo", "Go", "To"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i === 0 ? n : n.toFixed(n < 10 ? 1 : 0)) + " " + u[i];
}
function fmtDate(ts) {
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
}
function fmtTime(ts) { return new Date(ts * 1000).toLocaleTimeString("fr-FR"); }
function fmtDuration(s) {
  if (s == null) return "–";
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return (d ? d + " j " : "") + (d || h ? h + " h " : "") + m + " min";
}
function toast(msg, type = "ok") {
  const el = document.createElement("div");
  el.className = "toast " + type;
  el.textContent = msg;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), type === "error" ? 6000 : 3500);
}
function basename(p) { return p.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p; }

async function api(path, { method = "GET", body, raw = false, headers = {}, signal } = {}) {
  const opts = { method, headers: { "X-Clawd-Token": state.token, ...headers }, signal };
  if (body !== undefined) {
    if (body instanceof Blob || body instanceof ArrayBuffer) opts.body = body;
    else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  }
  let res;
  try { res = await fetch(path, opts); }
  catch (e) { setConn(false); throw new Error("Agent injoignable"); }
  setConn(true);
  if (res.status === 401) { showLogin("Jeton invalide ou expiré"); throw new Error("Jeton invalide"); }
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).error || msg; } catch (_) { /* rien */ }
    throw new Error(msg);
  }
  return raw ? res : res.json();
}
const post = (path, body) => api(path, { method: "POST", body: body ?? {} });
const fileUrl = (path, inline) => `/api/fs/download?path=${encodeURIComponent(path)}${inline ? "&inline=1" : ""}&token=${encodeURIComponent(state.token)}`;

function setConn(ok) {
  $("#conn-dot").className = "dot " + (ok ? "ok" : "ko");
  $("#conn-text").textContent = ok ? "connecté" : "hors ligne";
}

/* ------------------------------------------------------------------ connexion */

function showLogin(err = "") {
  $("#login").classList.remove("hidden");
  $("#login-error").textContent = err;
  $("#login-token").focus();
}
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  state.token = $("#login-token").value.trim();
  try {
    await api("/api/system");
    localStorage.setItem("clawd_token", state.token);
    $("#login").classList.add("hidden");
    boot();
  } catch (err) { $("#login-error").textContent = err.message; }
});
$("#logout").addEventListener("click", () => {
  localStorage.removeItem("clawd_token");
  state.token = "";
  showLogin();
});

/* ------------------------------------------------------------------ navigation */

const views = {};
function go(view) {
  state.view = view;
  $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
  views[view]?.enter?.();
}
$$("#nav a").forEach((a) => a.addEventListener("click", () => go(a.dataset.view)));

/* ================================================================== tableau de bord */

function spark(canvas, values, color) {
  const ctx = canvas.getContext("2d");
  const w = canvas.width = canvas.clientWidth * devicePixelRatio;
  const h = canvas.height = canvas.clientHeight * devicePixelRatio;
  ctx.clearRect(0, 0, w, h);
  if (!values.length) return;
  const n = 90, step = w / (n - 1), off = n - values.length;
  ctx.beginPath();
  values.forEach((v, i) => {
    const x = (off + i) * step, y = h - (v / 100) * (h - 4) - 2;
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.strokeStyle = color; ctx.lineWidth = 2 * devicePixelRatio; ctx.stroke();
  ctx.lineTo((off + values.length - 1) * step, h); ctx.lineTo(off * step, h); ctx.closePath();
  const g = ctx.createLinearGradient(0, 0, 0, h);
  g.addColorStop(0, color + "55"); g.addColorStop(1, color + "00");
  ctx.fillStyle = g; ctx.fill();
}

async function loadSystem() {
  const s = await api("/api/system");
  state.sys = s;
  $("#brand-host").textContent = s.name;
  document.title = "Clawd · " + s.name;
  $("#dash-time").textContent = "Heure du PC : " + new Date(s.time).toLocaleString("fr-FR");
  $("#cpu-val").textContent = s.cpu_percent == null ? "…" : s.cpu_percent.toFixed(0) + " %";
  if (s.memory) {
    $("#ram-val").textContent = s.memory.percent.toFixed(0) + " %";
    $("#ram-detail").textContent = `${fmtBytes(s.memory.used)} / ${fmtBytes(s.memory.total)}`;
  }
  spark($("#cpu-spark"), s.cpu_history, "#ff7a59");
  spark($("#ram-spark"), s.ram_history, "#5aa9ff");
  $("#uptime-val").textContent = fmtDuration(s.uptime);
  $("#battery-val").textContent = s.battery ? `Batterie ${s.battery.percent} % ${s.battery.plugged ? "⚡ sur secteur" : "🔋"}` : "";
  $("#user-val").textContent = s.user;
  $("#ip-val").textContent = s.ips.map((ip) => `${ip}:${s.port}`).join(" · ");
  $("#disks").innerHTML = s.disks.map((d) => {
    const pct = d.total ? Math.round(d.used / d.total * 100) : 0;
    return `<div class="disk" data-path="${esc(d.path)}">
      <div class="disk-head"><span>💽 ${esc(d.label)} <span class="muted small">${esc(d.type)}</span></span>
      <span class="muted">${d.total ? `${fmtBytes(d.free)} libres sur ${fmtBytes(d.total)}` : "indisponible"}</span></div>
      <div class="bar"><div class="${pct > 90 ? "hot" : ""}" style="width:${pct}%"></div></div></div>`;
  }).join("");
  $$("#disks .disk").forEach((el) => el.addEventListener("click", () => { go("files"); openDir(el.dataset.path); }));
  const kv = {
    "Nom du PC": s.hostname, "Système": s.os, "Architecture": s.arch, "Processeur": `${s.cpu_model} (${s.cpu_count} cœurs)`,
    "Port": s.port, "Module psutil": s.psutil ? "oui" : "non (mode léger)",
  };
  $("#sysinfo").innerHTML = Object.entries(kv).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
}

views.dashboard = { enter: () => loadSystem().catch((e) => toast(e.message, "error")) };

$$("[data-power]").forEach((b) => b.addEventListener("click", async () => {
  const a = b.dataset.power;
  const confirmations = {
    shutdown: "Éteindre le PC dans 30 secondes ?", restart: "Redémarrer le PC dans 30 secondes ?",
    sleep: "Mettre le PC en veille ?",
  };
  if (confirmations[a] && !confirm(confirmations[a])) return;
  try {
    await post("/api/power", { action: a });
    toast({ lock: "PC verrouillé", shutdown: "Extinction dans 30 s", restart: "Redémarrage dans 30 s", cancel: "Extinction annulée", sleep: "Mise en veille" }[a] || "OK");
  } catch (e) { toast(e.message, "error"); }
}));
$("#btn-message").addEventListener("click", async () => {
  const text = prompt("Message à afficher sur l'écran du PC :");
  if (!text) return;
  try { await post("/api/message", { text }); toast("Message affiché"); } catch (e) { toast(e.message, "error"); }
});

/* ================================================================== explorateur */

const EXT_ICONS = [
  [/\.(jpe?g|png|gif|bmp|webp|svg|ico|heic)$/i, "🖼"], [/\.(mp4|mkv|avi|mov|wmv|webm)$/i, "🎞"],
  [/\.(mp3|wav|flac|ogg|m4a|aac)$/i, "🎵"], [/\.(zip|rar|7z|tar|gz|iso)$/i, "🗜"],
  [/\.(exe|msi|bat|cmd|ps1|lnk)$/i, "⚙"], [/\.pdf$/i, "📕"], [/\.(docx?|odt|rtf)$/i, "📘"],
  [/\.(xlsx?|ods|csv)$/i, "📗"], [/\.(pptx?|odp)$/i, "📙"], [/\.(txt|md|log|ini|cfg|json|xml|ya?ml)$/i, "📄"],
  [/\.(py|js|ts|html|css|c|cpp|cs|java|go|rs|php|sh)$/i, "📜"],
];
function iconFor(e) {
  if (e.drive) return "💽";
  if (e.is_dir) return "📁";
  for (const [re, ic] of EXT_ICONS) if (re.test(e.name)) return ic;
  return "📄";
}
const isImage = (n) => /\.(jpe?g|png|gif|bmp|webp|svg|ico)$/i.test(n);
const isVideo = (n) => /\.(mp4|webm|ogv|mov)$/i.test(n);
const isAudio = (n) => /\.(mp3|wav|ogg|m4a|flac|aac)$/i.test(n);
const isPdf = (n) => /\.pdf$/i.test(n);

async function openDir(path) {
  try {
    const data = await api("/api/fs/list?path=" + encodeURIComponent(path ?? ""));
    state.cwd = data.path;
    state.listing = data;
    renderListing();
  } catch (e) { toast(e.message, "error"); }
}

function renderListing(entries) {
  const data = state.listing;
  const showHidden = $("#fs-hidden").checked;
  const list = (entries || data.entries).filter((e) => showHidden || !e.hidden);
  $("#path-input").value = data.path;
  $("#crumbs").innerHTML = data.crumbs.map((c, i) =>
    `${i ? '<span class="sep">›</span>' : ""}<a data-path="${esc(c.path)}">${esc(c.name)}</a>`).join("");
  $$("#crumbs a").forEach((a) => a.addEventListener("click", () => openDir(a.dataset.path)));
  $("#fs-up").disabled = data.parent == null;
  $("#fs-count").textContent = entries ? `${list.length} résultat(s)` :
    `${list.filter((e) => e.is_dir).length} dossier(s), ${list.filter((e) => !e.is_dir).length} fichier(s)`;
  const tbody = $("#fs-table tbody");
  if (!list.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted">Dossier vide${showHidden ? "" : " (ou seulement des fichiers cachés)"}.</td></tr>`;
    return;
  }
  tbody.innerHTML = list.map((e, i) => {
    const size = e.drive ? (e.drive.total ? `${fmtBytes(e.drive.free)} libres` : "") : (e.is_dir ? "" : fmtBytes(e.size));
    const sub = entries ? `<div class="muted small">${esc(e.path)}</div>` : "";
    const acts = e.drive ? "" : [
      !e.is_dir && `<button class="icon-btn" data-act="download" title="Télécharger">⇩</button>`,
      `<button class="icon-btn" data-act="open" title="Ouvrir sur le PC">↗</button>`,
      `<button class="icon-btn" data-act="rename" title="Renommer">✎</button>`,
      `<button class="icon-btn" data-act="delete" title="Supprimer">🗑</button>`,
    ].filter(Boolean).join("");
    return `<tr data-i="${i}">
      <td><div class="fname ${e.hidden ? "hidden-file" : ""}"><span class="ico">${iconFor(e)}</span><div>${esc(e.name)}${sub}</div></div></td>
      <td class="num">${size}</td><td class="muted">${fmtDate(e.mtime)}</td><td class="actions-cell">${acts}</td></tr>`;
  }).join("");
  $$("#fs-table tbody tr").forEach((tr) => {
    const e = list[+tr.dataset.i];
    tr.querySelector(".fname").addEventListener("click", () => (e.is_dir ? openDir(e.path) : preview(e)));
    tr.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", (ev) => { ev.stopPropagation(); fileAction(b.dataset.act, e); }));
  });
}

async function fileAction(act, e) {
  try {
    if (act === "download") {
      const a = document.createElement("a");
      a.href = fileUrl(e.path); a.download = e.name; a.click();
    } else if (act === "open") {
      await post("/api/fs/open", { path: e.path }); toast("Ouvert sur le PC");
    } else if (act === "rename") {
      const name = prompt("Nouveau nom :", e.name);
      if (!name || name === e.name) return;
      await post("/api/fs/rename", { path: e.path, name }); toast("Renommé"); openDir(state.cwd);
    } else if (act === "delete") {
      if (!confirm(`Supprimer définitivement « ${e.name} »${e.is_dir ? " et tout son contenu" : ""} ?`)) return;
      await post("/api/fs/delete", { path: e.path }); toast("Supprimé"); openDir(state.cwd);
    }
  } catch (err) { toast(err.message, "error"); }
}

function modal(title, bodyEl, actions = []) {
  $("#modal-title").textContent = title;
  const body = $("#modal-body");
  body.innerHTML = "";
  body.append(bodyEl);
  const acts = $("#modal-actions");
  acts.innerHTML = "";
  actions.forEach((a) => acts.append(a));
  $("#modal").classList.remove("hidden");
}
function closeModal() { $("#modal").classList.add("hidden"); $("#modal-body").innerHTML = ""; }
$("#modal-close").addEventListener("click", closeModal);
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

function button(label, onClick, cls = "btn small") {
  const b = document.createElement("button");
  b.className = cls; b.textContent = label; b.addEventListener("click", onClick);
  return b;
}

async function preview(e) {
  const dl = button("⇩ Télécharger", () => fileAction("download", e));
  const open = button("↗ Ouvrir sur le PC", () => fileAction("open", e));
  let el;
  if (isImage(e.name)) { el = document.createElement("img"); el.src = fileUrl(e.path, true); }
  else if (isVideo(e.name)) { el = document.createElement("video"); el.controls = true; el.src = fileUrl(e.path, true); }
  else if (isAudio(e.name)) { el = document.createElement("audio"); el.controls = true; el.src = fileUrl(e.path, true); }
  else if (isPdf(e.name)) { el = document.createElement("iframe"); el.src = fileUrl(e.path, true); }
  else {
    try {
      const t = await api("/api/fs/read?path=" + encodeURIComponent(e.path));
      el = document.createElement("pre");
      el.textContent = t.content + (t.truncated ? "\n\n… (aperçu tronqué)" : "");
      const edit = button("✎ Modifier", () => {
        if (t.truncated) return toast("Fichier trop gros pour être modifié ici", "error");
        const ta = document.createElement("textarea");
        ta.value = t.content; ta.spellcheck = false;
        const save = button("💾 Enregistrer", async () => {
          try { await post("/api/fs/write", { path: e.path, content: ta.value }); toast("Enregistré"); closeModal(); openDir(state.cwd); }
          catch (err) { toast(err.message, "error"); }
        }, "btn small primary");
        modal(e.name, ta, [save]);
      });
      return modal(e.name + `  ·  ${fmtBytes(t.size)}`, el, [edit, open, dl]);
    } catch (err) {
      el = document.createElement("p"); el.className = "muted"; el.textContent = err.message;
    }
  }
  modal(e.name + (e.size != null ? `  ·  ${fmtBytes(e.size)}` : ""), el, [open, dl]);
}

async function loadPlaces() {
  const p = await api("/api/fs/places");
  state.windows = p.windows; state.home = p.home;
  const items = (p.windows ? [{ name: "💻 Ce PC", path: "" }] : [{ name: "/ Racine", path: "/" }])
    .concat(p.places.map((x) => ({ name: "📁 " + x.name, path: x.path })));
  $("#places").innerHTML = items.map((x) => `<a data-path="${esc(x.path)}" title="${esc(x.path)}">${esc(x.name)}</a>`).join("");
  $$("#places a").forEach((a) => a.addEventListener("click", () => openDir(a.dataset.path)));
}

views.files = {
  enter: () => {
    if (!state.listing) loadPlaces().catch(() => {}).then(() => openDir(state.home || ""));
  },
};
$("#fs-up").addEventListener("click", () => state.listing?.parent != null && openDir(state.listing.parent));
$("#fs-refresh").addEventListener("click", () => openDir(state.cwd));
$("#fs-hidden").addEventListener("change", () => state.listing && renderListing());
$("#path-form").addEventListener("submit", (e) => { e.preventDefault(); openDir($("#path-input").value); });
$("#fs-mkdir").addEventListener("click", async () => {
  if (!state.cwd) return toast("Choisis d'abord un lecteur", "error");
  const name = prompt("Nom du nouveau dossier :");
  if (!name) return;
  try { await post("/api/fs/mkdir", { path: state.cwd, name }); openDir(state.cwd); } catch (e) { toast(e.message, "error"); }
});
$("#fs-upload").addEventListener("change", async (ev) => {
  const filesToSend = [...ev.target.files];
  ev.target.value = "";
  if (!state.cwd) return toast("Choisis d'abord un dossier", "error");
  const bar = $("#upload-progress");
  bar.classList.remove("hidden");
  const total = filesToSend.reduce((s, f) => s + f.size, 0) || 1;
  let done = 0;
  for (const f of filesToSend) {
    try {
      await uploadWithProgress(f, (loaded) => { bar.firstElementChild.style.width = ((done + loaded) / total * 100) + "%"; });
      toast(`« ${f.name} » envoyé`);
    } catch (e) { toast(`${f.name} : ${e.message}`, "error"); }
    done += f.size;
  }
  bar.classList.add("hidden");
  bar.firstElementChild.style.width = "0";
  openDir(state.cwd);
});
function uploadWithProgress(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/fs/upload?dir=${encodeURIComponent(state.cwd)}&name=${encodeURIComponent(file.name)}`);
    xhr.setRequestHeader("X-Clawd-Token", state.token);
    xhr.upload.onprogress = (e) => onProgress(e.loaded);
    xhr.onload = () => {
      if (xhr.status < 300) resolve();
      else { try { reject(new Error(JSON.parse(xhr.responseText).error)); } catch (_) { reject(new Error(xhr.statusText)); } }
    };
    xhr.onerror = () => reject(new Error("Erreur réseau"));
    xhr.send(file);
  });
}
$("#search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("#search-q").value.trim();
  if (!q) return state.listing && renderListing();
  if (!state.listing) await openDir(state.home || "");
  $("#fs-count").textContent = "Recherche en cours…";
  try {
    const r = await api(`/api/fs/search?path=${encodeURIComponent(state.cwd)}&q=${encodeURIComponent(q)}`);
    renderListing(r.results);
    if (!r.complete) toast("Recherche partielle (limite atteinte)");
  } catch (err) { toast(err.message, "error"); }
});

/* ================================================================== balade */

let wanderTimer = null;
function pathLink(p, label) { return `<a data-goto="${esc(p)}" title="${esc(p)}">${esc(label ?? p)}</a>`; }
function bindGoto(root) {
  $$("[data-goto]", root).forEach((a) => a.addEventListener("click", () => {
    const p = a.dataset.goto;
    go("files");
    // Pour un fichier, on ouvre son dossier parent.
    api("/api/fs/list?path=" + encodeURIComponent(p)).then((d) => { state.cwd = d.path; state.listing = d; renderListing(); })
      .catch(() => openDir(p.replace(/[\\/][^\\/]*$/, "") || p));
  }));
}

async function wanderPoll() {
  let s;
  try { s = await api("/api/wander/status?since=" + state.wanderSince); } catch (_) { return; }
  $("#w-start").disabled = s.running;
  $("#w-stop").disabled = !s.running;
  $("#critter").classList.toggle("walking", s.running);
  $("#w-state").textContent = s.running ? (s.mode === "balade" ? "Clawd se balade… il est ici :" : "Clawd explore méthodiquement…")
    : (s.finished ? "Balade terminée. Dernier endroit visité :" : "Clawd attend sagement.");
  const cur = $("#w-current");
  cur.textContent = s.current || "";
  cur.dataset.goto = s.current || "";
  $("#w-dirs").textContent = s.dirs.toLocaleString("fr-FR");
  $("#w-files").textContent = s.files.toLocaleString("fr-FR");
  $("#w-bytes").textContent = fmtBytes(s.bytes);

  const journal = $("#w-journal");
  if (s.journal.length) {
    state.wanderSince = s.journal[s.journal.length - 1].t;
    const frag = document.createDocumentFragment();
    s.journal.forEach((j) => {
      const div = document.createElement("div");
      div.className = "j " + j.kind;
      div.innerHTML = `<time>${fmtTime(j.t)}</time>${esc(j.text)} ${j.path ? pathLink(j.path, "↗") : ""}`;
      bindGoto(div);
      frag.prepend(div);
    });
    journal.prepend(frag);
    while (journal.children.length > 300) journal.lastChild.remove();
  }
  const maxCat = Math.max(1, ...s.categories.map((c) => c.count));
  $("#w-cats").innerHTML = s.categories.length ? s.categories.map((c) => `<div class="cat"><span>${esc(c.name)}</span>
    <div class="bar"><div style="width:${c.count / maxCat * 100}%"></div></div>
    <span class="muted small right">${c.count.toLocaleString("fr-FR")} · ${fmtBytes(c.bytes)}</span></div>`).join("")
    : `<p class="muted">Rien pour l'instant.</p>`;
  $("#w-largest").innerHTML = s.largest.map((f) => `<li>${pathLink(f.path, basename(f.path))} <span class="muted">${fmtBytes(f.size)}</span></li>`).join("");
  $("#w-recent").innerHTML = s.recent.map((f) => `<li>${pathLink(f.path, basename(f.path))} <span class="muted">${fmtDate(f.mtime)}</span></li>`).join("");
  bindGoto($("#w-largest")); bindGoto($("#w-recent"));

  clearTimeout(wanderTimer);
  if (state.view === "wander") wanderTimer = setTimeout(wanderPoll, s.running ? 1000 : 4000);
}
$("#w-current").addEventListener("click", () => { if ($("#w-current").dataset.goto) { go("files"); openDir($("#w-current").dataset.goto); } });
$("#w-mode").addEventListener("change", () => {
  const explo = $("#w-mode").value === "exploration";
  $(".w-speed").classList.toggle("hidden", explo);
  $("#w-max").value = explo ? 5000 : 150;
});
$("#wander-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    state.wanderSince = 0;
    $("#w-journal").innerHTML = "";
    await post("/api/wander/start", {
      root: $("#w-root").value.trim(), mode: $("#w-mode").value,
      speed: parseFloat($("#w-speed").value) || 0, max_steps: parseInt($("#w-max").value, 10) || 150,
    });
    wanderPoll();
  } catch (err) { toast(err.message, "error"); }
});
$("#w-stop").addEventListener("click", async () => {
  try { await post("/api/wander/stop"); setTimeout(wanderPoll, 300); } catch (e) { toast(e.message, "error"); }
});
views.wander = { enter: () => { state.wanderSince = 0; $("#w-journal").innerHTML = ""; wanderPoll(); } };

/* ================================================================== processus */

let procTimer = null;
async function loadProcs() {
  try { state.procs = (await api("/api/processes")).processes; renderProcs(); } catch (e) { toast(e.message, "error"); }
  clearTimeout(procTimer);
  if (state.view === "processes" && $("#proc-auto").checked) procTimer = setTimeout(loadProcs, 4000);
}
function renderProcs() {
  const f = $("#proc-filter").value.trim().toLowerCase();
  const { key, dir } = state.procSort;
  const list = state.procs
    .filter((p) => !f || p.name.toLowerCase().includes(f) || String(p.pid) === f || (p.user || "").toLowerCase().includes(f))
    .sort((a, b) => {
      const x = a[key] ?? -1, y = b[key] ?? -1;
      return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
    });
  $("#proc-table tbody").innerHTML = list.slice(0, 500).map((p) => `<tr>
    <td>${esc(p.name)}</td><td class="num">${p.pid}</td><td class="muted">${esc(p.user || "")}</td>
    <td class="num">${p.cpu == null ? "" : p.cpu.toFixed(1)}</td><td class="num">${fmtBytes(p.memory)}</td>
    <td class="actions-cell"><button class="icon-btn" data-pid="${p.pid}" data-name="${esc(p.name)}" title="Arrêter">✕</button></td></tr>`).join("");
  $$("#proc-table [data-pid]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`Arrêter « ${b.dataset.name} » (PID ${b.dataset.pid}) ?`)) return;
    try { await post("/api/processes/kill", { pid: +b.dataset.pid, name: b.dataset.name }); toast("Processus arrêté"); loadProcs(); }
    catch (e) { toast(e.message, "error"); }
  }));
}
$$("#proc-table th[data-sort]").forEach((th) => th.addEventListener("click", () => {
  const k = th.dataset.sort;
  state.procSort = { key: k, dir: state.procSort.key === k ? -state.procSort.dir : (k === "name" || k === "user" ? 1 : -1) };
  renderProcs();
}));
$("#proc-filter").addEventListener("input", renderProcs);
$("#proc-refresh").addEventListener("click", loadProcs);
$("#proc-auto").addEventListener("change", loadProcs);
views.processes = { enter: loadProcs };

/* ================================================================== terminal */

function termPrint(text, cls) {
  const out = $("#term-out");
  const span = document.createElement("span");
  if (cls) span.className = cls;
  span.textContent = text;
  out.append(span);
  out.scrollTop = out.scrollHeight;
}
function setCwd(cwd) {
  const el = $("#term-cwd"), bdi = document.createElement("bdi");
  bdi.textContent = cwd + " ❯";
  el.replaceChildren(bdi);
  el.title = cwd;
}
async function initTerminal() {
  if ($("#term-shell").options.length) return $("#term-cmd").focus();
  try {
    const r = await api("/api/shells");
    $("#term-shell").innerHTML = r.shells.map((s) => `<option value="${s}">${s === "powershell" ? "PowerShell" : s}</option>`).join("");
    state.termCwd = r.cwd;
    setCwd(r.cwd);
    termPrint("Terminal Clawd — les commandes s'exécutent sur le PC. Les programmes interactifs ne sont pas supportés.\n" +
      "Astuce : ↑/↓ pour l'historique, « cd dossier » pour te déplacer.\n\n", "info");
  } catch (e) { termPrint(e.message + "\n", "err"); }
  $("#term-cmd").focus();
}
$("#term-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#term-cmd");
  const command = input.value;
  if (!command.trim()) return;
  input.value = "";
  if (state.termHistory[state.termHistory.length - 1] !== command) state.termHistory.push(command);
  state.termHistory = state.termHistory.slice(-100);
  localStorage.setItem("clawd_history", JSON.stringify(state.termHistory));
  state.termIdx = -1;
  if (/^(cls|clear)$/i.test(command.trim())) { $("#term-out").innerHTML = ""; return; }
  termPrint(`${state.termCwd} ❯ ${command}\n`, "cmd");
  input.disabled = true;
  try {
    const r = await post("/api/exec", {
      command, shell: $("#term-shell").value, cwd: state.termCwd, timeout: +$("#term-timeout").value || 60,
    });
    if (r.stdout) termPrint(r.stdout.endsWith("\n") ? r.stdout : r.stdout + "\n");
    if (r.stderr) termPrint(r.stderr.endsWith("\n") ? r.stderr : r.stderr + "\n", "err");
    if (r.code) termPrint(`[code de sortie ${r.code}]\n`, "info");
    state.termCwd = r.cwd;
    setCwd(r.cwd);
  } catch (err) { termPrint(err.message + "\n", "err"); }
  input.disabled = false;
  input.focus();
});
$("#term-cmd").addEventListener("keydown", (e) => {
  const h = state.termHistory;
  if (!h.length || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
  e.preventDefault();
  if (e.key === "ArrowUp") state.termIdx = state.termIdx < 0 ? h.length - 1 : Math.max(0, state.termIdx - 1);
  else state.termIdx = state.termIdx < 0 ? -1 : state.termIdx + 1;
  if (state.termIdx >= h.length) state.termIdx = -1;
  e.target.value = state.termIdx < 0 ? "" : h[state.termIdx];
});
$("#term-clear").addEventListener("click", () => { $("#term-out").innerHTML = ""; });
views.terminal = { enter: initTerminal };

/* ================================================================== écran */

let liveTimer = null, shotBusy = false;
async function screenshot() {
  if (shotBusy) return;
  shotBusy = true;
  try {
    const res = await api(`/api/screenshot?scale=${$("#scr-scale").value}`, { raw: true });
    state.screen = {
      left: +res.headers.get("X-Screen-Left"), top: +res.headers.get("X-Screen-Top"),
      width: +res.headers.get("X-Screen-Width"), height: +res.headers.get("X-Screen-Height"),
    };
    const url = URL.createObjectURL(await res.blob());
    const img = $("#scr-img");
    const old = img.src;
    img.src = url;
    img.classList.remove("hidden");
    $("#scr-hint").classList.add("hidden");
    if (old.startsWith("blob:")) setTimeout(() => URL.revokeObjectURL(old), 1000);
  } catch (e) {
    toast(e.message, "error");
    $("#scr-live").checked = false;
  } finally { shotBusy = false; }
  clearTimeout(liveTimer);
  if ($("#scr-live").checked && state.view === "screen") liveTimer = setTimeout(screenshot, 1200);
}
function screenPoint(e) {
  const img = $("#scr-img"), r = img.getBoundingClientRect();
  return {
    x: Math.round((e.clientX - r.left) / r.width * state.screen.width),
    y: Math.round((e.clientY - r.top) / r.height * state.screen.height),
  };
}
async function sendInput(payload, refresh = true) {
  try {
    await post("/api/input", payload);
    if (refresh && !$("#scr-live").checked) setTimeout(screenshot, 400);
  } catch (e) { toast(e.message, "error"); }
}
let clickTimer = null;
$("#scr-img").addEventListener("click", (e) => {
  if (!$("#scr-control").checked || !state.screen) return;
  const p = screenPoint(e);
  clearTimeout(clickTimer);
  clickTimer = setTimeout(() => sendInput({ action: "click", button: "left", ...p }), 250);
});
$("#scr-img").addEventListener("dblclick", (e) => {
  if (!$("#scr-control").checked || !state.screen) return;
  clearTimeout(clickTimer);
  sendInput({ action: "dblclick", button: "left", ...screenPoint(e) });
});
$("#scr-img").addEventListener("contextmenu", (e) => {
  if (!$("#scr-control").checked || !state.screen) return;
  e.preventDefault();
  sendInput({ action: "click", button: "right", ...screenPoint(e) });
});
$("#scr-control").addEventListener("change", () => $("#scr-img").classList.toggle("control", $("#scr-control").checked));
$("#scr-shot").addEventListener("click", screenshot);
$("#scr-live").addEventListener("change", () => $("#scr-live").checked && screenshot());
$("#scr-type-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("#scr-text").value;
  if (!text) return;
  $("#scr-text").value = "";
  sendInput({ action: "type", text });
});
$$("[data-keys]").forEach((b) => b.addEventListener("click", () => sendInput({ action: "keys", keys: b.dataset.keys })));
$$("[data-scroll]").forEach((b) => b.addEventListener("click", () => sendInput({ action: "scroll", amount: +b.dataset.scroll })));
views.screen = { enter: () => { if ($("#scr-live").checked) screenshot(); } };

/* ================================================================== journal */

async function loadActivity() {
  try {
    const r = await api("/api/activity");
    $("#act-table tbody").innerHTML = r.activity.length ? r.activity.map((a) => `<tr>
      <td class="muted">${fmtTime(a.t)}</td><td>${esc(a.ip)}</td><td>${esc(a.action)}</td><td class="muted">${esc(a.detail)}</td></tr>`).join("")
      : `<tr><td colspan="4" class="muted">Aucune action pour l'instant.</td></tr>`;
  } catch (e) { toast(e.message, "error"); }
}
$("#act-refresh").addEventListener("click", loadActivity);
$("#new-token").addEventListener("click", async () => {
  if (!confirm("Générer un nouveau jeton ? Il faudra le saisir à nouveau sur tous tes appareils.")) return;
  try {
    const r = await post("/api/token", {});
    state.token = r.token;
    localStorage.setItem("clawd_token", r.token);
    prompt("Nouveau jeton (copie-le) :", r.token);
  } catch (e) { toast(e.message, "error"); }
});
views.activity = { enter: loadActivity };

/* ================================================================== démarrage */

let dashTimer = null;
function dashLoop() {
  clearTimeout(dashTimer);
  if (state.view === "dashboard" && !document.hidden) loadSystem().catch(() => {});
  dashTimer = setTimeout(dashLoop, 2000);
}

async function boot() {
  try {
    await loadSystem();
    dashLoop();
    loadPlaces().catch(() => {});
  } catch (e) {
    if (!$("#login").classList.contains("hidden")) return;
    toast(e.message, "error");
  }
}

if (!state.token) showLogin();
else boot();
