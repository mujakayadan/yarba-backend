(function () {
  var cfg = window.YARBA_ANALYTICS_CONFIG;
  if (!cfg || !cfg.apiUrl || !cfg.subdomain) return;

  var SID_KEY = "yarba_sid";
  function createRandomId() {
    if (typeof crypto === "undefined") return undefined;
    if (typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
    if (typeof crypto.getRandomValues === "function") {
      var bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      return Array.from(bytes, function (b) {
        return b.toString(16).padStart(2, "0");
      }).join("");
    }
    return undefined;
  }

  function getSessionId() {
    try {
      var existing = sessionStorage.getItem(SID_KEY);
      if (existing) return existing;
      var generated = createRandomId();
      if (!generated) return undefined;
      sessionStorage.setItem(SID_KEY, generated);
      return generated;
    } catch (_e) {
      return undefined;
    }
  }

  function sendEvent(eventName, target, extraMetadata) {
    var payload = {
      subdomain: cfg.subdomain,
      site: cfg.site || "portfolio",
      event: eventName,
      path: window.location.pathname || "/",
      referrer: document.referrer || undefined,
      sessionId: getSessionId(),
      metadata: Object.assign(
        { title: (document.title || "").slice(0, 120), lang: document.documentElement.lang || "en" },
        extraMetadata || {}
      ),
    };
    if (target) payload.target = String(target).slice(0, 256);

    var body = JSON.stringify(payload);
    try {
      if (typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function") {
        var blob = new Blob([body], { type: "text/plain;charset=UTF-8" });
        if (navigator.sendBeacon(cfg.apiUrl, blob)) return;
      }
    } catch (_e) {
      // Fall through to keepalive fetch
    }
    try {
      fetch(cfg.apiUrl, {
        method: "POST",
        mode: "cors",
        keepalive: true,
        headers: { "Content-Type": "text/plain" },
        body: body,
      }).catch(function () {});
    } catch (_e) {}
  }

  window.yarbaTrack = sendEvent;

  var pageEvent = document.body && document.body.getAttribute("data-yarba-page-event");
  var pageTarget = document.body && document.body.getAttribute("data-yarba-target");
  sendEvent(pageEvent || "page_view", pageTarget || undefined);

  document.addEventListener("click", function (ev) {
    var el = ev.target && ev.target.closest ? ev.target.closest("[data-yarba-event]") : null;
    if (!el) return;
    var eventName = el.getAttribute("data-yarba-event");
    if (!eventName) return;
    var target = el.getAttribute("data-yarba-target") || el.getAttribute("href") || el.textContent;
    sendEvent(eventName, (target || "").trim());
  });
})();
