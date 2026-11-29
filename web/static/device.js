// Empreinte de l'appareil pour le forfait gratuit (un seul par appareil).
// Aucune donnée personnelle : seulement des réglages techniques, réduits à une empreinte illisible.
(function () {
  function hex(buf) { return Array.prototype.map.call(new Uint8Array(buf), function (b) { return ("0" + b.toString(16)).slice(-2); }).join(""); }
  function weak(s) { var h1 = 0x811c9dc5, h2 = 0x01000193, out = ""; for (var k = 0; k < 8; k++) { for (var i = 0; i < s.length; i++) { h1 ^= s.charCodeAt(i) + k; h1 = Math.imul(h1, h2) >>> 0; } out += ("0000000" + h1.toString(16)).slice(-8); } return out; }
  function sha(s) { try { return crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)).then(hex); } catch (e) { return Promise.resolve(weak(s)); } }
  function deviceId() {
    var id = null;
    try { id = localStorage.getItem("pal_did"); } catch (e) {}
    if (!id) {
      var a = new Uint8Array(16); (window.crypto || {}).getRandomValues ? crypto.getRandomValues(a) : a.forEach(function (_, i) { a[i] = Math.random() * 256; });
      id = hex(a);
      try { localStorage.setItem("pal_did", id); } catch (e) {}
    }
    return id;
  }
  function canvas() {
    try { var c = document.createElement("canvas"); c.width = 220; c.height = 40; var x = c.getContext("2d");
      x.textBaseline = "top"; x.font = "16px Arial"; x.fillStyle = "#33389A"; x.fillRect(0, 0, 220, 40);
      x.fillStyle = "#F5F1EA"; x.fillText("Palabre ⌘ 12345 éàç", 4, 10); return c.toDataURL(); } catch (e) { return ""; }
  }
  var n = navigator, s = screen;
  var parts = [n.userAgent, n.language, (n.languages || []).join(","), n.platform, n.hardwareConcurrency, n.deviceMemory,
    n.maxTouchPoints, s.width + "x" + s.height + "x" + s.colorDepth, window.devicePixelRatio,
    (Intl.DateTimeFormat().resolvedOptions() || {}).timeZone, canvas()].join("|");
  Promise.all([sha(deviceId()), sha(parts)]).then(function (r) {
    document.querySelectorAll("input[name=fp]").forEach(function (i) { i.value = r[0] + "." + r[1]; });
  });
})();
