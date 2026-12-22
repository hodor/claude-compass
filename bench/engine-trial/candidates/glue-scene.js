// Glue of the scene engines (Motion Canvas, Revideo): `CompassMotion.scene(generator)` makes a
// project from the scene, loads it into the engine's player element through a module held in
// memory, and registers controls that drive the engine's own player. The player rewinds to the
// first frame when a scene finishes and draws its own play overlay; the glue keeps the last
// step on screen and sets `auto` so the overlay stays hidden.
(function () {
  "use strict";
  var MC = window.MC;
  var tag = MC.playerTag;
  CompassMotion.scene = function (generator) {
    var core = MC.core;
    var scene;
    if (core.bootstrap) {
      scene = MC.twod.makeScene2D(generator);
      scene.name = "compass-card";
    } else {
      scene = MC.twod.makeScene2D("compass-card", generator);
    }
    var project;
    if (core.bootstrap) {
      project = core.bootstrap("compass-card", { core: "", two: "", ui: null, player: null, renderer: null },
        [], core.makeProject({ scenes: [scene] }), new core.MetaFile("project", false), new core.MetaFile("settings", false));
      project.meta.shared.size.set(new core.Vector2(960, 540));
    } else {
      project = core.makeProject({ name: "compass-card", scenes: [scene], settings: { shared: { size: { x: 960, y: 540 } } } });
    }
    window.__compassProject = project;
    var url = URL.createObjectURL(new Blob(["export default window.__compassProject;"], { type: "text/javascript" }));
    var el = document.createElement(tag);
    el.style.cssText = "width:960px;height:540px;display:block;max-width:100%";
    el.setAttribute("auto", "true");
    COMPASS_MOUNT.appendChild(el);
    el.setAttribute("src", url);
    var tries = 0;
    (function waitReady() {
      if (el.state === "ready" && el.player) {
        var player = el.player;
        var atEnd = false;
        player.toggleLoop(false);
        player.togglePlayback(false);
        player.requestReset();
        player.onFrameChanged.subscribe(function (frame) {
          var last = player.playback.duration;
          if (last > 0 && frame >= last - 1 && !atEnd) {
            atEnd = true;
            player.togglePlayback(false);
            player.requestSeek(last);
          }
        });
        CompassMotion.register({
          play: function () { if (atEnd) { atEnd = false; player.requestReset(); } player.togglePlayback(true); },
          pause: function () { player.togglePlayback(false); },
          replay: function () { atEnd = false; player.requestReset(); player.togglePlayback(true); },
          end: function () { atEnd = true; player.togglePlayback(false); player.requestSeek(player.playback.duration); }
        });
      } else if (el.state === "error" || ++tries > 200) {
        window.__motion.errors.push("the " + tag + " player did not become ready (state " + el.state + ")");
      } else {
        setTimeout(waitReady, 50);
      }
    })();
  };
})();
