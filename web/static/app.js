/* Palabre : interactions de l'interface (sans framework, léger pour les connexions lentes). */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const FR = document.documentElement.lang !== "en";
  const T = (fr, en) => (FR ? fr : en);

  async function api(method, url, body, isForm) {
    const opt = { method, headers: { Accept: "application/json" }, credentials: "same-origin" };
    if (body !== undefined) {
      if (isForm) opt.body = body;
      else { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    }
    const r = await fetch(url, opt);
    let data = {};
    try { data = await r.json(); } catch (_) { /* réponse vide */ }
    if (!r.ok) {
      const err = new Error(typeof data.detail === "string" ? data.detail : T("Une erreur est survenue.", "Something went wrong."));
      err.status = r.status; err.upgrade = data.upgrade;
      throw err;
    }
    return data;
  }
  window.palabreApi = api;

  function toast(msg, warn) {
    const el = document.createElement("div");
    el.className = "flash" + (warn ? " warn" : "");
    el.style.cssText = "position:fixed;left:50%;transform:translateX(-50%);bottom:24px;z-index:99;margin:0;max-width:90vw;box-shadow:var(--shadow)";
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }
  function fail(e) {
    if (e && e.upgrade) { toast(e.message + " " + T("Passez à un forfait supérieur.", "Please upgrade."), true); setTimeout(() => (location.href = "/tarifs"), 1800); }
    else toast((e && e.message) || T("Erreur", "Error"), true);
  }
  const busy = (btn, on) => { if (!btn) return; btn.disabled = on; if (on) { btn.dataset.label = btn.innerHTML; btn.innerHTML = T("Patientez…", "Please wait…"); } else if (btn.dataset.label) btn.innerHTML = btn.dataset.label; };

  // ---------------------------------------------------------------- éléments communs
  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-toggle]");
    $$("[data-menu].open").forEach((m) => { if (!t || !m.contains(t)) m.classList.remove("open"); });
    if (t && t.closest("[data-menu]")) { e.preventDefault(); t.closest("[data-menu]").classList.toggle("open"); }
    const open = e.target.closest("[data-open]");
    if (open) { e.preventDefault(); const d = document.getElementById(open.dataset.open); if (d) d.showModal(); }
    const close = e.target.closest("[data-close]");
    if (close) { const d = close.closest("dialog"); if (d) d.close(); }
    const copy = e.target.closest("[data-copy]");
    if (copy) { e.preventDefault(); navigator.clipboard.writeText(copy.dataset.copy).then(() => toast(T("Lien copié", "Link copied"))); }
    if (e.target.closest("[data-burger]")) $("#side").classList.toggle("open");
    else if ($("#side.open") && !e.target.closest("#side")) $("#side").classList.remove("open");
    if (e.target.closest("[data-toggle-filters]")) $(".filters").classList.toggle("open");
  });
  $$("dialog[data-autoopen]").forEach((d) => d.showModal());
  $$("dialog").forEach((d) => d.addEventListener("click", (e) => { if (e.target === d) d.close(); }));
  $$("form[data-confirm]").forEach((f) => f.addEventListener("submit", (e) => { if (!confirm(f.dataset.confirm)) e.preventDefault(); }));
  $$("form[data-upload]").forEach((f) => f.addEventListener("submit", () => busy($("button.primary", f), true)));

  // onglets génériques : [data-tabs] > [data-tab] et panneaux [data-pane] voisins
  $$("[data-tabs]").forEach((tabs) => {
    const root = tabs.parentElement;
    const show = (name) => {
      $$("[data-tab]", tabs).forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
      $$(":scope > [data-pane]", root).forEach((p) => (p.hidden = p.dataset.pane !== name));
      if (tabs.closest("[data-meeting]")) history.replaceState(null, "", "?onglet=" + name);
    };
    tabs.addEventListener("click", (e) => { const b = e.target.closest("[data-tab]"); if (b) show(b.dataset.tab); });
    root.addEventListener("click", (e) => { const b = e.target.closest("[data-tab-go]"); if (b) show(b.dataset.tabGo); });
    document.addEventListener("click", (e) => { const b = e.target.closest("[data-tab-go]"); if (b && !root.contains(b)) show(b.dataset.tabGo); });
  });

  // robot de réunion
  $$("form[data-bot]").forEach((f) => f.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("button.primary", f); busy(btn, true);
    try {
      const r = await api("POST", "/api/robot", { meeting_url: f.meeting_url.value, title: f.title.value });
      location.href = r.url;
    } catch (err) { $(".err", f).textContent = err.message; busy(btn, false); }
  }));

  // ---------------------------------------------------------------- bulle d'aide
  const panel = $("#helppanel");
  if (panel) {
    document.addEventListener("click", (e) => {
      if (e.target.closest("[data-help]")) panel.classList.toggle("open");
      const go = e.target.closest("[data-hp-go]");
      if (go) {
        $$("[data-hp]", panel).forEach((s) => (s.hidden = s.dataset.hp !== go.dataset.hpGo));
        $$("nav [data-hp-go]", panel).forEach((b) => b.classList.toggle("on", b.dataset.hpGo === go.dataset.hpGo));
        if (go.dataset.hpGo === "msg") loadSupport();
      }
    });
    async function loadSupport() {
      try {
        const msgs = await api("GET", "/api/support");
        if (!msgs.length) return;
        $("[data-support-list]", panel).innerHTML = "";
        msgs.forEach((m) => {
          const d = document.createElement("div");
          d.className = "bubble " + (m.from_staff ? "assistant" : "user"); d.textContent = m.body;
          $("[data-support-list]", panel).appendChild(d);
        });
      } catch (_) { /* hors connexion */ }
    }
    const sf = $("form[data-support]", panel);
    sf && sf.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api("POST", "/api/support", { body: sf.body.value }); sf.reset(); toast(T("Message envoyé. Nous vous répondons vite.", "Message sent.")); loadSupport(); } catch (err) { fail(err); }
    });
  }
  $$("[data-hp-search]").forEach((inp) => inp.addEventListener("input", () => {
    const q = inp.value.toLowerCase();
    $$(".faq details", inp.parentElement).forEach((d) => { d.hidden = q && !d.textContent.toLowerCase().includes(q); if (q && !d.hidden) d.open = true; });
  }));

  // sondage de recommandation
  const nps = $("#dlg-nps");
  if (nps) {
    let score = null;
    // Petite fenêtre non bloquante, un peu après l'arrivée sur la page, une seule fois par session.
    let seen = false;
    try { seen = sessionStorage.getItem("nps-seen") === "1"; } catch (_) {}
    if (!seen) setTimeout(() => { if (!document.querySelector("dialog[open]")) { nps.show(); try { sessionStorage.setItem("nps-seen", "1"); } catch (_) {} } }, 20000);
    nps.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-nps]");
      if (b) { score = +b.dataset.nps; $$("[data-nps]", nps).forEach((x) => x.classList.toggle("primary", x === b)); $("[data-nps-send]", nps).disabled = false; }
      if (e.target.closest("[data-nps-send]") || e.target.closest("[data-nps-skip]")) {
        try { await api("POST", "/api/avis", { score: score === null ? -1 : score, comment: $("[data-nps-comment]", nps).value }); } catch (_) {}
        nps.close(); if (score !== null) toast(T("Merci pour votre avis !", "Thanks for your feedback!"));
      }
    });
  }

  // ---------------------------------------------------------------- listes : résumé express
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-quick-summary]");
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    const dlg = $("#dlg-quick");
    $("[data-quick-body]", dlg).innerHTML = "<p class='muted'>" + T("L'IA rédige le résumé…", "Writing the summary…") + "</p>";
    dlg.showModal();
    try {
      const r = await api("POST", `/api/reunions/${b.dataset.quickSummary}/ia`, { kind: "express", language: FR ? "fr" : "en" });
      $("[data-quick-body]", dlg).innerHTML = r.html + `<p><a class="btn sm" href="/reunions/${b.dataset.quickSummary}?onglet=ia">${T("Ouvrir la réunion", "Open meeting")}</a></p>`;
    } catch (err) { dlg.close(); fail(err); }
  });

  // ---------------------------------------------------------------- actions (page réunion et page Actions)
  $$("[data-action]").forEach((row) => {
    const id = row.dataset.action;
    const cb = $("[data-done]", row);
    cb && cb.addEventListener("change", async () => {
      try { await api("PATCH", `/api/actions/${id}`, { done: cb.checked }); row.classList.toggle("done", cb.checked); } catch (err) { fail(err); cb.checked = !cb.checked; }
    });
    $$("[contenteditable][data-f]", row).forEach((cell) => cell.addEventListener("blur", async () => {
      try { await api("PATCH", `/api/actions/${id}`, { [cell.dataset.f]: cell.textContent.trim() }); } catch (err) { fail(err); }
    }));
    const del = $("[data-del-action]", row);
    del && del.addEventListener("click", async () => { try { await api("DELETE", `/api/actions/${id}`); row.remove(); } catch (err) { fail(err); } });
  });

  // ---------------------------------------------------------------- page réunion
  const mroot = $("[data-meeting]");
  if (mroot) meetingPage(mroot);

  function meetingPage(root) {
    const id = root.dataset.meeting;
    const status = root.dataset.status;

    // rafraîchissement pendant le direct et le traitement
    if (status === "live" || status === "processing") {
      let last = Math.max(0, ...$$("[data-seg]").map((el) => +el.dataset.seg));
      const tick = async () => {
        try {
          const r = await api("GET", `/api/reunions/${id}/etat?apres=${last}`);
          r.segments.forEach((s) => { addLine(s); last = Math.max(last, s.id); });
          if (r.status === "ready" || r.status === "error") { location.reload(); return; }
        } catch (_) { /* réseau coupé : on réessaie */ }
        setTimeout(tick, 4000);
      };
      setTimeout(tick, 3000);
    }
    function addLine(s) {
      const box = $("[data-transcript]");
      const empty = $("[data-empty-transcript]"); if (empty) empty.remove();
      const el = document.createElement("div");
      el.className = "line"; el.dataset.seg = s.id;
      const mm = Math.floor(s.start_s / 60), ss = Math.floor(s.start_s % 60);
      el.innerHTML = `<div class="t">${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}</div><div><div class="who"></div><div class="txt"></div></div>`;
      $(".who", el).textContent = s.speaker; $(".txt", el).textContent = s.text;
      box.appendChild(el);
      el.scrollIntoView({ block: "nearest" });
    }

    // titre, archive, suppression, confidentialité
    const rn = $("form[data-rename]");
    rn && rn.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api("PATCH", `/api/reunions/${id}`, { title: rn.title.value }); $("[data-title]").textContent = rn.title.value; rn.closest("dialog").close(); } catch (err) { fail(err); }
    });
    const ar = $("[data-archive]");
    ar && ar.addEventListener("click", async () => {
      try { await api("PATCH", `/api/reunions/${id}`, { archived: ar.dataset.archive === "1" }); location.href = ar.dataset.archive === "1" ? "/reunions" : location.href; } catch (err) { fail(err); }
    });
    const del = $("[data-delete-meeting]");
    del && del.addEventListener("click", async () => {
      if (!confirm(T("Supprimer définitivement cette réunion, sa transcription et ses notes ?", "Delete this meeting permanently?"))) return;
      try { await api("DELETE", `/api/reunions/${id}`); location.href = "/reunions"; } catch (err) { fail(err); }
    });
    const pv = $("[data-private]");
    pv && pv.addEventListener("change", async () => { try { await api("PATCH", `/api/reunions/${id}`, { private: pv.checked }); toast(pv.checked ? T("Réunion privée", "Private meeting") : T("Réunion visible par l'équipe dans les espaces", "Visible to team spaces")); } catch (err) { fail(err); } });

    // espaces
    $$("[data-space]").forEach((cb) => cb.addEventListener("change", async () => {
      try { await api("POST", `/api/reunions/${id}/espaces`, { space_id: +cb.dataset.space, on: cb.checked }); toast(T("Espaces mis à jour", "Spaces updated")); } catch (err) { fail(err); cb.checked = !cb.checked; }
    }));

    // étiquettes
    const addTag = $("[data-add-tag]");
    addTag && addTag.addEventListener("click", async () => {
      const label = prompt(T("Nom de l'étiquette (ex. : Client, Recrutement, 1:1)", "Tag name"));
      if (!label) return;
      try { await api("POST", `/api/reunions/${id}/etiquettes`, { label }); location.reload(); } catch (err) { fail(err); }
    });
    $$("[data-del-tag]").forEach((b) => b.addEventListener("click", async () => {
      const pill = b.closest("[data-tag]");
      try { await api("DELETE", `/api/reunions/${id}/etiquettes/${encodeURIComponent(pill.dataset.tag)}`); pill.remove(); } catch (err) { fail(err); }
    }));

    // partage
    const sh = $("form[data-share]");
    if (sh) {
      const send = async (emails) => api("POST", `/api/reunions/${id}/partage`, { emails, mode: sh.mode.value, message: sh.message.value });
      sh.addEventListener("submit", async (e) => {
        e.preventDefault();
        const emails = sh.emails.value.split(/[,;\s]+/).filter((x) => x.includes("@"));
        try { const r = await send(emails); toast(r.sent.length ? T(`Partagé avec ${r.sent.join(", ")}`, `Shared with ${r.sent.join(", ")}`) : T("Accès mis à jour", "Access updated")); sh.closest("dialog").close(); } catch (err) { fail(err); }
      });
      $("[data-share-copy]", sh).addEventListener("click", async () => {
        try { const r = await send([]); await navigator.clipboard.writeText(r.link); toast(T("Lien copié", "Link copied")); } catch (err) { fail(err); }
      });
      $$("[data-unshare]").forEach((b) => b.addEventListener("click", async () => {
        try { await api("DELETE", `/api/reunions/${id}/partage/${encodeURIComponent(b.dataset.unshare)}`); b.closest("[data-share-row]").remove(); } catch (err) { fail(err); }
      }));
    }
    const wa = $("[data-wa-send]");
    wa && wa.addEventListener("click", async () => { try { await api("POST", `/api/reunions/${id}/whatsapp`); toast(T("Rapport envoyé sur WhatsApp", "Report sent to WhatsApp")); } catch (err) { fail(err); } });

    // courriel
    const mf = $("form[data-mail]");
    mf && mf.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const r = await api("POST", `/api/reunions/${id}/courriel`, { to: mf.to.value.split(","), output_id: mf.output_id.value ? +mf.output_id.value : null });
        toast(T("Envoyé à ", "Sent to ") + r.sent.join(", ")); mf.closest("dialog").close(); mf.output_id.value = "";
      } catch (err) { fail(err); }
    });

    // voix du rapport
    const vs = $("[data-voice]");
    vs && vs.addEventListener("change", async () => {
      vs.disabled = true;
      try { const r = await api("POST", `/api/reunions/${id}/voix`, { voice: vs.value }); const a = $("[data-audio]"); a.src = r.url; a.play().catch(() => {}); } catch (err) { fail(err); }
      vs.disabled = false;
    });
    const regen = $("[data-regenerate]");
    regen && regen.addEventListener("click", async () => { busy(regen, true); try { await api("POST", `/api/reunions/${id}/regenerer`); location.reload(); } catch (err) { fail(err); busy(regen, false); } });

    // ajout d'une action
    const addA = $("[data-add-action]");
    addA && addA.addEventListener("click", async () => {
      const task = prompt(T("Quelle action ?", "What needs doing?")); if (!task) return;
      const owner = prompt(T("Qui s'en charge ?", "Who?")) || "";
      const due = prompt(T("Pour quand ?", "By when?")) || "";
      try { await api("POST", `/api/reunions/${id}/actions`, { task, owner, due }); location.reload(); } catch (err) { fail(err); }
    });

    // ---- IA
    const lang = () => ($("[data-ai-lang]") || {}).value || (FR ? "fr" : "en");
    const related = () => !!($("[data-include-related]") || {}).checked;
    async function runAI(payload, btn) {
      busy(btn, true);
      try {
        const r = await api("POST", `/api/reunions/${id}/ia`, { language: lang(), include_related: related(), ...payload });
        showOutput(r);
        return r;
      } catch (err) { fail(err); } finally { busy(btn, false); }
    }
    function showOutput(r) {
      const outs = $("[data-outputs]"); if (!outs) return;
      $$("[data-output]", outs).forEach((o) => (o.hidden = true));
      const card = document.createElement("div");
      card.className = "card ai-out"; card.dataset.output = r.id;
      card.innerHTML = `<div class="head"><b></b><div class="row"><button class="icon-btn" data-copy-el="${r.id}" title="Copier"><svg class="i" aria-hidden="true"><use href="#i-copy"/></svg></button><button class="icon-btn" data-mail-output="${r.id}" title="Courriel"><svg class="i" aria-hidden="true"><use href="#i-mail"/></svg></button><button class="icon-btn" data-del-output="${r.id}" title="Supprimer"><svg class="i" aria-hidden="true"><use href="#i-trash"/></svg></button></div></div><div class="prose"></div>`;
      $("b", card).textContent = r.title;
      $(".prose", card).innerHTML = r.html; $(".prose", card).dataset.raw = r.content;
      outs.prepend(card);
      const h = document.createElement("button");
      h.dataset.showOutput = r.id; h.className = "on"; h.innerHTML = "<b></b><br><small>" + T("à l'instant", "just now") + "</small>";
      $("b", h).textContent = r.title;
      $("[data-history]").prepend(h);
      card.scrollIntoView({ behavior: "smooth", block: "start" });
      const pill = $("[data-tab='ia'] .pill"); if (pill) pill.textContent = +pill.textContent + 1;
    }
    $$("[data-quick]").forEach((b) => b.addEventListener("click", () => runAI({ kind: b.dataset.quick }, b)));
    $$("[data-prompt-id]").forEach((b) => b.addEventListener("click", () => runAI({ kind: "custom", prompt_id: +b.dataset.promptId }, b.closest("[data-menu]").querySelector("[data-toggle]"))));
    $$("form[data-ask]").forEach((f) => f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = f.question.value.trim(); if (!q) return;
      const r = await runAI({ kind: "question", question: q }, $("button", f));
      if (!r) return;
      f.reset();
      if (f.hasAttribute("data-ask-dialog")) { const d = $("#dlg-answer"); $("[data-answer]", d).innerHTML = r.html; d.showModal(); }
    }));
    const nc = $("[data-new-chat]");
    nc && nc.addEventListener("click", () => { $$("[data-output]").forEach((o) => (o.hidden = true)); $("[data-composer] textarea").focus(); });
    document.addEventListener("click", async (e) => {
      const s = e.target.closest("[data-show-output]");
      if (s) { $$("[data-output]").forEach((o) => (o.hidden = o.dataset.output !== s.dataset.showOutput)); $$("[data-show-output]").forEach((x) => x.classList.toggle("on", x === s)); }
      const c = e.target.closest("[data-copy-el]");
      if (c) { const p = $(`[data-output="${c.dataset.copyEl}"] .prose`); navigator.clipboard.writeText(p.dataset.raw || p.innerText).then(() => toast(T("Copié", "Copied"))); }
      const m = e.target.closest("[data-mail-output]");
      if (m) { const f = $("form[data-mail]"); f.output_id.value = m.dataset.mailOutput; f.closest("dialog").showModal(); }
      const d = e.target.closest("[data-del-output]");
      if (d && confirm(T("Supprimer cette réponse ?", "Delete this answer?"))) {
        try { await api("DELETE", `/api/ia/${d.dataset.delOutput}`); $(`[data-output="${d.dataset.delOutput}"]`).remove(); const h = $(`[data-show-output="${d.dataset.delOutput}"]`); h && h.remove(); } catch (err) { fail(err); }
      }
    });
    const ph = $("form[data-prompt-helper]");
    if (ph) {
      $("[data-helper-gen]", ph).addEventListener("click", async (e) => {
        e.preventDefault();
        if (!ph.idea.value.trim()) return;
        busy(e.currentTarget, true);
        try { const r = await api("POST", "/api/invites/ameliorer", { idea: ph.idea.value }); ph.prompt.value = r.prompt; $("[data-helper-out]", ph).hidden = false; $("[data-helper-run]", ph).hidden = false; } catch (err) { fail(err); }
        busy(e.currentTarget, false);
      });
      $("[data-helper-run]", ph).addEventListener("click", async (e) => {
        ph.closest("dialog").close();
        await runAI({ kind: "custom", question: ph.prompt.value }, e.currentTarget);
      });
      ph.addEventListener("submit", (e) => e.preventDefault());
    }

    // ---- transcription : recherche, marques, édition
    const ts = $("[data-tsearch]");
    ts && ts.addEventListener("input", () => {
      const q = ts.value.trim().toLowerCase(); let n = 0;
      $$("[data-seg]").forEach((line) => {
        const txt = $(".txt", line); const raw = txt.dataset.raw || txt.textContent; txt.dataset.raw = raw;
        const hit = !q || raw.toLowerCase().includes(q) || $(".who", line).textContent.toLowerCase().includes(q);
        line.hidden = !hit; if (q && hit) n++;
        txt.innerHTML = ""; if (!q) { txt.textContent = raw; return; }
        const i = raw.toLowerCase().indexOf(q);
        if (i < 0) { txt.textContent = raw; return; }
        txt.append(raw.slice(0, i)); const mk = document.createElement("mark"); mk.textContent = raw.slice(i, i + q.length); txt.append(mk, raw.slice(i + q.length));
      });
      $("[data-tcount]").textContent = q ? T(`${n} résultat(s)`, `${n} result(s)`) : "";
    });
    $$("[data-filter-mark]").forEach((b) => b.addEventListener("click", () => {
      const m = b.dataset.filterMark;
      $$("[data-seg]").forEach((line) => (line.hidden = m && line.dataset.mark !== m));
    }));
    const tr = $("[data-transcript]");
    tr && tr.addEventListener("click", async (e) => {
      const line = e.target.closest("[data-seg]"); if (!line) return;
      const sid = line.dataset.seg;
      const mk = e.target.closest("[data-mark-set]");
      try {
        if (mk) {
          const value = line.dataset.mark === mk.dataset.markSet ? "" : mk.dataset.markSet;
          await api("PATCH", `/api/segments/${sid}`, { mark: value });
          line.className = "line" + (value ? " m-" + value : ""); line.dataset.mark = value;
          if (value === "action") toast(T("Ajouté aux actions à suivre", "Added to action items"));
        } else if (e.target.closest("[data-seg-comment]")) {
          const c = prompt(T("Votre commentaire", "Your comment"), ($(".cmt", line) || {}).textContent || "");
          if (c === null) return;
          await api("PATCH", `/api/segments/${sid}`, { comment: c });
          let el = $(".cmt", line); if (!el) { el = document.createElement("div"); el.className = "cmt"; $(".txt", line).after(el); }
          el.textContent = c || ""; if (!c) el.remove();
        } else if (e.target.closest("[data-seg-edit]")) {
          const t = prompt(T("Corriger le texte", "Edit text"), $(".txt", line).textContent);
          if (!t) return;
          await api("PATCH", `/api/segments/${sid}`, { text: t }); $(".txt", line).textContent = t;
        } else if (e.target.closest("[data-seg-del]")) {
          if (!confirm(T("Supprimer cette ligne ?", "Delete this line?"))) return;
          await api("DELETE", `/api/segments/${sid}`); line.remove();
        } else if (e.target.closest("[data-speaker]")) {
          const old = e.target.closest("[data-speaker]").textContent;
          const nw = prompt(T(`Renommer « ${old} » partout dans la réunion`, `Rename "${old}" everywhere`), old);
          if (!nw || nw === old) return;
          await api("POST", `/api/reunions/${id}/intervenants`, { old, new: nw });
          $$("[data-speaker]").forEach((s) => { if (s.textContent === old) s.textContent = nw; });
        }
      } catch (err) { fail(err); }
    });

    // ---- notes et commentaires
    const note = $("[data-note]");
    if (note) {
      let timer;
      note.addEventListener("input", () => {
        clearTimeout(timer); $("[data-note-state]").textContent = "…";
        timer = setTimeout(async () => {
          try { await api("PUT", `/api/reunions/${id}/note`, { body: note.value }); $("[data-note-state]").textContent = T("Enregistré", "Saved"); } catch (err) { $("[data-note-state]").textContent = err.message; }
        }, 700);
      });
    }
    const cf = $("form[data-comment-form]");
    cf && cf.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api("POST", `/api/reunions/${id}/commentaires`, { body: cf.body.value }); location.reload(); } catch (err) { fail(err); }
    });
    $$("[data-del-comment]").forEach((b) => b.addEventListener("click", async () => {
      try { await api("DELETE", `/api/commentaires/${b.dataset.delComment}`); b.closest("[data-comment]").remove(); } catch (err) { fail(err); }
    }));
  }

  // ---------------------------------------------------------------- enregistreur web (réunion sur place)
  const rec = $("[data-recorder]");
  if (rec) recorder(rec);

  function recorder(root) {
    const CHUNK = (+root.dataset.chunk || 15) * 1000;
    const btn = $("[data-rec]", root), stopBtn = $("[data-stop]", root), state = $("[data-rec-state]", root);
    let stream, meeting, started, timer, recorderObj, running = false, last = 0, wakeLock;
    const queue = []; // morceaux en attente d'envoi (coupures réseau)

    btn.addEventListener("click", async () => { if (!running) start(); });
    stopBtn.addEventListener("click", stop);

    async function start() {
      try {
        const mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
        stream = mic;
        if ($("[name=tab]", root).checked && navigator.mediaDevices.getDisplayMedia) {
          const disp = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
          const ctx = new AudioContext(), dest = ctx.createMediaStreamDestination();
          ctx.createMediaStreamSource(mic).connect(dest);
          if (disp.getAudioTracks().length) ctx.createMediaStreamSource(disp).connect(dest);
          disp.getVideoTracks().forEach((t) => t.stop());
          stream = dest.stream;
        }
      } catch (e) { toast(T("Micro refusé ou indisponible.", "Microphone blocked."), true); return; }
      try {
        meeting = await api("POST", "/api/direct/demarrer", { title: $("[name=title]", root).value || T("Réunion en direct", "Live meeting"), platform: "inperson", language: $("[name=language]", root).value });
      } catch (err) { fail(err); stream.getTracks().forEach((t) => t.stop()); return; }
      try { wakeLock = await navigator.wakeLock.request("screen"); } catch (_) { /* pas pris en charge */ }
      running = true; started = Date.now();
      btn.classList.add("on"); btn.innerHTML = '<svg class="i" aria-hidden="true"><use href="#i-stop"/></svg>'; stopBtn.hidden = false; $("[data-setup]", root).hidden = true;
      state.textContent = T("Enregistrement en cours…", "Recording…");
      meter(stream);
      timer = setInterval(() => {
        const s = Math.floor((Date.now() - started) / 1000);
        $("[data-clock]", root).textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
      }, 500);
      cycle();
      poll();
    }
    // Chaque morceau est un fichier complet : on arrête et relance l'enregistreur toutes les N secondes.
    function cycle() {
      if (!running) return;
      const offset = (Date.now() - started) / 1000;
      const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
      recorderObj = new MediaRecorder(stream, mime ? { mimeType: mime, audioBitsPerSecond: 32000 } : {});
      const parts = [];
      recorderObj.ondataavailable = (e) => e.data.size && parts.push(e.data);
      recorderObj.onstop = () => { queue.push({ blob: new Blob(parts, { type: recorderObj.mimeType || "audio/webm" }), offset }); flush(); };
      recorderObj.start();
      setTimeout(() => { if (recorderObj.state !== "inactive") recorderObj.stop(); cycle(); }, CHUNK);
    }
    let sending = false;
    async function flush() {
      if (sending || !queue.length) return;
      sending = true;
      while (queue.length) {
        const item = queue[0];
        const fd = new FormData(); fd.append("file", item.blob, "morceau.webm"); fd.append("offset", item.offset.toFixed(1));
        try { await api("POST", `/api/direct/${meeting.id}/morceau`, fd, true); queue.shift(); state.textContent = T("Enregistrement en cours…", "Recording…"); }
        catch (err) { if (err.status === 409) { queue.length = 0; break; } state.textContent = T("Réseau coupé : envoi en attente…", "Offline: retrying…"); await new Promise((r) => setTimeout(r, 5000)); }
      }
      sending = false;
    }
    async function poll() {
      if (!meeting) return;
      try {
        const r = await api("GET", `/api/reunions/${meeting.id}/etat?apres=${last}`);
        const box = $("[data-live-lines]");
        if (r.segments.length && box.querySelector("p.muted")) box.innerHTML = "";
        r.segments.forEach((s) => {
          last = Math.max(last, s.id);
          const d = document.createElement("div"); d.className = "line"; d.innerHTML = "<div class='t'></div><div><div class='who'></div><div class='txt'></div></div>";
          $(".t", d).textContent = `${String(Math.floor(s.start_s / 60)).padStart(2, "0")}:${String(Math.floor(s.start_s % 60)).padStart(2, "0")}`;
          $(".who", d).textContent = s.speaker; $(".txt", d).textContent = s.text; box.appendChild(d); box.scrollTop = box.scrollHeight;
        });
      } catch (_) {}
      if (running || queue.length) setTimeout(poll, 4000);
    }
    async function stop() {
      running = false; clearInterval(timer);
      if (recorderObj && recorderObj.state !== "inactive") recorderObj.stop();
      stream.getTracks().forEach((t) => t.stop());
      if (wakeLock) wakeLock.release().catch(() => {});
      busy(stopBtn, true); state.textContent = T("Envoi des derniers morceaux…", "Uploading last parts…");
      await new Promise((r) => setTimeout(r, 800));
      while (queue.length || sending) await new Promise((r) => setTimeout(r, 1000));
      try { const r = await api("POST", `/api/direct/${meeting.id}/terminer`); location.href = r.url; } catch (err) { fail(err); }
    }
    function meter(s) {
      try {
        const ctx = new AudioContext(), an = ctx.createAnalyser(); ctx.createMediaStreamSource(s).connect(an);
        const data = new Uint8Array(an.fftSize);
        const loop = () => { if (!running) return; an.getByteTimeDomainData(data); let peak = 0; for (const v of data) peak = Math.max(peak, Math.abs(v - 128)); $("[data-level]", root).style.width = Math.min(100, peak * 1.6) + "%"; requestAnimationFrame(loop); };
        loop();
      } catch (_) {}
    }
  }

  // ---------------------------------------------------------------- chat IA
  const chatBox = $("[data-chat]");
  if (chatBox) {
    let chatId = chatBox.dataset.chat;
    const pick = $("#dlg-pick");
    $("[data-pick-search]", pick).addEventListener("input", (e) => {
      const q = e.target.value.toLowerCase();
      $$("label", pick).forEach((l) => (l.hidden = q && !l.textContent.toLowerCase().includes(q)));
    });
    const selectedIds = () => $$("input[type=checkbox]:checked", pick).map((c) => +c.value);
    $("[data-pick-ok]", pick).addEventListener("click", async () => {
      try {
        if (chatId) { await api("PUT", `/api/chat/${chatId}/reunions`, { meeting_ids: selectedIds() }); location.reload(); }
        else { const r = await api("POST", "/api/chat", { meeting_ids: selectedIds() }); location.href = "/chat/" + r.id; }
      } catch (err) { fail(err); }
    });
    const form = $("form[data-chat-form]");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = form.body.value.trim(); if (!text) return;
      const btn = $("button", form); busy(btn, true);
      try {
        if (!chatId) { const r = await api("POST", "/api/chat", { meeting_ids: [], question: text }); chatId = r.id; history.replaceState(null, "", "/chat/" + chatId); }
        const msgs = $("[data-msgs]"); const empty = $(".empty", msgs); if (empty) empty.remove();
        const u = document.createElement("div"); u.className = "bubble user"; u.textContent = text; msgs.appendChild(u);
        form.reset();
        const r = await api("POST", `/api/chat/${chatId}/messages`, { body: text });
        const a = document.createElement("div"); a.className = "bubble assistant"; a.innerHTML = `<div class="prose">${r.html}</div>`; msgs.appendChild(a);
        a.scrollIntoView({ behavior: "smooth" });
      } catch (err) { fail(err); }
      busy(btn, false);
    });
    const cd = $("[data-chat-delete]");
    cd && cd.addEventListener("click", async () => { if (confirm(T("Supprimer cette conversation ?", "Delete this conversation?"))) { await api("DELETE", `/api/chat/${chatId}`); location.href = "/chat"; } });
  }

  // ---------------------------------------------------------------- invites IA : pré-remplissage
  document.addEventListener("click", (e) => {
    const ed = e.target.closest("[data-prompt-edit]"), nw = e.target.closest("[data-prompt-new]");
    if (!ed && !nw) return;
    const f = $("#dlg-prompt form"); f.reset(); f.prompt_id.value = "";
    if (ed) { const p = JSON.parse(ed.dataset.promptEdit); f.prompt_id.value = p.id || ""; f.title.value = p.title || ""; f.prompt.value = p.prompt || ""; f.group_name.value = p.group_name || ""; f.shared.checked = !!p.shared; }
  });

  // ---------------------------------------------------------------- éditeur de flux
  const wfForm = $("form[data-wf-form]");
  if (wfForm) {
    const data = JSON.parse($("#wf-data").textContent);
    let steps = data.steps || [];
    const box = $("[data-steps]");
    const contentOptions = (val) => {
      const opts = [["rapport", T("Le rapport (à retenir, décisions, actions)", "The report")], ["precedent", T("Le texte de l'étape IA précédente", "Previous AI step output")], ["transcription", T("La transcription complète", "Full transcript")], ["actions", T("Les actions à suivre", "Action items")]]
        .concat(data.quick.map((k, i) => ["ai:" + k, "IA : " + data.labels[i]]));
      const isCustom = val && val.startsWith("custom:");
      return opts.map(([v, l]) => `<option value="${v}" ${v === val ? "selected" : ""}>${l}</option>`).join("") + `<option value="custom:" ${isCustom ? "selected" : ""}>${T("Consigne IA personnalisée…", "Custom AI instruction…")}</option>`;
    };
    const esc = (s) => String(s || "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    const titles = { ai: T("Générer avec l'IA", "Generate with AI"), email: T("Envoyer un courriel", "Send an email"), whatsapp: "WhatsApp", slack: "Slack", webhook: "Webhook", tag: T("Ajouter une étiquette", "Add a tag"), space: T("Ranger dans un espace", "File into a space") };
    function render() {
      box.innerHTML = "";
      steps.forEach((s, i) => {
        const c = document.createElement("div"); c.className = "card"; c.style.marginTop = "10px";
        let body = "";
        const custom = s.content && s.content.startsWith("custom:") ? s.content.slice(7) : "";
        if (["ai", "email", "webhook", "slack"].includes(s.type)) body += `<label>${T("Contenu", "Content")}</label><select data-k="content">${contentOptions(s.content || (s.type === "ai" ? "ai:express" : "rapport"))}</select><textarea data-k="custom" placeholder="${T("Votre consigne", "Your instruction")}" ${custom ? "" : "hidden"}>${esc(custom)}</textarea>`;
        if (s.type === "email") body += `<label>${T("Destinataires (« moi » ou adresses séparées par des virgules)", "Recipients")}</label><input type="text" data-k="to" value="${esc(s.to || "moi")}">`;
        if (s.type === "whatsapp") body += `<label>${T("Numéro (« moi » = votre numéro relié)", "Number")}</label><input type="text" data-k="to" value="${esc(s.to || "moi")}">`;
        if (s.type === "slack" || s.type === "webhook") body += `<label>${s.type === "slack" ? T("Adresse du webhook Slack entrant", "Slack incoming webhook URL") : T("Adresse du webhook (Make, Zapier, n8n…)", "Webhook URL")}</label><input type="url" data-k="url" value="${esc(s.url)}" placeholder="https://…">${s.hint ? `<small class="muted">${esc(s.hint)}</small>` : ""}`;
        if (s.type === "tag") body += `<label>${T("Étiquette", "Tag")}</label><input type="text" data-k="label" value="${esc(s.label)}">`;
        if (s.type === "space") body += `<label>${T("Espace", "Space")}</label><select data-k="space_id">${data.spaces.map((sid, j) => `<option value="${sid}" ${+s.space_id === sid ? "selected" : ""}>${esc(data.spaceNames[j])}</option>`).join("")}</select>`;
        c.innerHTML = `<div class="row" style="justify-content:space-between"><b>${i + 1}. ${titles[s.type] || s.type}</b><span><button type="button" class="icon-btn" data-up>↑</button><button type="button" class="icon-btn" data-rm><svg class="i" aria-hidden="true"><use href="#i-x"/></svg></button></span></div>${body}`;
        c.addEventListener("input", (e) => {
          const k = e.target.dataset.k; if (!k) return;
          if (k === "content") { const ta = $("[data-k=custom]", c); ta.hidden = e.target.value !== "custom:"; s.content = e.target.value === "custom:" ? "custom:" + ta.value : e.target.value; }
          else if (k === "custom") s.content = "custom:" + e.target.value;
          else s[k] = e.target.value;
        });
        $("[data-rm]", c).onclick = () => { steps.splice(i, 1); render(); };
        $("[data-up]", c).onclick = () => { if (i) { [steps[i - 1], steps[i]] = [steps[i], steps[i - 1]]; render(); } };
        box.appendChild(c);
      });
    }
    render();
    $$("[data-add-step]").forEach((b) => b.addEventListener("click", () => {
      const t = b.dataset.addStep;
      steps.push({ type: t, ...(t === "email" ? { to: "moi", content: "rapport" } : t === "ai" ? { content: "ai:express" } : t === "whatsapp" ? { to: "moi" } : t === "space" ? { space_id: data.spaces[0] } : {}) });
      render();
    }));
    wfForm.addEventListener("submit", () => {
      const cond = {}; $$("[data-cond]", wfForm).forEach((i) => { if (i.value.trim()) cond[i.dataset.cond] = i.value.trim(); });
      wfForm.condition_json.value = JSON.stringify(cond); wfForm.steps_json.value = JSON.stringify(steps);
    });
  }

  // ---------------------------------------------------------------- outils IA
  const tool = $("form[data-tool]");
  tool && tool.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("button", tool); busy(btn, true);
    try { const r = await api("POST", "/api/outils/texte", { text: tool.text.value, task: tool.task.value, language: tool.language.value }); const o = $("[data-tool-out]"); o.innerHTML = r.html; o.hidden = false; } catch (err) { fail(err); }
    busy(btn, false);
  });

  // ---------------------------------------------------------------- tarifs
  const period = $("[data-period]");
  if (period) {
    const set = (p) => {
      $$("[data-p]", period).forEach((b) => b.classList.toggle("on", b.dataset.p === p));
      $$("[data-show]").forEach((el) => (el.hidden = el.dataset.show !== p));
      const f = $("#dlg-buy form"); if (f && f.period) f.period.value = p;
    };
    period.addEventListener("click", (e) => { const b = e.target.closest("[data-p]"); if (b) set(b.dataset.p); });
    set("year");
    document.addEventListener("click", (e) => {
      const b = e.target.closest("[data-buy]"); if (!b) return;
      const d = $("#dlg-buy"), f = $("form", d);
      if (f.plan) {
        f.plan.value = b.dataset.buy;
        $("[data-buy-label]", d).textContent = b.closest(".plan").querySelector("h2").textContent + " · " + (f.period.value === "year" ? T("annuel", "yearly") : T("mensuel", "monthly"));
        $("[data-seats]", d).hidden = b.dataset.buy === "pro";
        if (b.dataset.buy === "pro") f.seats.value = 1;
      }
      d.showModal();
    });
  }
})();
