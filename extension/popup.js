// Fenêtre de l'extension : connexion par code, démarrage et arrêt de la transcription.
const $ = (id) => document.getElementById(id);
const show = (id) => ["login", "idle", "live"].forEach((s) => ($(s).hidden = s !== id));
const send = (msg) => chrome.runtime.sendMessage(msg);
let tick;

async function api(cfg, path, opts = {}) {
  const r = await fetch(cfg.base + path, {...opts, headers: {"Authorization": "Bearer " + cfg.token, "Content-Type": "application/json", ...(opts.headers || {})}});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ("Erreur " + r.status));
  return data;
}

async function refresh() {
  const {cfg, live} = await chrome.storage.local.get(["cfg", "live"]);
  clearInterval(tick);
  if (!cfg) return show("login");
  if (live) {
    show("live");
    const upd = () => {
      const s = Math.floor((Date.now() - live.startedAt) / 1000);
      $("timer").textContent = String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
      chrome.storage.local.get("stats").then(({stats}) => {
        if (stats) $("stats").textContent = `${stats.sent} morceau(x) envoyé(s)` + (stats.queued ? `, ${stats.queued} en attente de réseau` : "") + (stats.captions ? `, ${stats.captions} ligne(s) de sous-titres` : "");
      });
    };
    upd(); tick = setInterval(upd, 1000);
    return;
  }
  show("idle");
  try {
    const me = await api(cfg, "/api/moi");
    $("who").textContent = me.name + " · " + (me.brand || "");
    if (me.brand) $("brand").textContent = me.brand;
  } catch (e) { $("who").textContent = e.message; }
}

$("save").onclick = async () => {
  const raw = $("code").value.trim();
  const i = raw.lastIndexOf("|");
  if (i < 1) return ($("loginErr").textContent = "Code incomplet : il doit ressembler à https://adresse|code.");
  const cfg = {base: raw.slice(0, i).replace(/\/+$/, ""), token: raw.slice(i + 1)};
  try { await api(cfg, "/api/moi"); } catch (e) { return ($("loginErr").textContent = "Connexion refusée : " + e.message); }
  await chrome.storage.local.set({cfg});
  refresh();
};

$("logout").onclick = async (e) => { e.preventDefault(); await chrome.storage.local.remove("cfg"); refresh(); };
$("open").onclick = async (e) => { e.preventDefault(); const {cfg} = await chrome.storage.local.get("cfg"); chrome.tabs.create({url: cfg.base + "/reunions"}); };

$("start").onclick = async () => {
  $("startErr").textContent = "";
  $("start").disabled = true;
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    // L'identifiant du flux doit être obtenu ici, pendant le clic de l'utilisateur.
    const streamId = await chrome.tabCapture.getMediaStreamId({targetTabId: tab.id});
    const res = await send({type: "start", tabId: tab.id, tabUrl: tab.url, tabTitle: tab.title, streamId,
      title: $("title").value.trim(), language: $("lang").value, mic: $("mic").checked, captions: $("caps").checked});
    if (res && res.error) throw new Error(res.error);
    refresh();
  } catch (e) {
    $("startErr").textContent = e.message || String(e);
  } finally { $("start").disabled = false; }
};

$("stop").onclick = async () => { $("stop").disabled = true; await send({type: "stop"}); $("stop").disabled = false; refresh(); };
$("view").onclick = async () => { const {live} = await chrome.storage.local.get("live"); if (live) chrome.tabs.create({url: live.url}); };

refresh();
