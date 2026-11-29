// Lit les sous-titres affichés par Google Meet et Microsoft Teams pour savoir qui parle.
// Il faut activer les sous-titres dans la réunion. Les sélecteurs suivent l'interface de ces services
// et peuvent devoir être mis à jour si elle change ; le son de l'onglet reste transcrit dans tous les cas.
(() => {
  let on = false, startedAt = 0, observer, flushTimer;
  const pending = new Map(); // clé intervenant -> {speaker, text, t, changed}
  const sent = new Set();

  const isMeet = location.host === "meet.google.com";
  const isTeams = /teams\.(microsoft|live)\.com/.test(location.host);

  function readMeet() {
    const out = [];
    const region = document.querySelector('[role="region"][aria-label*="aption" i], [role="region"][aria-label*="ous-titre" i], div[jsname="dsyhDe"]');
    if (!region) return out;
    for (const block of region.querySelectorAll(":scope > div > div, :scope > div")) {
      const name = block.querySelector('[class*="NWpY1d"], [class*="zs7s8d"], img + div, span[class*="name"]');
      const textEl = block.querySelector('[class*="bh44bd"], [class*="iTTPOb"], div[jsname="YSxPC"]') || block;
      const speaker = (name && name.textContent || "").trim();
      let text = (textEl.textContent || "").trim();
      if (speaker && text.startsWith(speaker)) text = text.slice(speaker.length).trim();
      if (text) out.push({speaker: speaker || "Intervenant", text});
    }
    return out;
  }

  function readTeams() {
    const out = [];
    for (const item of document.querySelectorAll('[data-tid="closed-caption-message"], .ui-chat__item, [data-tid="closed-captions-renderer"] > div')) {
      const speaker = (item.querySelector('[data-tid="author"], .ui-chat__message__author') || {}).textContent || "";
      const text = (item.querySelector('[data-tid="closed-caption-text"], .ui-chat__message__content') || {}).textContent || "";
      if (text.trim()) out.push({speaker: speaker.trim() || "Intervenant", text: text.trim()});
    }
    return out;
  }

  function scan() {
    const lines = isMeet ? readMeet() : isTeams ? readTeams() : [];
    lines.forEach((l, i) => {
      const key = l.speaker + "#" + i;
      const p = pending.get(key);
      if (!p || p.text !== l.text) pending.set(key, {...l, t: p ? p.t : (Date.now() - startedAt) / 1000, changed: Date.now()});
    });
  }

  // Une ligne est envoyée quand elle n'a plus changé depuis 4 secondes (le service corrige le texte en direct).
  function flush(force) {
    const ready = [];
    for (const [key, p] of pending) {
      if (force || Date.now() - p.changed > 4000) {
        const sig = p.speaker + "|" + p.text;
        if (!sent.has(sig)) { sent.add(sig); ready.push({speaker: p.speaker, text: p.text, t: Math.max(0, p.t)}); }
        pending.delete(key);
      }
    }
    if (ready.length) chrome.runtime.sendMessage({type: "captions", lines: ready}).catch(() => {});
  }

  function enable(ts) {
    if (on || !(isMeet || isTeams)) return;
    on = true; startedAt = ts || Date.now();
    observer = new MutationObserver(scan);
    observer.observe(document.body, {subtree: true, childList: true, characterData: true});
    flushTimer = setInterval(() => flush(false), 2000);
  }
  function disable() {
    if (!on) return;
    on = false; observer && observer.disconnect(); clearInterval(flushTimer); flush(true);
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === "captions-on") enable(msg.startedAt);
    if (msg.type === "captions-off") disable();
  });
  // Page rechargée pendant une transcription : on reprend.
  chrome.runtime.sendMessage({type: "live?"}).then((r) => r && r.live && r.live.captions && enable(r.live.startedAt)).catch(() => {});
})();
