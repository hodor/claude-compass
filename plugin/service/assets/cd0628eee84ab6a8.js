/* compass bar: reading script */

(function () {
  if (typeof navigator !== "undefined" && /Claude\/\d+/.test(navigator.userAgent)) document.documentElement.classList.add("in-claude-app");
  var scope = typeof window !== "undefined" ? window : {};
  var base = location.pathname.replace(/\/+$/, "");
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role=tab]'));
  var closed = document.body.hasAttribute("data-finished");
  function panel(i) { return document.getElementById("panel-" + i); }
  var deckNav = document.querySelector(".deck-nav");
  function shownFrame() {
    return document.querySelector("[role=tabpanel]:not([hidden]) .stage iframe");
  }
  function renderDeck() {
    if (!deckNav) return;
    var frame = shownFrame();
    var seen = frame && frame.deckState;
    deckNav.hidden = !seen;
    if (!seen) return;
    deckNav.querySelector(".deck-count").textContent = seen.sinceOpen ? "" : (seen.count || "");
    deckNav.querySelector("[data-deck=previous]").disabled = !!(seen.sinceOpen || seen.first);
    deckNav.querySelector("[data-deck=next]").disabled = !!(!seen.sinceOpen && seen.last);
    var since = deckNav.querySelector("[data-deck=since]");
    since.hidden = !seen.since;
    since.setAttribute("aria-pressed", seen.sinceOpen ? "true" : "false");
  }
  function show(i) {
    tabs.forEach(function (tab) {
      var on = tab.getAttribute("data-document") === String(i);
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      panel(tab.getAttribute("data-document")).hidden = !on;
    });
    renderDeck();
  }
  window.addEventListener("message", function (event) {
    var data = event.data;
    if (!data || data.type !== "compass-deck") return;
    Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
      if (frame.contentWindow !== event.source) return;
      frame.deckState = data;
      if (!data.hosted) event.source.postMessage({ type: "compass-deck-host" }, "*");
    });
    renderDeck();
  });
  if (deckNav) {
    Array.prototype.forEach.call(deckNav.querySelectorAll("[data-deck]"), function (button) {
      button.addEventListener("click", function () {
        var frame = shownFrame();
        if (frame && frame.contentWindow) {
          frame.contentWindow.postMessage({ type: "compass-deck-command", command: button.getAttribute("data-deck") }, "*");
        }
      });
    });
  }
  tabs.forEach(function (tab, at) {
    tab.addEventListener("click", function () { show(tab.getAttribute("data-document")); });
    tab.addEventListener("keydown", function (event) {
      var to = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : null;
      if (to === null) return;
      to = (to + tabs.length) % tabs.length;
      show(tabs[to].getAttribute("data-document"));
      tabs[to].focus();
      event.preventDefault();
    });
  });
  var closeButton = document.querySelector("[data-action=close]");
  var note = document.querySelector(".done-note");
  function notClosed() {
    if (closeButton) closeButton.disabled = false;
    if (note) note.textContent = "Not closed. Run compass review --serve.";
  }
  if (closeButton && !closed) closeButton.addEventListener("click", function () {
    closeButton.disabled = true;
    fetch(base + "/close", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      cache: "no-store",
      referrerPolicy: "no-referrer"
    }).then(function (response) {
      if (response.status === 200 || response.status === 410) location.reload(); else notClosed();
    }).catch(notClosed);
  });
  function unescapeText(text) {
    return text.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
      .replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
  }
  var waitingList = document.querySelector(".waiting-on-you");
  // A bar that carries the mark of its review (`data-at`) hears of every change from its `live`
  // request, so it looks on no timer.
  function pushed() {
    return Boolean(waitingList && waitingList.getAttribute && waitingList.getAttribute("data-at"));
  }
  // The review of the page, when it waits, counts in the tab title beside the listed ones.
  var own = waitingList && waitingList.getAttribute && waitingList.getAttribute("data-own") ? 1 : 0;
  // The list of other reviews waiting on the human and the tab title's count come from each new
  // copy of the bar.
  function showWaiting(text) {
    var found = /<nav class="waiting-on-you" data-count="(\d+)"([^>]*)>([\s\S]*?)<\/nav>/.exec(text);
    if (!found || !waitingList) return;
    own = / data-own="/.test(found[2]) ? 1 : 0;
    // A pushed bar keeps its list, with what it was asked to show, by difference.
    if (!pushed()) {
      waitingList.innerHTML = found[3];
      waitingList.setAttribute("data-count", found[1]);
      waitingList.hidden = found[1] === "0";
      bindMore();
    }
    var title = /<title>([\s\S]*?)<\/title>/.exec(text);
    if (title) document.title = unescapeText(title[1]);
  }
  // The list holds the newest of the reviews waiting: `20`, or as many as the
  // human has asked to see (`asked`).
  var asked = 0;
  // The bar holds no token but its own: a link to another review goes through the bar's `go` route.
  function goTo(review) { return base + "?go=" + encodeURIComponent(review) + "#first-question"; }
  function waitingItems() {
    var list = waitingList.getElementsByTagName("ul")[0];
    if (!list) {
      waitingList.appendChild(document.createElement("p"));
      list = document.createElement("ul");
      waitingList.appendChild(list);
    }
    return list;
  }
  function dropWaiting(list, review) {
    var address = goTo(review);
    var links = list.getElementsByTagName("a");
    for (var k = links.length - 1; k >= 0; k--) {
      if (links[k].getAttribute("href") === address) list.removeChild(links[k].parentNode);
    }
  }
  function waitingItem(entry) {
    var item = document.createElement("li");
    var link = document.createElement("a");
    link.setAttribute("href", goTo(entry[0]));
    link.textContent = entry[1];
    item.appendChild(link);
    return item;
  }
  function bindMore() {
    var button = waitingList && waitingList.getElementsByTagName && waitingList.getElementsByTagName("button")[0];
    if (button) button.onclick = showMore;
    return button;
  }
  function showCount(count) {
    var shown = waitingItems().getElementsByTagName("a").length;
    waitingList.getElementsByTagName("p")[0].textContent = "Waiting on you (" + count + ")";
    var button = bindMore();
    if (!button && count > shown) {
      button = document.createElement("button");
      button.setAttribute("type", "button");
      button.textContent = "Show more";
      button.onclick = showMore;
      waitingList.appendChild(button);
    }
    if (button) button.hidden = count <= shown;
    waitingList.setAttribute("data-count", String(count));
    waitingList.hidden = count === 0;
    var title = String(document.title || "").replace(/^\(\d+ waiting\) /, "");
    var waits = count + own;
    document.title = waits ? "(" + waits + " waiting) " + title : title;
  }
  function showMore() {
    var from = waitingItems().getElementsByTagName("a").length;
    fetch(base + "/waiting?after=" + from, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      return response.json();
    }).then(function (more) {
      var list = waitingItems();
      more.items.forEach(function (entry) {
        dropWaiting(list, entry[0]);
        list.appendChild(waitingItem(entry));
      });
      asked = list.getElementsByTagName("a").length;
      showCount(more.count);
    }).catch(function () {});
  }
  bindMore();
  // The reviews waiting on the human change by difference: `news` adds and removes links, newest
  // first, and says how many there are.
  scope.compassWaiting = function (news) {
    if (!waitingList || !document.createElement) return;
    var list = waitingItems();
    if (news.reset) { list.textContent = ""; asked = 0; }
    (news.remove || []).forEach(function (review) { dropWaiting(list, review); });
    (news.add || []).slice().reverse().forEach(function (entry) {
      dropWaiting(list, entry[0]);
      list.insertBefore(waitingItem(entry), list.firstChild);
    });
    var links = list.getElementsByTagName("a");
    for (var k = links.length - 1; k >= Math.max(20, asked); k--) {
      list.removeChild(links[k].parentNode);
    }
    showCount(typeof news.count === "number" ? news.count : list.getElementsByTagName("a").length);
  };
  // The service tells this page when its review changes (`live`): the bar is read once, so a
  // review closed by time or by a newer request shows as finished. A hidden tab reads on its
  // return, and a read that failed is tried again, further apart each time.
  var delay = 3000;
  var paused = false;
  var waiting = 0;
  function look() {
    if (waiting) { clearTimeout(waiting); waiting = 0; }
    if (document.hidden) { paused = true; return; }
    fetch(base, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      if (response.status >= 500) throw new Error("not served");
      return response.text();
    }).then(function (text) {
      delay = 3000;
      if (/<body[^>]*data-finished/.test(text)) { location.reload(); return; }
      showWaiting(text);
    }).catch(function () {
      if (waiting) clearTimeout(waiting);
      waiting = setTimeout(look, delay);
      delay = Math.min(delay * 2, 30000);
    });
  }
  if (!closed) scope.compassChanged = look;
  if (document.addEventListener) document.addEventListener("visibilitychange", function () {
    if (!document.hidden && (paused || waiting)) { paused = false; look(); }
  });
  show(tabs.length ? tabs[0].getAttribute("data-document") : 0);
})();


(function () {
  if (typeof fetch !== "function" || typeof location === "undefined") return;
  var scope = typeof window !== "undefined" ? window : {};
  var base = location.pathname.replace(/\/+$/, "");
  var letters = "abcdefghijklmnopqrstuvwxyz0123456789";
  // A reload keeps the page's id, so a move queued for the page reaches it: the id is set down
  // when the page is left, and the page that loads at this address in the same tab takes it.
  var slot = "compass-page:" + base;
  var id = "";
  try { id = sessionStorage.getItem(slot) || ""; sessionStorage.removeItem(slot); } catch (error) {}
  while (id.length < 20) id += letters.charAt(Math.floor(Math.random() * letters.length));
  if (scope.addEventListener) scope.addEventListener("pagehide", function () {
    try { sessionStorage.setItem(slot, id); } catch (error) {}
  });
  var notice = null;
  function offer(address) {
    if (!document.createElement || !document.body) return;
    if (!notice) {
      notice = document.createElement("p");
      notice.setAttribute("class", "review-waiting");
      notice.setAttribute("role", "status");
      notice.appendChild(document.createTextNode("A new review is waiting "));
      var link = document.createElement("a");
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener");
      link.textContent = "Open it";
      notice.appendChild(link);
      document.body.insertBefore(notice, document.body.firstChild);
    }
    notice.getElementsByTagName("a")[0].setAttribute("href", address);
  }
  var nav = document.querySelector ? document.querySelector(".waiting-on-you") : null;
  // The bar was drawn at version `data-seen` of the waiting list with `data-at` as its review's
  // mark; the answer is news when either differs.
  function address() {
    var query = base + "/live?page=" + id;
    var seen = nav && nav.getAttribute && nav.getAttribute("data-seen");
    var at = nav && nav.getAttribute && nav.getAttribute("data-at");
    if (seen) query += "&seen=" + seen;
    if (at) query += "&at=" + at;
    return query;
  }
  // A request that failed is sent again, in a hidden tab too, further apart each time, and at once
  // when the tab comes into view. `waiting` is the timer of that next try.
  var retry = 1000;
  var waiting = 0;
  function sendAgain() {
    waiting = 0;
    live();
  }
  if (document.addEventListener) document.addEventListener("visibilitychange", function () {
    if (!document.hidden && waiting) { clearTimeout(waiting); sendAgain(); }
  });
  function live() {
    var asked = Date.now();
    fetch(address(), { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      if (!response.ok) throw new Error("refused");
      return response.json();
    }).then(function (answer) {
      retry = 1000;
      var move = answer && answer.move;
      if (typeof move === "string" && /^\/r\/[^\/]+\/[^\/]+$/.test(move)) {
        if (typeof scope.compassUnsaved === "function" && scope.compassUnsaved()) offer(move);
        else { location.replace(move); return; }
      }
      if (answer && answer.changed && nav) {
        nav.setAttribute("data-at", answer.changed);
        if (typeof scope.compassChanged === "function") scope.compassChanged();
      }
      if (answer && answer.waiting && nav) {
        nav.setAttribute("data-seen", String(answer.waiting.seen));
        if (typeof scope.compassWaiting === "function") scope.compassWaiting(answer.waiting);
      }
      if (Date.now() - asked < 250) setTimeout(live, 250); else live();
    }).catch(function () {
      waiting = setTimeout(sendAgain, retry);
      retry = Math.min(retry * 2, 30000);
    });
  }
  live();
})();
