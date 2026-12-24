
if (window.top === window.self) {
  var bar = location.pathname.replace(/^(\/r\/[^\/]+)\/[0-9]+\/([0-9a-f]{64})\/*$/, "$1/$2");
  if (bar !== location.pathname) location.replace(bar);
}
