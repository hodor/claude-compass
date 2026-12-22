// Glue of the scene engines (Motion Canvas, Revideo): `CompassMotion.scene(generator)` makes a
// project from the scene, loads it into the engine's player element through a module held in
// memory, and registers the player's controls.
(function () {
  "use strict";
  var MC = window.MC;
  var tag = MC.playerTag;
  CompassMotion.scene = function (generator) {
    var scene = MC.twod.makeScene2D(generator);
    var project = MC.core.makeProject({ scenes: [scene], name: "compass-card" });
    window.__compassProject = project;
    var url = URL.createObjectURL(new Blob(["export default window.__compassProject;"], { type: "text/javascript" }));
    var el = document.createElement(tag);
    el.setAttribute("width", "960");
    el.setAttribute("height", "540");
    el.style.cssText = "width:960px;height:540px;display:block;max-width:100%";
    COMPASS_MOUNT.appendChild(el);
    el.setAttribute("src", url);
    var tries = 0;
    (function waitReady() {
      if (el.state === "ready" && el.player) {
        var player = el.player;
        el.setPlaying(false);
        CompassMotion.register({
          play: function () { el.setPlaying(true); },
          pause: function () { el.setPlaying(false); },
          replay: function () { player.requestReset(); el.setPlaying(true); },
          end: function () { el.setPlaying(false); player.requestSeek(1e9); }
        });
      } else if (el.state === "error" || ++tries > 200) {
        window.__motion.errors.push("the " + tag + " player did not become ready (state " + el.state + ")");
      } else {
        setTimeout(waitReady, 50);
      }
    })();
  };
})();
