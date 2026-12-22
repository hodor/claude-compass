// Page runtime of an animation on a card: the mount element, the Play, Pause and Replay
// buttons, the reduced-motion rule and the record the probe reads (`window.__motion`).
(function () {
  "use strict";
  var root = document.getElementById("compass-motion-root");
  window.COMPASS_MOUNT = root;
  var state = window.__motion = {
    registered: false, registeredAt: null, firstFrameAt: null, errors: [],
    reduced: !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches)
  };
  function note(message) { state.errors.push(String(message)); }
  window.addEventListener("error", function (event) { note(event.message || event.error); });
  window.addEventListener("unhandledrejection", function (event) { note(event.reason); });

  function button(id, words) {
    var found = document.getElementById(id);
    if (found) return found;
    found = document.createElement("button");
    found.type = "button";
    found.id = id;
    found.textContent = words;
    return found;
  }

  window.CompassMotion = {
    register: function (controls) {
      if (state.registered) { note("register was called twice"); return; }
      ["play", "pause", "replay", "end"].forEach(function (name) {
        if (typeof controls[name] !== "function") note("control " + name + " is missing");
      });
      state.registered = true;
      state.registeredAt = performance.now();
      var bar = root.parentNode.querySelector(".motion-controls");
      if (!bar) {
        bar = document.createElement("div");
        bar.className = "motion-controls";
        root.parentNode.appendChild(bar);
      }
      [["motion-play", "Play", "play"], ["motion-pause", "Pause", "pause"], ["motion-replay", "Replay", "replay"]]
        .forEach(function (row) {
          var b = button(row[0], row[1]);
          b.addEventListener("click", function () {
            try { controls[row[2]](); } catch (e) { note(e); }
          });
          bar.appendChild(b);
        });
      var still = root.parentNode.querySelector("svg");
      if (still && still.parentNode === root.parentNode) still.style.display = "none";
      if (state.reduced) { try { controls.end(); } catch (e) { note(e); } }
      requestAnimationFrame(function () { state.firstFrameAt = performance.now(); });
    }
  };
})();
