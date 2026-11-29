// Service worker : crée la réunion, pilote le document hors écran qui enregistre, relaie les sous-titres.
const PLATFORM = (url) => /meet\.google\.com/.test(url) ? "meet" : /zoom\.us/.test(url) ? "zoom" : /teams\.(microsoft|live)\.com/.test(url) ? "teams" : "inperson";

async function api(path, opts = {}) {
  const {cfg} = await chrome.storage.local.get("cfg");
  if (!cfg) throw new Error("Extension non connectée");
  const headers = {"Authorization": "Bearer " + cfg.token};
  if (!(opts.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const r = await fetch(cfg.base + path, {...opts, headers});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(data.detail || ("Erreur " + r.status)); e.status = r.status; throw e; }
  return data;
}

async function ensureOffscreen() {
  if (await chrome.offscreen.hasDocument()) return;
  await chrome.offscreen.createDocument({url: "offscreen.html", reasons: ["USER_MEDIA"],
    justification: "Enregistrer le son de l'onglet de la réunion pour le transcrire"});
}

async function start(msg) {
  const {live} = await chrome.storage.local.get("live");
  if (live) return {error: "Une transcription est déjà en cours"};
  const m = await api("/api/direct/demarrer", {method: "POST", body: JSON.stringify({
    title: msg.title || msg.tabTitle || "", platform: PLATFORM(msg.tabUrl || ""), url: msg.tabUrl || "", language: msg.language || "auto"})});
  const state = {id: m.id, url: m.url, tabId: msg.tabId, startedAt: Date.now(), captions: !!msg.captions, chunk: m.chunk_seconds || 15};
  await chrome.storage.local.set({live: state, stats: {sent: 0, queued: 0, captions: 0}});
  await ensureOffscreen();
  await chrome.runtime.sendMessage({target: "offscreen", type: "record", streamId: msg.streamId, mic: msg.mic, chunk: state.chunk});
  if (state.captions) chrome.tabs.sendMessage(msg.tabId, {type: "captions-on", startedAt: state.startedAt}).catch(() => {});
  chrome.action.setBadgeText({text: "●"});
  chrome.action.setBadgeBackgroundColor({color: "#C1553B"});
  return {ok: true};
}

async function stop() {
  const {live} = await chrome.storage.local.get("live");
  if (!live) return {ok: true};
  if (await chrome.offscreen.hasDocument()) {
    await chrome.runtime.sendMessage({target: "offscreen", type: "stop"}).catch(() => {});
    await chrome.offscreen.closeDocument().catch(() => {});
  }
  chrome.tabs.sendMessage(live.tabId, {type: "captions-off"}).catch(() => {});
  try { await api(`/api/direct/${live.id}/terminer`, {method: "POST"}); } catch (e) { console.warn(e); }
  await chrome.storage.local.remove(["live", "stats"]);
  chrome.action.setBadgeText({text: ""});
  chrome.tabs.create({url: live.url.replace("onglet=transcription", "onglet=rapport")});
  return {ok: true};
}

// File d'attente : un morceau qui n'a pas pu partir (coupure réseau) est renvoyé plus tard.
const queue = [];
let flushing = false;
async function flush() {
  if (flushing) return;
  flushing = true;
  try {
    while (queue.length) {
      const {live} = await chrome.storage.local.get("live");
      const item = queue[0];
      const id = item.meetingId || (live && live.id);
      if (!id) { queue.length = 0; break; }
      const fd = new FormData();
      fd.append("file", new Blob([new Uint8Array(item.bytes)], {type: item.mime}), "morceau.webm");
      fd.append("offset", String(item.offset));
      try { await api(`/api/direct/${id}/morceau`, {method: "POST", body: fd}); }
      catch (e) { if (e.status === 409 || e.status === 404) { queue.shift(); continue; } break; }
      queue.shift();
      const {stats = {sent: 0}} = await chrome.storage.local.get("stats");
      stats.sent += 1; stats.queued = queue.length;
      await chrome.storage.local.set({stats});
    }
  } finally {
    flushing = false;
    if (queue.length) setTimeout(flush, 5000);
  }
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg.target === "offscreen") return false;
  (async () => {
    if (msg.type === "start") return start(msg);
    if (msg.type === "stop") return stop();
    if (msg.type === "chunk") {
      const {live} = await chrome.storage.local.get("live");
      queue.push({...msg, meetingId: live && live.id});
      flush();
      return {ok: true};
    }
    if (msg.type === "captions") {
      const {live} = await chrome.storage.local.get("live");
      if (!live || !live.captions || !msg.lines.length) return {ok: false};
      await api(`/api/direct/${live.id}/sous-titres`, {method: "POST", body: JSON.stringify({lines: msg.lines})}).catch(() => {});
      const {stats = {}} = await chrome.storage.local.get("stats");
      stats.captions = (stats.captions || 0) + msg.lines.length;
      await chrome.storage.local.set({stats});
      return {ok: true};
    }
    if (msg.type === "live?") { const {live} = await chrome.storage.local.get("live"); return {live: live || null}; }
    if (msg.type === "record-error") {
      chrome.notifications.create({type: "basic", iconUrl: "icons/128.png", title: "Enregistrement impossible", message: msg.error});
      return stop();
    }
  })().then(reply, (e) => reply({error: e.message}));
  return true;
});

// Si l'onglet de la réunion est fermé, on termine proprement.
chrome.tabs.onRemoved.addListener(async (tabId) => {
  const {live} = await chrome.storage.local.get("live");
  if (live && live.tabId === tabId) stop();
});
