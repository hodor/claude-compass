// The Compass character of the review pages: a small pixel-art buddy wearing a compass that shows
// whether Compass is working, is done, or is waiting on the reader, and says short
// messages beside it.
//
// The figure is Pixel Buddy: a round blue buddy with its eyes and mouth on its head and a Map App
// disc on its belly, a white disc whose red and grey arrow is the needle. It is an inline SVG on a
// 32 by 32 grid of whole-cell rects with crisp edges, drawn at 64 by 64 pixels. Colours are the
// character's own and do not follow the page. Only CSS and SMIL move it, and the SVG is made of
// rects and groups alone, with SMIL animate elements inside them. The arrow keeps one group of
// pixels for each heading it shows, and an animate on opacity shows one group at a time, so every
// frame is a crisp pixel picture.
//
// Looks:
//   working  the arrow turns through a full circle in 24 steps of 15 degrees in 1.2 seconds,
//            the eyes narrow under slanted brows and the disc rim is white
//   done     the buddy hops two cells up over a shadow, both hands go up, the arrow points north,
//            the eyes close happily, the disc rim turns blue and a sparkle twinkles
//   waiting  one arm waves, the arrow wobbles 30 degrees either side of north, the brows lift,
//            the mouth opens, the disc rim turns amber and an exclamation mark blinks
//
// The pixels in ART come from bench/compass-character/draw.py, which draws Pixel Buddy;
// bench/compass-character/export_character.py writes them here and its test keeps the two equal.
//
// With the reader's reduced-motion setting on, the SMIL timeline of the figure is paused
// and the CSS animations are off, so the figure holds still on the first step of each look.
//
//   create({ doc, root, look, onChange }) -> { el, setLook(look), say(text), dismiss(), dispose() }
//     draws one element of class "cn-character" into `root`. It carries data-look and holds
//     the figure (class "cn-character-art", role "img", named by look) and the message
//     (class "cn-character-message", role "status", aria-live "polite"). The message is
//     hidden until say(text) or a look's line fills it, and a click, Enter, Space or Escape on it hides it
//     again; the figure stays. `onChange()` is called after the message shows or hides, since the
//     figure's box changes with it. setLook(look) to a look the figure does not have also says
//     that look's line: working "Working on your notes", done "Ready for you", waiting "Waiting
//     on you". create says the line of its first look. The needle is the element with data-part="needle"; its
//     data-heading is the arrow's heading in degrees clockwise from north when the animation
//     starts. It holds one group per heading shown, each with its own data-heading.
//   place({ view, size, avoid }) -> { x, y, w, h, overlap }
//     the spot of a box `size` inside `view` ({ x, y, w, h }, x and y 0 when absent) that
//     covers the least area of the rects in `avoid`. A spot that only touches a rect is free.
//     `overlap` is the area still shared with `avoid`, 0 when a free spot exists. Among
//     equal spots the one nearest the bottom right corner wins. An entry of `avoid` that is
//     not a rect is ignored.
//
// Loaded as a script, the module is the global CompassCharacter.

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CompassCharacter = api;
})(typeof self !== "undefined" ? self : this, function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const LOOKS = Object.freeze(["working", "done", "waiting"]);
  const NAMES = {
    working: "Compass character, working",
    done: "Compass character, done",
    waiting: "Compass character, waiting on you",
  };
  const LINES = {
    working: "Working on your notes",
    done: "Ready for you",
    waiting: "Waiting on you",
  };
  // ART begin
  const ART = {
    "grid": 32,
    "palette": {
      "B": "#4a86c4",
      "b": "#82c4ff",
      "d": "#252e3a",
      "n": "#ff5a52",
      "o": "#0b1118",
      "w": "#f1f4f8",
      "x": "#9aa5b4",
      "y": "#ffd166"
    },
    "arrow": {
      "0": [
        "................",
        "................",
        "................",
        ".......nn.......",
        ".......nn.......",
        "......nnnn......",
        "......nnnn......",
        ".....nnnnnn.....",
        ".....xxxxxx.....",
        "......xxxx......",
        "......xxxx......",
        ".......xx.......",
        ".......xx.......",
        "................",
        "................",
        "................"
      ],
      "15": [
        "................",
        "................",
        ".........n......",
        "........nn......",
        "........nn......",
        ".......nnn......",
        "......nnnn......",
        ".....xnnnnn.....",
        ".....xxxxxn.....",
        "......xxxx......",
        "......xxx.......",
        "......xx........",
        "......xx........",
        "......x.........",
        "................",
        "................"
      ],
      "30": [
        "................",
        "................",
        "................",
        "..........n.....",
        "........nnn.....",
        ".......nnnn.....",
        "......nnnnn.....",
        ".....xxnnnn.....",
        ".....xxxxnn.....",
        ".....xxxxx......",
        ".....xxxx.......",
        ".....xxx........",
        ".....x..........",
        "................",
        "................",
        "................"
      ],
      "45": [
        "................",
        "................",
        "................",
        "................",
        "..........nn....",
        ".......nnnnn....",
        "......nnnnn.....",
        ".....xxnnnn.....",
        ".....xxxnnn.....",
        ".....xxxxn......",
        "....xxxxx.......",
        "....xx..........",
        "................",
        "................",
        "................",
        "................"
      ],
      "60": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nnnnnn...",
        "......xnnnnn....",
        ".....xxxnnnn....",
        "....xxxxnnn.....",
        "....xxxxxn......",
        "...xxxxxx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "75": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nn.......",
        "......xxnnnnnn..",
        ".....xxxnnnnn...",
        "...xxxxxnnn.....",
        "..xxxxxxnn......",
        ".......xx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "90": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xn.......",
        ".....xxxnnn.....",
        "...xxxxxnnnnn...",
        "...xxxxxnnnnn...",
        ".....xxxnnn.....",
        ".......xn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "105": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xx.......",
        "..xxxxxxnn......",
        "...xxxxxnnn.....",
        ".....xxxnnnnn...",
        "......xxnnnnnn..",
        ".......nn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "120": [
        "................",
        "................",
        "................",
        "................",
        "................",
        "...xxxxxx.......",
        "....xxxxxn......",
        "....xxxxnnn.....",
        ".....xxxnnnn....",
        "......xnnnnn....",
        ".......nnnnnn...",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "135": [
        "................",
        "................",
        "................",
        "................",
        "....xx..........",
        "....xxxxx.......",
        ".....xxxxn......",
        ".....xxxnnn.....",
        ".....xxnnnn.....",
        "......nnnnn.....",
        ".......nnnnn....",
        "..........nn....",
        "................",
        "................",
        "................",
        "................"
      ],
      "150": [
        "................",
        "................",
        "................",
        ".....x..........",
        ".....xxx........",
        ".....xxxx.......",
        ".....xxxxx......",
        ".....xxxxnn.....",
        ".....xxnnnn.....",
        "......nnnnn.....",
        ".......nnnn.....",
        "........nnn.....",
        "..........n.....",
        "................",
        "................",
        "................"
      ],
      "165": [
        "................",
        "................",
        "......x.........",
        "......xx........",
        "......xx........",
        "......xxx.......",
        "......xxxx......",
        ".....xxxxxn.....",
        ".....xnnnnn.....",
        "......nnnn......",
        ".......nnn......",
        "........nn......",
        "........nn......",
        ".........n......",
        "................",
        "................"
      ],
      "180": [
        "................",
        "................",
        "................",
        ".......xx.......",
        ".......xx.......",
        "......xxxx......",
        "......xxxx......",
        ".....xxxxxx.....",
        ".....nnnnnn.....",
        "......nnnn......",
        "......nnnn......",
        ".......nn.......",
        ".......nn.......",
        "................",
        "................",
        "................"
      ],
      "195": [
        "................",
        "................",
        ".........x......",
        "........xx......",
        "........xx......",
        ".......xxx......",
        "......xxxx......",
        ".....nxxxxx.....",
        ".....nnnnnx.....",
        "......nnnn......",
        "......nnn.......",
        "......nn........",
        "......nn........",
        "......n.........",
        "................",
        "................"
      ],
      "210": [
        "................",
        "................",
        "................",
        "..........x.....",
        "........xxx.....",
        ".......xxxx.....",
        "......xxxxx.....",
        ".....nnxxxx.....",
        ".....nnnnxx.....",
        ".....nnnnn......",
        ".....nnnn.......",
        ".....nnn........",
        ".....n..........",
        "................",
        "................",
        "................"
      ],
      "225": [
        "................",
        "................",
        "................",
        "................",
        "..........xx....",
        ".......xxxxx....",
        "......xxxxx.....",
        ".....nnxxxx.....",
        ".....nnnxxx.....",
        ".....nnnnx......",
        "....nnnnn.......",
        "....nn..........",
        "................",
        "................",
        "................",
        "................"
      ],
      "240": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xxxxxx...",
        "......nxxxxx....",
        ".....nnnxxxx....",
        "....nnnnxxx.....",
        "....nnnnnx......",
        "...nnnnnn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "255": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xx.......",
        "......nnxxxxxx..",
        ".....nnnxxxxx...",
        "...nnnnnxxx.....",
        "..nnnnnnxx......",
        ".......nn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "270": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nx.......",
        ".....nnnxxx.....",
        "...nnnnnxxxxx...",
        "...nnnnnxxxxx...",
        ".....nnnxxx.....",
        ".......nx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "285": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nn.......",
        "..nnnnnnxx......",
        "...nnnnnxxx.....",
        ".....nnnxxxxx...",
        "......nnxxxxxx..",
        ".......xx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "300": [
        "................",
        "................",
        "................",
        "................",
        "................",
        "...nnnnnn.......",
        "....nnnnnx......",
        "....nnnnxxx.....",
        ".....nnnxxxx....",
        "......nxxxxx....",
        ".......xxxxxx...",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "315": [
        "................",
        "................",
        "................",
        "................",
        "....nn..........",
        "....nnnnn.......",
        ".....nnnnx......",
        ".....nnnxxx.....",
        ".....nnxxxx.....",
        "......xxxxx.....",
        ".......xxxxx....",
        "..........xx....",
        "................",
        "................",
        "................",
        "................"
      ],
      "330": [
        "................",
        "................",
        "................",
        ".....n..........",
        ".....nnn........",
        ".....nnnn.......",
        ".....nnnnn......",
        ".....nnnnxx.....",
        ".....nnxxxx.....",
        "......xxxxx.....",
        ".......xxxx.....",
        "........xxx.....",
        "..........x.....",
        "................",
        "................",
        "................"
      ],
      "345": [
        "................",
        "................",
        "......n.........",
        "......nn........",
        "......nn........",
        "......nnn.......",
        "......nnnn......",
        ".....nnnnnx.....",
        ".....nxxxxx.....",
        "......xxxx......",
        ".......xxx......",
        "........xx......",
        "........xx......",
        ".........x......",
        "................",
        "................"
      ]
    },
    "looks": {
      "working": {
        "under": [
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "..........bbbbbbbbbbbb..........",
          "........bbbbbbbbbbbbbbbb........",
          ".......bbbbbbbbbbbbbbbbbb.......",
          ".....bbbbbbbbbbbbbbbbbbbbbb.....",
          "....bbbbbbbbbbbbbbbbbbbbbbbb....",
          "....bbbbbbbbbbbbbbbbbbbbbbbb.B..",
          "...bbbbbbbbbbbbbbbbbbbbbbbbbBB..",
          "..bbbbbbbbbbbwwwwwwbbbbbbbbBBB..",
          "..bbbbbbbbbwwwwwwwwwwbbbbbBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
          "..bbbbbbbwwwwwwwwwwwwwwbbBBBBBB.",
          "..bbbbbbbwwwwwwwwwwwwwwbbBBBBBB.",
          "..bbbbbbbwwwwwwwwwwwwwwbbBBBBBB.",
          "..bbbbbbbwwwwwwwwwwwwwwbbBBBBBB.",
          "..bbbbbbbwwwwwwwwwwwwwwbbBBBBBB.",
          "..bbbbbbbwwwwwwwwwwwwwwbBBBBBB..",
          "...bbbbbbbwwwwwwwwwwwwbbBBBBBB..",
          "....bbbbbbwwwwwwwwwwwwbBBBBBBB..",
          "....bbbbbbbwwwwwwwwwwbBBBBBBB...",
          ".....bbbbbbbbwwwwwwbBBBBBBBB....",
          ".......bbbbbbBBBBBBBBBBBBBBB....",
          "........bbbbBBBBBBBBBBBBBBB.....",
          "..........bBBBBBBBBBBBBBBB......",
          "..........BBBBBBBBBBBBBB........"
        ],
        "face": [
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "..........o..........o..........",
          "...........o........o...........",
          "..........ooo......ooo..........",
          "..............o.................",
          "...............ooo..............",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................"
        ],
        "disc": [8, 13],
        "headings": [0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150, 165, 180, 195, 210, 225, 240, 255, 270, 285, 300, 315, 330, 345],
        "seconds": 1.2,
        "mark": null,
        "blink": null
      },
      "done": {
        "under": [
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "..........bbbbbbbbbbbb..........",
          "........bbbbbbbbbbbbbbbb........",
          ".......bbbbbbbbbbbbbbbbbb.......",
          ".....bbbbbbbbbbbbbbbbbbbbbb.....",
          "....bbbbbbbbbbbbbbbbbbbbbbbb....",
          "....bbbbbbbbbbbbbbbbbbbbbbbb.B..",
          "...bbbbbbbbbbbbbbbbbbbbbbbbbBB..",
          "bbbbbbbbbbbbbbbbbbbbbbbbbbbBBBbb",
          "b.bbbbbbbbbbbwwwwwwbbbbbbbBBBBBb",
          "..bbbbbbbbbbwwwwwwwwbbbbbBBBBBB.",
          "..bbbbbbbbbwwwwwwwwwwbbbbBBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
          "..bbbbbbbbwwwwwwwwwwwwbbBBBBBB..",
          "...bbbbbbbbwwwwwwwwwwbbbBBBBBB..",
          "....bbbbbbbbwwwwwwwwbbbBBBBBBB..",
          "....bbbbbbbbbwwwwwwbbbBBBBBBB...",
          ".....bbbbbbbbbbbbbbbBBBBBBBB....",
          ".......bbbbbbBBBBBBBBBBBBBBB....",
          "........bbbbBBBBBBBBBBBBBBB.....",
          "..........bBBBBBBBBBBBBBBB......",
          "..........BBBBBBBBBBBBBB........",
          ".........BBBBBBBBBBBBBB.........",
          "..........dddddddddddd.........."
        ],
        "face": [
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "...........o........o...........",
          "..........o.o......o.o..........",
          "..............oooo..............",
          "...............nn...............",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................"
        ],
        "disc": [8, 11],
        "headings": [0],
        "seconds": null,
        "mark": [
          "................................",
          "................................",
          "..yy............................",
          "..yy............................",
          "yyyyyy..........................",
          "yyyyyy..........................",
          "..yy............................",
          "..yy............................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................"
        ],
        "blink": {
          "values": "1;1;1;0",
          "seconds": 1.6
        }
      },
      "waiting": {
        "under": [
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          ".bb.......bbbbbbbbbbbb..........",
          ".bb.....bbbbbbbbbbbbbbbb........",
          ".b.....bbbbbbbbbbbbbbbbbb.......",
          "..b..bbbbbbbbbbbbbbbbbbbbbb.....",
          "...bbbbbbbbbbbbbbbbbbbbbbbbb....",
          "...bbbbbbbbbbbbbbbbbbbbbbbbb.B..",
          "...bbbbbbbbbbbbbbbbbbbbbbbbbBB..",
          "..bbbbbbbbbbbyyyyyybbbbbbbbBBB..",
          "..bbbbbbbbbyywwwwwwyybbbbbBBBBB.",
          "..bbbbbbbbyywwwwwwwwyybbbBBBBBB.",
          "..bbbbbbbbywwwwwwwwwwybbbBBBBBB.",
          "..bbbbbbbywwwwwwwwwwwwybbBBBBBB.",
          "..bbbbbbbywwwwwwwwwwwwybbBBBBBB.",
          "..bbbbbbbywwwwwwwwwwwwybbBBBBBB.",
          "..bbbbbbbywwwwwwwwwwwwybbBBBBBB.",
          "..bbbbbbbywwwwwwwwwwwwybbBBBBBB.",
          "..bbbbbbbywwwwwwwwwwwwybBBBBBB..",
          "...bbbbbbbywwwwwwwwwwybbBBBBBB..",
          "....bbbbbbyywwwwwwwwyybBBBBBBB..",
          "....bbbbbbbyywwwwwwyybBBBBBBB...",
          ".....bbbbbbbbyyyyyybBBBBBBBB....",
          ".......bbbbbbBBBBBBBBBBBBBBB....",
          "........bbbbBBBBBBBBBBBBBBB.....",
          "..........bBBBBBBBBBBBBBBB......",
          "..........BBBBBBBBBBBBBB........"
        ],
        "face": [
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "...........BB......BB...........",
          "..........B..........B..........",
          "................................",
          "...........wo.......wo..........",
          "...........oo.......oo..........",
          "...........oo.......oo..........",
          "................................",
          "..............oooo..............",
          "...............oo...............",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................"
        ],
        "disc": [8, 13],
        "headings": [0, 30, 330, 15, 345, 0, 0, 0],
        "seconds": 1.6,
        "mark": [
          "............................yyyy",
          "............................yyyy",
          "............................yyyy",
          "............................yyyy",
          "............................yyyy",
          "............................yyyy",
          "................................",
          "................................",
          "............................yyyy",
          "............................yyyy",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................",
          "................................"
        ],
        "blink": {
          "values": "1;0",
          "seconds": 0.8
        }
      }
    }
  };
  // ART end

  const CSS = [
    ".cn-character{position:fixed;right:12px;bottom:12px;width:max-content;max-width:calc(100vw - 24px);display:flex;flex-direction:column;align-items:flex-end;gap:6px;pointer-events:none;font:13px/1.4 var(--font-interface,system-ui,sans-serif)}",
    ".cn-character[data-side=left]{align-items:flex-start}",
    ".cn-character [hidden]{display:none !important}",
    ".cn-character-art{display:block;flex:none;width:64px;height:64px}",
    ".cn-character-message{box-sizing:border-box;max-width:15rem;padding:6px 10px;color:var(--cn-fg,#f1f4f8);background:var(--cn-bg2,#1b212a);border:1px solid var(--cn-line,#46546a);border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.35);cursor:pointer;pointer-events:auto;animation:cn-character-pop .25s ease-out}",
    ".cn-character-message:focus-visible{outline:2px solid var(--cn-accent,#82c4ff);outline-offset:2px}",
    "@keyframes cn-character-pop{from{transform:translateY(4px);opacity:0}to{transform:none;opacity:1}}",
    "@media (prefers-reduced-motion:reduce){.cn-character-message{animation:none}}",
  ].join("\n");

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function isFiniteNumber(value) {
    return typeof value === "number" && Number.isFinite(value);
  }

  function isRect(value) {
    return isObject(value) && [value.x, value.y, value.w, value.h].every(isFiniteNumber) && value.w > 0 && value.h > 0;
  }

  function shared(a, b) {
    const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > 0 && h > 0 ? w * h : 0;
  }

  function place(spec) {
    const given = isObject(spec) ? spec : {};
    const size = isObject(given.size) ? given.size : {};
    const w = isFiniteNumber(size.w) && size.w > 0 ? size.w : 0;
    const h = isFiniteNumber(size.h) && size.h > 0 ? size.h : 0;
    const view = isObject(given.view) ? given.view : {};
    const vx = isFiniteNumber(view.x) ? view.x : 0;
    const vy = isFiniteNumber(view.y) ? view.y : 0;
    const vw = isFiniteNumber(view.w) && view.w > 0 ? view.w : w;
    const vh = isFiniteNumber(view.h) && view.h > 0 ? view.h : h;
    const avoid = (Array.isArray(given.avoid) ? given.avoid : []).filter(isRect);
    const lastX = Math.max(vx, vx + vw - w);
    const lastY = Math.max(vy, vy + vh - h);

    const along = (first, last, edges) => {
      const found = new Set([first, last]);
      for (const edge of edges) if (edge >= first && edge <= last) found.add(edge);
      return Array.from(found);
    };
    const xs = along(vx, lastX, avoid.flatMap((r) => [r.x + r.w, r.x - w]));
    const ys = along(vy, lastY, avoid.flatMap((r) => [r.y + r.h, r.y - h]));

    let best = null;
    for (const x of xs) {
      for (const y of ys) {
        const box = { x, y, w, h };
        const overlap = avoid.reduce((sum, r) => sum + shared(box, r), 0);
        const far = (lastX - x) * (lastX - x) + (lastY - y) * (lastY - y);
        if (!best || overlap < best.overlap || (overlap === best.overlap && far < best.far)) best = { x, y, overlap, far };
      }
    }
    return { x: best.x, y: best.y, w, h, overlap: best.overlap };
  }

  const GRID = ART.grid;
  const PALETTE = ART.palette;

  function runsOf(rows) {
    const found = [];
    rows.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const letter = row[x];
        if (letter === ".") {
          x += 1;
          continue;
        }
        let end = x;
        while (end + 1 < row.length && row[end + 1] === letter) end += 1;
        found.push({ letter, x, y, length: end - x + 1 });
        x = end + 1;
      }
    });
    return found;
  }

  function create(options) {
    if (!options || !options.doc || !options.root) throw new Error("create needs a doc and a root element");
    const doc = options.doc;
    const win = doc.defaultView || null;
    const el = doc.createElement("div");
    el.className = "cn-character";
    const style = doc.createElement("style");
    style.hidden = true;
    style.textContent = CSS;
    const message = doc.createElement("div");
    message.className = "cn-character-message";
    message.setAttribute("role", "status");
    message.setAttribute("aria-live", "polite");
    message.setAttribute("tabindex", "0");
    message.setAttribute("title", "Click to close");
    message.hidden = true;
    let art = null;
    let look = null;
    let reduced = null;
    let onReducedChange = null;

    function svg(tag, attributes) {
      const node = doc.createElementNS(SVG_NS, tag);
      for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, String(value));
      return node;
    }

    function pixels(parent, rows, at) {
      const [ox, oy] = at || [0, 0];
      const byLetter = new Map();
      for (const run of runsOf(rows)) {
        if (!byLetter.has(run.letter)) byLetter.set(run.letter, svg("g", { fill: PALETTE[run.letter] }));
        byLetter.get(run.letter).appendChild(svg("rect", { x: ox + run.x, y: oy + run.y, width: run.length, height: 1 }));
      }
      for (const group of byLetter.values()) parent.appendChild(group);
    }

    function blinking(values, seconds) {
      return svg("animate", {
        attributeName: "opacity",
        calcMode: "discrete",
        values,
        dur: `${seconds}s`,
        repeatCount: "indefinite",
      });
    }

    function needleOf(name) {
      const art = ART.looks[name];
      const sequence = art.headings;
      const needle = svg("g", { "data-part": "needle", "data-heading": sequence[0] });
      for (const heading of new Set(sequence)) {
        const frame = svg("g", { "data-heading": heading });
        pixels(frame, ART.arrow[heading], art.disc);
        if (art.seconds !== null) {
          const values = sequence.map((h) => (h === heading ? 1 : 0));
          frame.setAttribute("opacity", String(values[0]));
          frame.appendChild(blinking(values.join(";"), art.seconds));
        }
        needle.appendChild(frame);
      }
      return needle;
    }

    function markOf(name) {
      const art = ART.looks[name];
      if (!art.mark) return null;
      const mark = svg("g", { "data-part": "mark" });
      pixels(mark, art.mark);
      mark.appendChild(blinking(art.blink.values, art.blink.seconds));
      return mark;
    }

    function figure(name) {
      const picture = svg("svg", {
        class: "cn-character-art",
        viewBox: `0 0 ${GRID} ${GRID}`,
        "shape-rendering": "crispEdges",
        role: "img",
        "aria-label": NAMES[name],
        focusable: "false",
      });
      const body = svg("g", { stroke: "none" });
      pixels(body, ART.looks[name].under);
      body.appendChild(needleOf(name));
      pixels(body, ART.looks[name].face);
      const mark = markOf(name);
      if (mark) body.appendChild(mark);
      picture.appendChild(body);
      return picture;
    }

    function holdStill() {
      if (!art || typeof art.pauseAnimations !== "function") return;
      if (reduced && reduced.matches) art.pauseAnimations();
      else if (typeof art.unpauseAnimations === "function") art.unpauseAnimations();
    }

    function setLook(next) {
      if (!LOOKS.includes(next) || next === look) return;
      draw(next);
      say(LINES[next]);
    }

    function draw(next) {
      const previous = art;
      look = next;
      art = figure(next);
      el.setAttribute("data-look", next);
      if (previous) {
        el.insertBefore(art, previous);
        el.removeChild(previous);
      } else {
        el.appendChild(art);
      }
      holdStill();
    }

    function changed() {
      if (typeof options.onChange === "function") options.onChange();
    }

    function dismiss() {
      if (message.hidden) return;
      message.hidden = true;
      changed();
    }

    function say(text) {
      message.textContent = String(text);
      message.hidden = false;
      changed();
    }

    message.addEventListener("click", dismiss);
    message.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " " || event.key === "Escape") {
        if (typeof event.preventDefault === "function") event.preventDefault();
        dismiss();
      }
    });

    el.appendChild(style);
    el.appendChild(message);
    draw(LOOKS.includes(options.look) ? options.look : "waiting");
    options.root.appendChild(el);
    say(LINES[look]);
    if (win && typeof win.matchMedia === "function") {
      reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
      onReducedChange = () => holdStill();
      if (typeof reduced.addEventListener === "function") reduced.addEventListener("change", onReducedChange);
      holdStill();
    }

    function dispose() {
      if (reduced && onReducedChange && typeof reduced.removeEventListener === "function") reduced.removeEventListener("change", onReducedChange);
      el.remove();
    }

    return { el, setLook, say, dismiss, dispose };
  }

  return { create, place, LOOKS };
});
