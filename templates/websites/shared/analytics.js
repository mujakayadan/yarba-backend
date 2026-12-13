(function () {
  var cfg = window.YARBA_ANALYTICS_CONFIG;
  if (!cfg || !cfg.apiUrl || !cfg.subdomain) return;

  var SID_KEY = "yarba_sid";
  function getSessionId() {
    try {
      var existing = sessionStorage.getItem(SID_KEY);
      if (existing) return existing;
      var generated =
        typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
          ? crypto.randomUUID()
          : "sid-" + Math.random().toString(36).slice(2) + Date.now().toString(36);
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
