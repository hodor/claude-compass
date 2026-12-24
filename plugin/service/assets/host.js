
(function () {
  if (!window.CompassNotes) return;
  // The page runs in an origin of its own and calls nothing on the service: the review bar around it
  // hears its messages, makes the calls and hands back what they answer.
  var bar = window.parent && window.parent !== window ? window.parent : null;
  var listeners = [];
  var draftRev = 0;
  // Whether the page has started its change tour.
  var toured = false;
  var notice = null;
  function showNotice(show, words) {
    if (show && !notice) {
      notice = document.createElement("div");
      notice.setAttribute("role", "alert");
      notice.textContent = words || "not saved: run compass review --serve";
      notice.style.cssText = "position:fixed;left:50%;top:8px;transform:translateX(-50%);z-index:2147483647;" +
        "padding:6px 12px;border-radius:6px;background:#3a1d1d;color:#f3d6d6;font:13px system-ui,sans-serif";
      document.body.appendChild(notice);
    } else if (!show && notice) {
      notice.remove();
      notice = null;
    }
  }
  function deliver(message) {
    for (var i = 0; i < listeners.length; i++) listeners[i](message);
  }
  var state = {};
  try {
    state = JSON.parse(document.getElementById("compass-notes-state").textContent) || {};
  } catch (e) {
    state = {};
  }
  var served = typeof state.page === "string" && /^[0-9a-f]{64}$/.test(state.page) ? state.page : "";
  // The name of this load of the page, which each message carries. A message about notes says which
  // ids the page was loaded with, and one that names notes takes along their copies as last posted,
  // so the service knows a note the page made though no save of it arrived.
  var view = typeof state.view === "string" ? state.view : "";
  var loaded = ((state.saved && state.saved.notes) || []).map(function (note) { return note && note.id; });
  var posted = [];
  function nameNotes(message) {
    if (message.type === "notes") posted = message.notes || [];
    var ids = message.type === "send" ? message.notes || []
      : message.type === "draft" || message.type === "move-accepted" ? [message.note] : null;
    if (!ids) return message.type === "notes" ? { view: view, loaded: loaded } : { view: view };
    return { view: view, loaded: loaded, of: posted.filter(function (note) { return ids.indexOf(note.id) >= 0; }) };
  }
  var channel = typeof state.channel === "string" ? state.channel : "";
  var instance = Date.now().toString(36) + Math.random().toString(36).slice(2);
  // A message posted to a bar that does not listen yet is lost, so what the layer posts waits here
  // until the bar says it relays. A bar that never says so fails the sends and shows the notice.
  var relayed = false;
  var held = [];
  function tellBar(message) {
    if (bar) bar.postMessage(message, "*");
  }
  function failSend(message, error) {
    if (message && message.type === "send") deliver({ type: "send-failed", n: message.n, error: error });
  }
  function relayBegan() {
    relayed = true;
    showNotice(false);
    held.splice(0).forEach(tellBar);
  }
  function giveUp() {
    if (relayed) return;
    showNotice(true, "not saved: reload this tab");
    held = held.filter(function (waiting) {
      failSend(waiting.message, "the review bar does not answer");
      return waiting.message.type !== "send";
    });
  }
  function announce() {
    tellBar({ type: "compass-ready", channel: channel, instance: instance, page: served, view: view,
      finished: state.finished === true, toured: toured });
  }
  var host = {
    post: function (message) {
      if (message && message.type === "tour-hand") {
        tellBar({ type: "compass-tour", document: message.position, order: message.order });
        return;
      }
      if (message && message.type === "questions") {
        tellBar({ type: "compass-questions", total: message.total, open: message.open,
          ids: message.ids, first: message.first });
        return;
      }
      var body = message;
      if (message && message.type === "tour") toured = true;
      if (message && message.type === "tour" && served) body = Object.assign({}, message, { page: served });
      if (message && message.type === "draft") {
        draftRev += 1;
        body = Object.assign({}, message, { rev: draftRev });
      }
      if (!bar) {
        showNotice(true);
        failSend(message, "the page is outside its review bar");
        return;
      }
      if (view && body) body = Object.assign({}, body, nameNotes(body));
      // The message crosses as its JSON text would read, the form the service takes.
      var carried = { type: "compass-post", channel: channel, message: JSON.parse(JSON.stringify(body)) };
      if (relayed) tellBar(carried); else held.push(carried);
    },
    listen: function (handler) {
      listeners.push(handler);
    }
  };
  CompassNotes.boot(host);
  if (!bar) return;
  // A page inside the review bar asks the bar to load its new copy out of sight and swap it in; one
  // the bar does not answer reloads itself.
  function reloadPage() {
    var answered = false;
    window.addEventListener("message", function (event) {
      if (event.source === window.parent && event.data && event.data.type === "compass-reload-ack") answered = true;
    });
    window.parent.postMessage({ type: "compass-reload" }, "*");
    setTimeout(function () { if (!answered) location.reload(); }, 500);
  }
  window.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== window.parent || !data || typeof data.type !== "string") return;
    if (data.type === "compass-tour-at") deliver({ type: "tour-at", order: data.order });
    else if (data.type === "compass-answered") deliver({ type: "answer-state", state: "saved_waiting", local: true });
    else if (data.type === "compass-question-go") deliver({ type: "question-go", id: data.id });
    else if (data.type === "compass-hello") announce();
    else if (data.type === "compass-relay") relayBegan();
    else if (data.type === "compass-notice") showNotice(data.show === true);
    else if (data.type === "compass-reload-now") {
      deliver({ type: "page", state: "reloading" });
      reloadPage();
    } else if (data.type === "page-changed") deliver({ type: "page", state: "stale" });
    else if (data.type.indexOf("compass-") !== 0) deliver(data);
  });
  window.addEventListener("pagehide", function () { tellBar({ type: "compass-bye", channel: channel }); });
  announce();
  setTimeout(giveUp, 5000);
})();
