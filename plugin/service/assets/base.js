
(function () {
  var base = document.createElement("base");
  base.href = location.pathname.replace(/\/+$/, "") + "/files/";
  document.currentScript.after(base);
  ["pushState", "replaceState"].forEach(function (name) {
    var made = history[name];
    history[name] = function (state, title, url) {
      if (typeof url === "string" && url.charAt(0) === "#") url = location.href.split("#")[0] + url;
      return made.call(history, state, title, url);
    };
  });
  window.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    var link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
    var href = link && link.getAttribute("href");
    if (!href || href.charAt(0) !== "#" || (link.getAttribute("target") || "_self") !== "_self") return;
    event.preventDefault();
    location.hash = href;
  });
  // A script that sends the page to a fragment (`location.href = "#x"`).
  if (window.navigation) window.navigation.addEventListener("navigate", function (event) {
    var url = event.destination.url;
    if (!event.cancelable || url.indexOf(document.baseURI + "#") !== 0) return;
    event.preventDefault();
    location.hash = url.slice(url.indexOf("#"));
  });
})();
