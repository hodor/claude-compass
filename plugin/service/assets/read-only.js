
(function () {
  var made = window.CompassCharacter;
  if (!made || typeof made.create !== "function" || !document.body) return;
  var words = "To read: nothing to answer";
  made.create({ doc: document, root: document.body, look: "state_lifecycle_open", words: function () { return words; } });
})();
