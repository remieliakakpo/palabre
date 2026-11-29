// Document hors écran : capture le son de l'onglet (et le micro), le fait réentendre, et découpe en morceaux autonomes.
let streams = [], ctx, recorder, timer, startedAt, chunkMs, running = false;

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg.target !== "offscreen") return false;
  if (msg.type === "record") record(msg).then(() => reply({ok: true}), (e) => {
    chrome.runtime.sendMessage({type: "record-error", error: e.message || String(e)});
    reply({error: String(e)});
  });
  if (msg.type === "stop") { finish(); reply({ok: true}); }
  return true;
});

async function record({streamId, mic, chunk}) {
  chunkMs = (chunk || 15) * 1000;
  const tab = await navigator.mediaDevices.getUserMedia({audio: {mandatory: {chromeMediaSource: "tab", chromeMediaSourceId: streamId}}, video: false});
  streams.push(tab);
  ctx = new AudioContext();
  const dest = ctx.createMediaStreamDestination();
  const tabSrc = ctx.createMediaStreamSource(tab);
  tabSrc.connect(dest);
  tabSrc.connect(ctx.destination); // sinon l'utilisateur n'entend plus la réunion
  if (mic) {
    try {
      const m = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}});
      streams.push(m);
      ctx.createMediaStreamSource(m).connect(dest);
    } catch (e) { console.warn("Micro non autorisé, seul le son de l'onglet est transcrit", e); }
  }
  running = true;
  startedAt = Date.now();
  cycle(dest.stream);
}

// MediaRecorder est relancé à chaque morceau : chaque fichier a son propre en-tête et se transcrit seul.
function cycle(stream) {
  if (!running) return;
  const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "audio/webm";
  const offset = (Date.now() - startedAt) / 1000;
  const parts = [];
  recorder = new MediaRecorder(stream, {mimeType: mime, audioBitsPerSecond: 48000});
  recorder.ondataavailable = (e) => e.data.size && parts.push(e.data);
  recorder.onstop = async () => {
    const blob = new Blob(parts, {type: mime});
    if (blob.size > 2000) {
      const bytes = Array.from(new Uint8Array(await blob.arrayBuffer()));
      chrome.runtime.sendMessage({type: "chunk", bytes, mime, offset});
    }
    if (running) cycle(stream);
  };
  recorder.start();
  timer = setTimeout(() => recorder.state === "recording" && recorder.stop(), chunkMs);
}

function finish() {
  running = false;
  clearTimeout(timer);
  if (recorder && recorder.state === "recording") recorder.stop();
  setTimeout(() => { streams.forEach((s) => s.getTracks().forEach((t) => t.stop())); ctx && ctx.close(); }, 500);
}
