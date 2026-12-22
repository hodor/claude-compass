// The Compass character of the review pages, drawn for every state and event of the review state
// list (plugin/obsidian/compass-review/machine.js). The figure is Pixel Buddy: a round blue buddy
// with its eyes and mouth on its head and a Map App disc on its belly whose arrow turns.
//
// This file is written by bench/compass-character/export_character.py: the code around the ART
// statement is bench/compass-character/preview_character.js and the pixels in ART come from the
// looks of bench/compass-character/draw.py (`STATE_LOOKS`). The words of each look are held by
// plugin/obsidian/compass-review/machine.js; the page hands them over through `words`.
//
// A look is a list of steps, each a pose, a heading of the arrow in degrees and a time in
// milliseconds. A state's look plays for a few seconds and rests on its first step. An event's look plays once, holds its last step and then
// gives way to the look of the state it leads to (its `settle`). The figure is an inline SVG on a
// 32 by 32 grid of whole-cell rects with crisp edges, drawn at 64 by 64 pixels. A pose is two
// layers, `under` (body, disc and shadow) and `over` (arms, face and mark), with the arrow between
// them. Each layer keeps one group of pixels for each pose it shows, and an animate on opacity
// shows one group at a time, so every frame is a crisp pixel picture. Only CSS and SMIL move it.
//
// With the reader's reduced-motion setting on, a state holds still on its first step and an event
// shows its held reaction.
//
//   create({ doc, root, look, onChange, words, timer }) -> { el, setState(id), playEvent(id, settle),
//                                                          say(text), dismiss(), dispose() }
//     draws one element of class "cn-character" into `root`. It carries data-look, the id of the
//     look shown, and holds the figure (class "cn-character-art", role "img", named by the look)
//     and the message (class "cn-character-message", role "status", aria-live "polite"). The
//     figure carries a title attribute (and an svg title element) holding the id of the look
//     shown, so hovering it names the state or event. `look` is a state id; any other value
//     starts in the rest state. setState(id) shows a state's look and ignores an id that is not
//     a state. playEvent(id, settle) plays an event's look once and returns true, then settles
//     into the state it leads to, or into the state look `settle` names when it is given; a
//     second event cancels the first settle; an id that is not an event returns false and
//     changes nothing. `words(id)` gives the line to say for a look, or nothing. `timer` is
//     { set(fn, ms), clear(id) }; it defaults to the window's timers. A click, Enter, Space or
//     Escape on the message hides it.
//   place({ view, size, avoid }) -> { x, y, w, h, overlap }
//     the spot of a box `size` inside `view` ({ x, y, w, h }, x and y 0 when absent) that
//     covers the least area of the rects in `avoid`. A spot that only touches a rect is free.
//     `overlap` is the area still shared with `avoid`, 0 when a free spot exists. Among
//     equal spots the one nearest the bottom right corner wins. An entry of `avoid` that is
//     not a rect is ignored.
//   STATES, EVENTS, LOOKS  the ids of the state looks, the event looks and all looks.
//
// Loaded as a script, the module is the global CompassCharacter.

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CompassCharacter = api;
})(typeof self !== "undefined" ? self : this, function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  // ART begin
  const ART = {
    "grid": 32,
    "palette": {"B": "#4a86c4", "b": "#82c4ff", "d": "#252e3a", "g": "#62d68f", "n": "#ff5a52", "o": "#0b1118", "p": "#ff9eb5", "v": "#c4a5ff", "w": "#f1f4f8", "x": "#9aa5b4", "y": "#ffd166", "z": "#5d6b80"},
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
    "rows": [
      "................................",
      "..........bbbbbbbbbbbb..........",
      "........bbbbbbbbbbbbbbbb........",
      ".......bbbbbbbbbbbbbbbbbb.......",
      ".....bbbbbbbbbbbbbbbbbbbbbb.....",
      "....bbbbbbbbbbbbbbbbbbbbbbbb....",
      "....bbbbbbbbbbbbbbbbbbbbbbbb.B..",
      "...bbbbbbbbbbbbbbbbbbbbbbbbbBB..",
      "..bbbbbbbbbbbyyyyyybbbbbbbbBBB..",
      "..bbbbbbbbbyywwwwwwyybbbbbBBBBB.",
      "..bbbbbbbbyywwwwwwwwyybbbBBBBBB.",
      "..bbbbbbbbywwwwwwwwwwybbbBBBBBB.",
      "..bbbbbbbywwwwwwwwwwwwybbBBBBBB.",
      "..bbbbbbbywwwwwwwwwwwwybBBBBBB..",
      "...bbbbbbbywwwwwwwwwwybbBBBBBB..",
      "....bbbbbbyywwwwwwwwyybBBBBBBB..",
      "....bbbbbbbyywwwwwwyybBBBBBBB...",
      ".....bbbbbbbbyyyyyybBBBBBBBB....",
      ".......bbbbbbBBBBBBBBBBBBBBB....",
      "........bbbbBBBBBBBBBBBBBBB.....",
      "..........bBBBBBBBBBBBBBBB......",
      "..........BBBBBBBBBBBBBB........",
      ".............................y..",
      "............................yyy.",
      "...........................yyyyy",
      "..ww......ooo......ooo..........",
      "..ww.....owwwo....owwwo.........",
      "..BB.....owowo....owowo.........",
      "..BBB....owowo....owowo.........",
      "...BB.....oooo....oooo..........",
      "...BB.........oooo..............",
      "...BB...........................",
      "...BBB..........................",
      "....BB..........................",
      "....BB.....................BB...",
      "...........................BBB..",
      "............................BBB.",
      ".............................BB.",
      ".............................BBB",
      "..............................ww",
      "..bbbbbbbbbbbwwwwwwbbbbbbbbBBB..",
      "..bbbbbbbbbwwwwwwwwwwbbbbbBBBBB.",
      "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
      "..bbbbbbbwwwwwwwwwwwwwwbbBBBBBB.",
      "..bbbbbbbwwwwwwwwwwwwwwbBBBBBB..",
      "...bbbbbbbwwwwwwwwwwwwbbBBBBBB..",
      "....bbbbbbwwwwwwwwwwwwbBBBBBBB..",
      "....bbbbbbbwwwwwwwwwwbBBBBBBB...",
      ".....bbbbbbbbwwwwwwbBBBBBBBB....",
      "...........wo......ow...........",
      "...........oo......oo...........",
      ".............o....o.............",
      "..............oooo..............",
      "...BBB.....................BBB..",
      "..BBB.......................BBB.",
      "..BB.........................BB.",
      ".BBB.........................BBB",
      ".ww...........................ww",
      "..........ooo......ooo..........",
      "..bbbbbbbbbbbbbbbbbbbbbbbbbBBB..",
      "..bbbbbbbbbbbwwwwwwbbbbbbbBBBBB.",
      "..bbbbbbbbbbwwwwwwwwbbbbbBBBBBB.",
      "..bbbbbbbbbwwwwwwwwwwbbbbBBBBBB.",
      "..bbbbbbbbwwwwwwwwwwwwbbBBBBBB..",
      "...bbbbbbbbwwwwwwwwwwbbbBBBBBB..",
      "....bbbbbbbbwwwwwwwwbbbBBBBBBB..",
      "....bbbbbbbbbwwwwwwbbbBBBBBBB...",
      ".....bbbbbbbbbbbbbbbBBBBBBBB....",
      "....gg..........................",
      "...gg...........................",
      "g.gg............................",
      ".gg.............................",
      "..g.............................",
      ".............................ww.",
      "...........wo......ow........ww.",
      "...........oo......oo........BB.",
      "...........oo......oo.......BBB.",
      ".............o....o.........BB..",
      "..............oooo..........BB..",
      "............................BB..",
      "...........................BB...",
      "..BBB...........................",
      "..BB............................",
      ".BBB............................",
      ".ww.............................",
      ".................gg.............",
      "................gg..............",
      ".............g.gg...............",
      "..............gg................",
      "...............g................",
      "...........o........o...........",
      "..........o.o......o.o..........",
      ".........BddddddddddddB.........",
      "...BB.......................BB..",
      ".www............................",
      "w...w...........................",
      "wwwww...........................",
      "wwowx...........................",
      "..........owoo....oowo..........",
      "....BBB...................BBB...",
      ".....BB...................BB....",
      ".....BBB.................BBB....",
      "......ww.................ww.....",
      "..........xxxxxxxxxxxx..........",
      "........xxxxxxxxxxxxxxxx........",
      ".......xxxxxxxxxxxxxxxxxx.......",
      ".....xxxxxxxxxxxxxxxxxxxxxx.....",
      "....xxxxxxxxxxxxxxxxxxxxxxxx....",
      "....xxxxxxxxxxxxxxxxxxxxxxxx.z..",
      "...xxxxxxxxxxxxxxxxxxxxxxxxxzz..",
      "..xxxxxxxxxxxxxxxxxxxxxxxxxzzz..",
      "..xxxxxxxxxxxwwwwwwxxxxxxxzzzzz.",
      "..xxxxxxxxxxwwwwwwwwxxxxxzzzzzz.",
      "..xxxxxxxxxwwwwwwwwwwxxxxzzzzzz.",
      "..xxxxxxxxwwwwwwwwwwwwxxxzzzzzz.",
      "..xxxxxxxxwwwwwwwwwwwwxxzzzzzz..",
      "...xxxxxxxxwwwwwwwwwwxxxzzzzzz..",
      "....xxxxxxxxwwwwwwwwxxxzzzzzzz..",
      "....xxxxxxxxxwwwwwwxxxzzzzzzz...",
      ".....xxxxxxxxxxxxxxxzzzzzzzz....",
      ".......xxxxxxzzzzzzzzzzzzzzz....",
      "........xxxxzzzzzzzzzzzzzzz.....",
      "..........xzzzzzzzzzzzzzzz......",
      "..........zzzzzzzzzzzzzz........",
      "n...n...........................",
      ".n.n............................",
      "..n.............................",
      ".........owwwo....owwwo.........",
      ".........owowo....owowo.........",
      "..........ooo..oo..ooo..........",
      "..............o..o..............",
      "ww.............................w",
      "wwB...........................Bw",
      "..bbbbbbbbbbbvvvvvvbbbbbbbbBBB..",
      "..bbbbbbbbbvvwwwwwwvvbbbbbBBBBB.",
      "..bbbbbbbbvvwwwwwwwwvvbbbBBBBBB.",
      "..bbbbbbbbvwwwwwwwwwwvbbbBBBBBB.",
      "..bbbbbbbvwwwwwwwwwwwwvbbBBBBBB.",
      "..bbbbbbbvwwwwwwwwwwwwvbBBBBBB..",
      "...bbbbbbbvwwwwwwwwwwvbbBBBBBB..",
      "....bbbbbbvvwwwwwwwwvvbBBBBBBB..",
      "....bbbbbbbvvwwwwwwvvbBBBBBBB...",
      ".....bbbbbbbbvvvvvvbBBBBBBBB....",
      "..........................w.....",
      ".........................wwwwwww",
      "..........................w....w",
      ".........................w....w.",
      "..............................w.",
      ".........owwoo....oowwo.........",
      "..........ooo....o.ooo..........",
      "..............ooo...............",
      ".........................wxwwwxw",
      ".........................wwxwxww",
      ".........................wwwxwww",
      "..........o..........o.......ww.",
      "...........o........o........BB.",
      "..........ooo......ooo......BBB.",
      "..............o.............BB..",
      "...............ooo..........BB..",
      "..bbbbbbbbbbbnnnnnnbbbbbbbbBBB..",
      "..bbbbbbbbbnnwwwwwwnnbbbbbBBBBB.",
      "..bbbbbbbbnnwwwwwwwwnnbbbBBBBBB.",
      "..bbbbbbbbnwwwwwwwwwwnbbbBBBBBB.",
      "..bbbbbbbnwwwwwwwwwwwwnbbBBBBBB.",
      "..bbbbbbbnwwwwwwwwwwwwnbBBBBBB..",
      "...bbbbbbbnwwwwwwwwwwnbbBBBBBB..",
      "....bbbbbbnnwwwwwwwwnnbBBBBBBB..",
      "....bbbbbbbnnwwwwwwnnbBBBBBBB...",
      ".....bbbbbbbbnnnnnnbBBBBBBBB....",
      "...........................n...n",
      "............................n.n.",
      ".............................n..",
      ".........o............o.........",
      "..........oo........oo..........",
      ".........o.....oo.....o.........",
      "..bbbbbbbbbbbggggggbbbbbbbbBBB..",
      "..bbbbbbbbbggwwwwwwggbbbbbBBBBB.",
      "..bbbbbbbbggwwwwwwwwggbbbBBBBBB.",
      "..bbbbbbbbgwwwwwwwwwwgbbbBBBBBB.",
      "..bbbbbbbgwwwwwwwwwwwwgbbBBBBBB.",
      "..bbbbbbbgwwwwwwwwwwwwgbBBBBBB..",
      "...bbbbbbbgwwwwwwwwwwgbbBBBBBB..",
      "....bbbbbbggwwwwwwwwggbBBBBBBB..",
      "....bbbbbbbggwwwwwwggbBBBBBBB...",
      ".....bbbbbbbbggggggbBBBBBBBB....",
      "wwwwww..........................",
      "wxxxxw..........................",
      "w.oo.w..........................",
      "..ww............................",
      "..BB.......o........o...........",
      "..BBB.....o.o......o.o..........",
      "...BB........o....o.............",
      ".........bbbbbbbbbbbb...........",
      ".......bbbbbbbbbbbbbbbb.........",
      ".............................www",
      "............................w.w.",
      ".............................w..",
      "..........................www...",
      "...........................w....",
      "..........wo......ow............",
      "...............oo...............",
      "...........bbbbbbbbbbbb.........",
      ".........bbbbbbbbbbbbbbbb.......",
      "............wo......ow..........",
      "..............................gg",
      ".............................gg.",
      "..........................g.gg..",
      "...........................gg...",
      "............................g...",
      ".............oooooo.............",
      ".............owwwwo.............",
      "...........................w.w.w",
      "............................www.",
      "...........................ww.ww",
      "..........o..........o..........",
      "..bbbbbbbbbbbxxxxxxbbbbbbbbBBB..",
      "..bbbbbbbbbxxwwwwwwxxbbbbbBBBBB.",
      "..bbbbbbbbxxwwwwwwwwxxbbbBBBBBB.",
      "..bbbbbbbbxwwwwwwwwwwxbbbBBBBBB.",
      "..bbbbbbbxwwwwwwwwwwwwxbbBBBBBB.",
      "..bbbbbbbxwwwwwwwwwwwwxbBBBBBB..",
      "...bbbbbbbxwwwwwwwwwwxbbBBBBBB..",
      "....bbbbbbxxwwwwwwwwxxbBBBBBBB..",
      "....bbbbbbbxxwwwwwwxxbBBBBBBB...",
      ".....bbbbbbbbxxxxxxbBBBBBBBB....",
      ".........o...o....o...o.........",
      ".........o...oooooo...o.........",
      ".........................www.www",
      ".........................w.w.w.w",
      ".........ooo......ooo...........",
      "........owwoo....oowwo..........",
      "..........oooo....oooo..........",
      "...............................w",
      "..............................Bw",
      "...........ooo......ooo.........",
      "..........owwoo....oowwo........",
      "...............nn...............",
      "wwBBB.......................BBBw",
      "..www...........................",
      ".w...w..........................",
      "w..x..w.........................",
      "..........ooo......ooo.......ww.",
      ".........owwoo....oowwo......ww.",
      ".........owwoo....oowwo......BB.",
      ".........owwwo....owwwo.....BBB.",
      "..........oooo....oooo......BB..",
      "...........................y...y",
      "...............................y",
      ".............................yy.",
      ".........oowwo....owwoo.........",
      "........owwwo....owwwo..........",
      "......ww......oooo.......ww.....",
      "..........owwwo....owwwo........",
      "ww.ww.ww........................",
      "ww..............................",
      "wwB.............................",
      "............................gggg",
      "...........................g....",
      "..........................g..gg.",
      "............................g..g",
      "..ww.......wo......ow...........",
      "..BB.......oo......oo...........",
      "..BBB......oo......oo...........",
      "..........owo.oooo.owo..........",
      "........................ww.ww.ww",
      "..............o.................",
      "...............ooo..............",
      "..........b.b.b.b.b.b...........",
      ".........b.b.b.b.b.b.b.b........",
      "........b.b.b.b.b.b.b.b.b.......",
      ".....b.b.b.b.b.b.b.b.b.b.b......",
      "....b.b.b.b.b.b.b.b.b.b.b.b.....",
      ".....b.b.b.b.b.b.b.b.b.b.b.b.B..",
      "....b.b.b.b.b.b.b.b.b.b.b.b.B...",
      "...b.b.b.b.b.xxxxxxb.b.b.b.B.B..",
      "..b.b.b.b.bxxwwwwwwxx.b.b.B.B.B.",
      "...b.b.b.bxxwwwwwwwwxx.b.B.B.B..",
      "..b.b.b.b.xwwwwwwwwwwxb.b.B.B.B.",
      "...b.b.b.xwwwwwwwwwwwwxb.B.B.B..",
      "..b.b.b.bxwwwwwwwwwwwwx.b.B.B.B.",
      "..b.b.b.bxwwwwwwwwwwwwx.B.B.B...",
      "...b.b.b.bxwwwwwwwwwwx.b.B.B.B..",
      "....b.b.b.xxwwwwwwwwxxb.B.B.B...",
      ".....b.b.b.xxwwwwwwxxb.B.B.B....",
      "......b.b.b.bxxxxxx.B.B.B.B.....",
      ".......b.b.b.B.B.B.B.B.B.B.B....",
      "........b.b.B.B.B.B.B.B.B.B.....",
      "...........B.B.B.B.B.B.B.B......",
      "..........B.B.B.B.B.B.B.........",
      ".........o...o.oo.o...o.........",
      "..w.............................",
      "............oo....oo............",
      "...b.b.b.b.b.nnnnnnb.b.b.b.B.B..",
      "..b.b.b.b.bnnwwwwwwnn.b.b.B.B.B.",
      "...b.b.b.bnnwwwwwwwwnn.b.B.B.B..",
      "..b.b.b.b.nwwwwwwwwwwnb.b.B.B.B.",
      "...b.b.b.nwwwwwwwwwwwwnb.B.B.B..",
      "..b.b.b.bnwwwwwwwwwwwwn.b.B.B.B.",
      "..b.b.b.bnwwwwwwwwwwwwn.B.B.B...",
      "...b.b.b.bnwwwwwwwwwwn.b.B.B.B..",
      "....b.b.b.nnwwwwwwwwnnb.B.B.B...",
      ".....b.b.b.nnwwwwwwnnb.B.B.B....",
      "......b.b.b.bnnnnnn.B.B.B.B.....",
      "..............onno..............",
      "............................wwww",
      "...........................w...w",
      "...........................w..ww",
      "...........y........y...........",
      "..........yyy......yyy..........",
      "www.www.........................",
      "w.w.w.w.........................",
      "...........................wwwww",
      "...........................wwowx",
      "..........oooo.o.o.ooo..........",
      "..............o.o.o.............",
      ".................o..............",
      "...........................w.ww.",
      "..........owoo.o.o.owo..........",
      ".........o.o.o....o.o.o.........",
      "..........ooo.o....ooo..........",
      "wwww............................",
      "wxxww...........................",
      "wxxxw...........................",
      "...........wo.......o...........",
      "...........oo......o.o..........",
      "...........oo...................",
      "...............pp...............",
      "..........................wwwww.",
      "..........................w...w.",
      ".........................wwwww.w",
      ".........................w...w.w",
      ".........................w...www",
      ".........................wwwww..",
      "..........ooo.oooo.ooo..........",
      ".yyy............................",
      "y...y...........................",
      "....y...........................",
      "..yy............................",
      "..y.............................",
      "..............................yy",
      ".........oo..........oo.......yy",
      "ggggg...........................",
      "...........y........y........ww.",
      "..........yyy......yyy.......BB.",
      "...........y........y.......BBB.",
      ".........BBBBBBBBBBBBBB.........",
      "..........dddddddddddd..........",
      "......ww.......nn........ww.....",
      "..ww..........gg.............ww.",
      "..ww...........g.............ww.",
      "..BBB......o........o.......BBB.",
      "...BB.....o.o......o.o......BB..",
      "...BB.........oooo..........BB..",
      "...BB..........nn...........BB..",
      "..ww.........................ww.",
      "..ww.......wo.......o...........",
      "..BB.......oo......o.o..........",
      "..BBB......oo...................",
      "...BB............o..............",
      "...BB.........ooo...............",
      "...............y................",
      ".............yyyyy..............",
      "..ww...........y.............ww.",
      "..BB.......y........y........BB.",
      "..BBB.....yyy......yyy......BBB.",
      "...BB......y........y.......BB..",
      "......bbbbbbbbbbbbbbbbbb........",
      "....bbbbbbbbbbbbbbbbbbbbbb......",
      "...bbbbbbbbbbbbbbbbbbbbbbbb.....",
      "...bbbbbbbbbbbbbbbbbbbbbbbb.B...",
      "..bbbbbbbbbbbbbbbbbbbbbbbbbBB...",
      ".bbbbbbbbbbbnnnnnnbbbbbbbbBBB...",
      ".bbbbbbbbbnnwwwwwwnnbbbbbBBBBB..",
      ".bbbbbbbbnnwwwwwwwwnnbbbBBBBBB..",
      ".bbbbbbbbnwwwwwwwwwwnbbbBBBBBB..",
      ".bbbbbbbnwwwwwwwwwwwwnbbBBBBBB..",
      ".bbbbbbbnwwwwwwwwwwwwnbBBBBBB...",
      "..bbbbbbbnwwwwwwwwwwnbbBBBBBB...",
      "...bbbbbbnnwwwwwwwwnnbBBBBBBB...",
      "...bbbbbbbnnwwwwwwnnbBBBBBBB....",
      "....bbbbbbbbnnnnnnbBBBBBBBB.....",
      "......bbbbbbBBBBBBBBBBBBBBB.....",
      ".......bbbbBBBBBBBBBBBBBBB......",
      ".........bBBBBBBBBBBBBBBB.......",
      "........o............o..........",
      ".........oo........oo...........",
      "..........o........o............",
      "........o....oooo....o..........",
      "wB...........................Bw.",
      "wBBB.......................BBBw.",
      "..BBB.....................BBB...",
      "........bbbbbbbbbbbbbbbbbb......",
      "......bbbbbbbbbbbbbbbbbbbbbb....",
      ".....bbbbbbbbbbbbbbbbbbbbbbbb...",
      ".....bbbbbbbbbbbbbbbbbbbbbbbb.B.",
      "....bbbbbbbbbbbbbbbbbbbbbbbbbBB.",
      "...bbbbbbbbbbbnnnnnnbbbbbbbbBBB.",
      "...bbbbbbbbbnnwwwwwwnnbbbbbBBBBB",
      "...bbbbbbbbnnwwwwwwwwnnbbbBBBBBB",
      "...bbbbbbbbnwwwwwwwwwwnbbbBBBBBB",
      "...bbbbbbbnwwwwwwwwwwwwnbbBBBBBB",
      "...bbbbbbbnwwwwwwwwwwwwnbBBBBBB.",
      "....bbbbbbbnwwwwwwwwwwnbbBBBBBB.",
      ".....bbbbbbnnwwwwwwwwnnbBBBBBBB.",
      ".....bbbbbbbnnwwwwwwnnbBBBBBBB..",
      "......bbbbbbbbnnnnnnbBBBBBBBB...",
      "........bbbbbbBBBBBBBBBBBBBBB...",
      ".........bbbbBBBBBBBBBBBBBBB....",
      "...........bBBBBBBBBBBBBBBB.....",
      "...........BBBBBBBBBBBBBB.......",
      "..........o............o........",
      "...........oo........oo.........",
      "............o........o..........",
      "..........o....oooo....o........",
      ".wwB...........................B",
      ".wwBBB.......................BBB",
      "....BBB.....................BBB.",
      ".........o....oooo....o.........",
      ".bbbbbbbbbbbyyyyyybbbbbbbbBBB...",
      ".bbbbbbbbbyywwwwwwyybbbbbBBBBB..",
      ".bbbbbbbbyywwwwwwwwyybbbBBBBBB..",
      ".bbbbbbbbywwwwwwwwwwybbbBBBBBB..",
      ".bbbbbbbywwwwwwwwwwwwybbBBBBBB..",
      ".bbbbbbbywwwwwwwwwwwwybBBBBBB...",
      "..bbbbbbbywwwwwwwwwwybbBBBBBB...",
      "...bbbbbbyywwwwwwwwyybBBBBBBB...",
      "...bbbbbbbyywwwwwwyybBBBBBBB....",
      "....bbbbbbbbyyyyyybBBBBBBBB.....",
      "...........oo....oo..........y..",
      "..........oo......oo............",
      ".............o..................",
      "...BB.....................BB....",
      "...BBB...................BBB....",
      "....BB...................BB.....",
      "....BBB.................BBB.....",
      ".....ww.................ww......",
      "...bbbbbbbbbbbyyyyyybbbbbbbbBBB.",
      "...bbbbbbbbbyywwwwwwyybbbbbBBBBB",
      "...bbbbbbbbyywwwwwwwwyybbbBBBBBB",
      "...bbbbbbbbywwwwwwwwwwybbbBBBBBB",
      "...bbbbbbbywwwwwwwwwwwwybbBBBBBB",
      "...bbbbbbbywwwwwwwwwwwwybBBBBBB.",
      "....bbbbbbbywwwwwwwwwwybbBBBBBB.",
      ".....bbbbbbyywwwwwwwwyybBBBBBBB.",
      ".....bbbbbbbyywwwwwwyybBBBBBBB..",
      "......bbbbbbbbyyyyyybBBBBBBBB...",
      ".............oo....oo........y..",
      "............oo......oo..........",
      "...............o................",
      "................ooo.............",
      ".....BB.....................BB..",
      ".....BBB...................BBB..",
      "......BB...................BB...",
      "......BBB.................BBB...",
      ".......ww.................ww....",
      "............oo....oo.........y..",
      "..ww.....owwoo....oowwo.........",
      "..BB.....owwoo....oowwo.........",
      "..BBB....owwwo....owwwo.........",
      "...BB.....ooo..oo..ooo..........",
      "...BB.........o..o..............",
      "..........ooo..oo..ooo......BB..",
      "..............o..o..........BB..",
      "...............oo...........BB..",
      "........o...o....o...o..........",
      "........o.o.o....o.o.o..........",
      ".........ooo.oooo.ooo...........",
      ".............onno...............",
      ".............oooo...............",
      "w.............................w.",
      "BBB.........................BBB.",
      ".BBB.......................BBB..",
      "..BB.......................BB...",
      "..........o...o....o...o........",
      "..........o.o.o....o.o.o........",
      "...........ooo.oooo.ooo.........",
      "...............onno.............",
      "...............oooo.............",
      "..BBB.........................BB",
      "...BBB.......................BBB",
      "....BB.......................BB.",
      "............bbbbbbbbbbbb........",
      "wwwwwww.........................",
      "wxwwwxw.........................",
      "wwxwxww.........................",
      "wwwxwww.........................",
      "............ooo......ooo........",
      "..........................wwwwww",
      "..........................wxxxxw",
      "..........................w.oo.w",
      "...........oo....oo.............",
      "..............oo................",
      ".............o..o...............",
      ".............oo....oo...........",
      "................oo..............",
      "...............o..o.............",
      ".........ooo..oo..ooo...........",
      ".BB.........................BB..",
      "ww...........................ww.",
      "...........ooo..oo..ooo.........",
      "...BB.........................BB",
      "..ww...........................w",
      "...BB........oooooo.............",
      "...BB..........pp...............",
      ".........w.......o....w.........",
      ".........w....ooo.....w.........",
      "........oo..........oo..........",
      "..........oo..........oo........",
      ".........oo..........oo.........",
      "...........................wwww.",
      "...........................wxxww",
      "...........................wxxxw",
      "......ww......o.o.o......ww.....",
      ".............o.o.o..............",
      "...........................ww...",
      "...........................www..",
      "...............nn...........BB..",
      "..........owo....o.owo..........",
      ".........o.o......o.o...........",
      "........o...o.oo.o...o..........",
      "...........o.o......o.o.........",
      "..........o...o.oo.o...o........",
      "w...............................",
      "www.............................",
      "........owowo....owowo..........",
      "..........owowo....owowo........",
      "......ww......o..o.......ww.....",
      "......ww.......oo........ww.....",
      "..gggg..........................",
      ".g..............................",
      "g..gg...........................",
      "..g..g..........................",
      "...........o..........o.........",
      ".........o..........o...........",
      "...www..........................",
      "....w...........................",
      "..w.w...........................",
      "...w............................",
      ".w..............................",
      ".........xxxxxxxxxxxx...........",
      ".......xxxxxxxxxxxxxxxx.........",
      "......xxxxxxxxxxxxxxxxxx........",
      "....xxxxxxxxxxxxxxxxxxxxxx......",
      "...xxxxxxxxxxxxxxxxxxxxxxxx.....",
      "...xxxxxxxxxxxxxxxxxxxxxxxx.z...",
      "..xxxxxxxxxxxxxxxxxxxxxxxxxzz...",
      ".xxxxxxxxxxxxxxxxxxxxxxxxxzzz...",
      ".xxxxxxxxxxxwwwwwwxxxxxxxzzzzz..",
      ".xxxxxxxxxxwwwwwwwwxxxxxzzzzzz..",
      ".xxxxxxxxxwwwwwwwwwwxxxxzzzzzz..",
      ".xxxxxxxxwwwwwwwwwwwwxxxzzzzzz..",
      ".xxxxxxxxwwwwwwwwwwwwxxzzzzzz...",
      "..xxxxxxxxwwwwwwwwwwxxxzzzzzz...",
      "...xxxxxxxxwwwwwwwwxxxzzzzzzz...",
      "...xxxxxxxxxwwwwwwxxxzzzzzzz....",
      "....xxxxxxxxxxxxxxxzzzzzzzz.....",
      "......xxxxxxzzzzzzzzzzzzzzz.....",
      ".......xxxxzzzzzzzzzzzzzzz......",
      ".........xzzzzzzzzzzzzzzz.......",
      ".........zzzzzzzzzzzzzz.........",
      "............................nnn.",
      "...........................nnnnn",
      "...........xxxxxxxxxxxx.........",
      ".........xxxxxxxxxxxxxxxx.......",
      "........xxxxxxxxxxxxxxxxxx......",
      "......xxxxxxxxxxxxxxxxxxxxxx....",
      ".....xxxxxxxxxxxxxxxxxxxxxxxx...",
      ".....xxxxxxxxxxxxxxxxxxxxxxxx.z.",
      "....xxxxxxxxxxxxxxxxxxxxxxxxxzz.",
      "...xxxxxxxxxxxxxxxxxxxxxxxxxzzz.",
      "...xxxxxxxxxxxwwwwwwxxxxxxxzzzzz",
      "...xxxxxxxxxxwwwwwwwwxxxxxzzzzzz",
      "...xxxxxxxxxwwwwwwwwwwxxxxzzzzzz",
      "...xxxxxxxxwwwwwwwwwwwwxxxzzzzzz",
      "...xxxxxxxxwwwwwwwwwwwwxxzzzzzz.",
      "....xxxxxxxxwwwwwwwwwwxxxzzzzzz.",
      ".....xxxxxxxxwwwwwwwwxxxzzzzzzz.",
      ".....xxxxxxxxxwwwwwwxxxzzzzzzz..",
      "......xxxxxxxxxxxxxxxzzzzzzzz...",
      "........xxxxxxzzzzzzzzzzzzzzz...",
      ".........xxxxzzzzzzzzzzzzzzz....",
      "...........xzzzzzzzzzzzzzzz.....",
      "...........zzzzzzzzzzzzzz.......",
      ".............................yyy",
      "............................yy..",
      "...........................yy...",
      "..........ooo......ooo.....y....",
      "...........................y....",
      ".........oowwo....owwoo......ww.",
      ".........oowwo....owwoo......BB.",
      "..........ooo.oooo.ooo......BB..",
      ".bbbbbbbbbbbvvvvvvbbbbbbbbBBB...",
      ".bbbbbbbbbvvwwwwwwvvbbbbbBBBBB..",
      ".bbbbbbbbvvwwwwwwwwvvbbbBBBBBB..",
      ".bbbbbbbbvwwwwwwwwwwvbbbBBBBBB..",
      ".bbbbbbbvwwwwwwwwwwwwvbbBBBBBB..",
      ".bbbbbbbvwwwwwwwwwwwwvbBBBBBB...",
      "..bbbbbbbvwwwwwwwwwwvbbBBBBBB...",
      "...bbbbbbvvwwwwwwwwvvbBBBBBBB...",
      "...bbbbbbbvvwwwwwwvvbBBBBBBB....",
      "....bbbbbbbbvvvvvvbBBBBBBBB.....",
      "...bbbbbbbbbbbvvvvvvbbbbbbbbBBB.",
      "...bbbbbbbbbvvwwwwwwvvbbbbbBBBBB",
      "...bbbbbbbbvvwwwwwwwwvvbbbBBBBBB",
      "...bbbbbbbbvwwwwwwwwwwvbbbBBBBBB",
      "...bbbbbbbvwwwwwwwwwwwwvbbBBBBBB",
      "...bbbbbbbvwwwwwwwwwwwwvbBBBBBB.",
      "....bbbbbbbvwwwwwwwwwwvbbBBBBBB.",
      ".....bbbbbbvvwwwwwwwwvvbBBBBBBB.",
      ".....bbbbbbbvvwwwwwwvvbBBBBBBB..",
      "......bbbbbbbbvvvvvvbBBBBBBBB...",
      "......ww......ooo........ww.....",
      ".wwww...........................",
      "w..ww...........................",
      "...BB..........nn...............",
      "..BBB.....ooo......ooo..........",
      "w.w.w...........................",
      "..ww........wo......ow..........",
      "..BB........oo......oo..........",
      "..BBB.......oo......oo..........",
      "...BB....w.....oo.....w.........",
      "...BB....w....o..o....w.........",
      "..ww......wo......ow............",
      ".wwwww..........................",
      "wwwww.w.........................",
      "w...w.w.........................",
      "w...www.........................",
      ".........w....oooo....w.........",
      ".........w............w.........",
      ".............wwwww..............",
      ".............w...w..............",
      "............wwwww.w.............",
      "..ww........w...w.w..........ww.",
      "..ww........w...www..........ww.",
      "..BB........wwwww............BB.",
      "...BB............o..........BB..",
      "...BB.........ooo...........BB..",
      "............w...w.w.............",
      "............w...www.............",
      "..ww........wwwww............ww.",
      "............oooooo..............",
      "............owwwwo..............",
      ".............................Bw.",
      "..........................BBB...",
      ".BB.............................",
      "BBB.............................",
      "..............oooooo............",
      "..............owwwwo............",
      "...............................B",
      "..............................BB",
      "....BBB.........................",
      "...BB.....owoooooooowo..........",
      "...BB........owwwwo.............",
      "yy..............................",
      "yy..........oo....oo............",
      "yy........oo........oo.......ww.",
      ".................o..........BB..",
      "..............ooo...........BB..",
      "..........oo........oo.......ww.",
      ".........owo..oo..owo...........",
      "...........owo..oo..owo.........",
      "..........owo..oo..owo..........",
      ".............................g..",
      "...........................ggggg",
      "..ww.......y........y...........",
      "..BB......yyy......yyy..........",
      "..BBB......y........y...........",
      "w.ww............................",
      ".........owwwo....owwwo......ww.",
      ".........owowo....owowo......BB.",
      ".........owowo....owowo.....BBB.",
      "..........oooooooooooo......BB..",
      ".............owwwwo.........BB.."
    ],
    "poses": {
      "p0": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [22, 23, 23, 24, 22, 0, 0, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p1": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p2": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p3": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 73, 74, 75, 76, 77, 78, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p4": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 0, 0, 0, 0, 90, 91, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p5": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [85, 86, 87, 88, 89, 0, 0, 0, 90, 91, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p6": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [94, 95, 96, 97, 96, 0, 0, 0, 0, 0, 58, 98, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p7": {"under": [0, 0, 0, 0, 0, 0, 0, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 114, 114, 114, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123], "over": [124, 125, 126, 125, 124, 0, 0, 58, 127, 128, 128, 129, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p8": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [143, 144, 145, 146, 144, 147, 0, 58, 148, 148, 127, 149, 150, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p9": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 52, 0, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p10": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 73, 154, 155, 156, 157, 158, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p11": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [169, 170, 171, 170, 169, 0, 0, 172, 173, 90, 173, 174, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p12": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 188, 188, 189, 190, 191, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p13": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [194, 147, 195, 196, 197, 198, 197, 0, 199, 50, 50, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p14": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [194, 147, 195, 196, 197, 198, 197, 0, 203, 50, 50, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p15": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 90, 91, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p16": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [211, 212, 213, 212, 211, 0, 0, 0, 214, 90, 58, 52, 0, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p17": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [213, 213, 213, 213, 213, 0, 0, 225, 91, 90, 91, 226, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p18": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 229, 230, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p19": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 234, 235, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p20": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [22, 22, 24, 22, 22, 0, 0, 0, 0, 90, 91, 52, 236, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p21": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [22, 22, 24, 22, 22, 0, 0, 0, 90, 91, 52, 236, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p22": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 241, 242, 243, 244, 245, 78, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p23": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [23, 246, 247, 248, 22, 0, 22, 58, 249, 249, 127, 129, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p24": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 52, 0, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p25": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 229, 250, 128, 128, 231, 251, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p26": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 234, 252, 128, 128, 231, 251, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p27": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [253, 253, 0, 0, 0, 0, 0, 0, 49, 50, 50, 51, 52, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p28": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 188, 260, 261, 262, 191, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p29": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [194, 147, 195, 196, 197, 198, 197, 0, 0, 0, 58, 263, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p30": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [264, 264, 0, 0, 0, 0, 0, 0, 214, 90, 58, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p31": {"under": [0, 0, 0, 0, 0, 0, 0, 267, 268, 269, 270, 271, 272, 273, 274, 275, 276, 277, 278, 279, 278, 279, 278, 280, 281, 282, 283, 284, 285, 286, 287, 288], "over": [124, 125, 126, 125, 124, 0, 0, 225, 91, 90, 91, 289, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p32": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [96, 94, 290, 94, 96, 0, 0, 0, 0, 0, 58, 52, 51, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p33": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 0, 49, 50, 50, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p34": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 291, 173, 0, 50, 50, 200, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p35": {"under": [0, 0, 0, 0, 0, 0, 0, 267, 268, 269, 270, 271, 272, 273, 292, 293, 294, 295, 296, 297, 296, 297, 296, 298, 299, 300, 301, 302, 285, 286, 287, 288], "over": [227, 228, 227, 0, 0, 0, 0, 225, 91, 90, 91, 226, 303, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p36": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 0, 307, 308, 307, 52, 236, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p37": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 229, 230, 148, 127, 149, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p38": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 234, 235, 148, 127, 149, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p39": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [212, 305, 311, 312, 311, 0, 0, 58, 249, 249, 127, 313, 314, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p40": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p41": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [264, 264, 0, 0, 0, 0, 0, 58, 127, 128, 128, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p42": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [264, 264, 0, 0, 0, 0, 58, 127, 128, 128, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p43": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [212, 211, 316, 305, 212, 0, 0, 0, 0, 0, 58, 317, 314, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p44": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 58, 225, 318, 172, 319, 266, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p45": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [320, 321, 322, 96, 322, 96, 0, 0, 323, 324, 325, 209, 326, 326, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p46": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [196, 212, 211, 196, 196, 0, 0, 58, 128, 128, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p47": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [327, 328, 329, 330, 331, 332, 0, 0, 49, 50, 50, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p48": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [327, 328, 329, 330, 331, 332, 0, 58, 249, 249, 127, 333, 102, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p49": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [334, 335, 336, 337, 338, 0, 338, 0, 49, 50, 50, 0, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p50": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 323, 324, 325, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p51": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [339, 339, 339, 339, 0, 339, 340, 241, 73, 75, 76, 78, 79, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p52": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 52, 51, 52, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p53": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [311, 212, 196, 212, 311, 0, 0, 0, 214, 90, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p54": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [72, 72, 341, 72, 72, 0, 0, 73, 342, 343, 344, 77, 78, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p55": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 345, 346], "over": [238, 239, 240, 239, 238, 58, 148, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p56": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 58, 148, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p57": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 345, 346], "over": [68, 69, 70, 71, 72, 0, 0, 90, 91, 315, 150, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p58": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 0, 0, 90, 91, 315, 150, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p59": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [85, 86, 87, 348, 349, 55, 55, 350, 351, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p60": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 354, 354, 55, 55, 350, 351, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p61": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 90, 91, 209, 210, 52, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p62": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 209, 210, 52, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p63": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [143, 144, 145, 146, 144, 147, 188, 355, 356, 357, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 79, 36, 38, 39, 39, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p64": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [143, 144, 145, 146, 144, 147, 0, 188, 355, 356, 357, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p65": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 345, 346], "over": [360, 360, 361, 362, 362, 55, 363, 364, 365, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p66": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [360, 360, 361, 360, 360, 354, 354, 55, 363, 364, 365, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p67": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [212, 305, 311, 312, 311, 0, 0, 384, 385, 386, 385, 387, 0, 0, 0, 0, 0, 0, 388, 389, 390, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p68": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [212, 305, 311, 312, 311, 0, 0, 410, 411, 412, 411, 413, 0, 0, 0, 0, 0, 0, 414, 415, 416, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p69": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [212, 305, 311, 312, 311, 0, 0, 172, 173, 90, 173, 417, 0, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p70": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [23, 246, 247, 248, 22, 0, 428, 385, 0, 429, 429, 430, 150, 0, 0, 0, 0, 0, 0, 0, 431, 432, 433, 434, 435, 435, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p71": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [23, 246, 247, 248, 22, 0, 446, 411, 0, 447, 447, 448, 449, 0, 0, 0, 0, 0, 0, 0, 450, 451, 452, 453, 454, 454, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p72": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [23, 246, 247, 248, 22, 0, 455, 173, 0, 50, 50, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p73": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [212, 305, 311, 312, 311, 0, 0, 214, 90, 58, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p74": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [212, 305, 311, 312, 311, 0, 0, 0, 214, 90, 58, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p75": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [212, 211, 316, 305, 212, 0, 0, 0, 0, 58, 263, 51, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p76": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [212, 211, 316, 305, 212, 0, 0, 0, 0, 0, 58, 263, 51, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p77": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [169, 170, 171, 170, 169, 0, 25, 456, 457, 458, 459, 460, 31, 31, 31, 31, 32, 33, 33, 34, 35, 79, 36, 38, 39, 39, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p78": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [169, 170, 171, 170, 169, 0, 0, 25, 456, 457, 458, 459, 460, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p79": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21, 345, 346], "over": [196, 212, 211, 196, 196, 241, 242, 243, 244, 461, 462, 463, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p80": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [196, 212, 211, 196, 196, 0, 0, 241, 242, 243, 244, 461, 462, 463, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p81": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [124, 125, 126, 125, 124, 0, 0, 229, 464, 465, 384, 466, 467, 468, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p82": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [124, 125, 126, 125, 124, 0, 0, 234, 473, 474, 410, 475, 476, 477, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p83": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [124, 125, 126, 125, 124, 0, 0, 58, 225, 318, 172, 333, 303, 52, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p84": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 486, 235, 235, 252, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p85": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 229, 230, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p86": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 58, 148, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p87": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [487, 488, 488, 487, 489, 487, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p88": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [487, 488, 488, 487, 489, 487, 0, 0, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p89": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [487, 488, 488, 487, 489, 487, 58, 249, 249, 127, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p90": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [487, 488, 488, 487, 489, 487, 0, 58, 249, 249, 127, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p91": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [144, 151, 152, 153, 144, 0, 490, 385, 0, 429, 429, 491, 492, 0, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p92": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [144, 151, 152, 153, 144, 0, 493, 411, 0, 447, 447, 494, 495, 0, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p93": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 291, 173, 0, 50, 50, 200, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p94": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [482, 483, 484, 485, 482, 0, 0, 229, 464, 465, 384, 496, 492, 491, 0, 0, 0, 0, 0, 0, 431, 390, 471, 497, 470, 498, 498, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p95": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [482, 483, 484, 485, 482, 0, 0, 234, 473, 474, 410, 499, 495, 494, 0, 0, 0, 0, 0, 0, 450, 416, 479, 500, 478, 501, 501, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p96": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 58, 225, 318, 172, 129, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p97": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 58, 127, 128, 128, 149, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p98": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p99": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [144, 151, 152, 153, 144, 188, 188, 189, 190, 502, 503, 503, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p100": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 188, 188, 189, 190, 502, 503, 503, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p101": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [256, 257, 258, 259, 208, 0, 0, 49, 50, 50, 504, 505, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p102": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 0, 49, 50, 50, 504, 505, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p103": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 345, 346], "over": [68, 69, 70, 71, 72, 0, 307, 308, 307, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p104": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 0, 307, 308, 307, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p105": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [204, 205, 206, 207, 208, 0, 506, 229, 0, 429, 429, 430, 150, 0, 0, 0, 0, 0, 388, 389, 390, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p106": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [204, 205, 206, 207, 208, 0, 507, 234, 0, 447, 447, 448, 449, 0, 0, 0, 0, 0, 414, 415, 416, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p107": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 508, 58, 0, 50, 50, 265, 266, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p108": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [509, 510, 511, 311, 511, 311, 0, 58, 127, 128, 128, 313, 512, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p109": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 513, 512, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p110": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [198, 514, 515, 514, 198, 0, 0, 73, 154, 155, 156, 78, 516, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p111": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [22, 22, 24, 22, 22, 58, 127, 128, 128, 333, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p112": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [22, 22, 24, 22, 22, 0, 0, 58, 127, 128, 128, 333, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p113": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 58, 517, 150, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p114": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 0, 58, 517, 150, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p115": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [213, 213, 213, 213, 213, 0, 0, 464, 518, 386, 518, 519, 492, 0, 0, 0, 0, 0, 0, 0, 431, 390, 471, 497, 470, 498, 498, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p116": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [213, 213, 213, 213, 213, 0, 0, 473, 520, 412, 520, 521, 495, 0, 0, 0, 0, 0, 0, 0, 450, 416, 479, 500, 478, 501, 501, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p117": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [213, 213, 213, 213, 213, 0, 0, 225, 91, 90, 91, 289, 130, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p118": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 0, 323, 324, 325, 315, 150, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p119": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [522, 254, 523, 254, 522, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p120": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [522, 254, 523, 254, 522, 0, 0, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p121": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 58, 128, 128, 127, 333, 236, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p122": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [238, 239, 240, 239, 238, 0, 0, 0, 0, 58, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 31, 81, 83, 84, 84, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p123": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 0, 0, 0, 58, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p124": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [334, 335, 336, 337, 338, 0, 338, 229, 250, 524, 524, 466, 467, 468, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p125": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [334, 335, 336, 337, 338, 0, 338, 234, 252, 525, 525, 475, 476, 477, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p126": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [334, 335, 336, 337, 338, 0, 338, 58, 127, 128, 128, 333, 303, 52, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p127": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [339, 339, 339, 339, 0, 339, 339, 49, 50, 50, 52, 0, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p128": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [339, 339, 339, 339, 0, 339, 339, 0, 49, 50, 50, 52, 0, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p129": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 0, 323, 324, 325, 200, 526, 527, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p130": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 200, 526, 527, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p131": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [528, 529, 530, 531, 72, 0, 307, 308, 307, 52, 236, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p132": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [528, 529, 530, 531, 72, 0, 0, 0, 307, 308, 307, 52, 236, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p133": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [256, 257, 258, 259, 208, 0, 0, 0, 0, 58, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p134": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 0, 0, 0, 58, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p135": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 0, 532, 412, 234, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p136": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 0, 533, 90, 58, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p137": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 0, 214, 90, 58, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p138": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [534, 535, 536, 537, 523, 538, 523, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p139": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [534, 535, 536, 537, 523, 538, 523, 0, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p140": {"under": [0, 0, 0, 0, 0, 0, 0, 539, 540, 541, 542, 543, 544, 545, 546, 547, 548, 549, 550, 550, 550, 550, 550, 551, 552, 553, 554, 555, 556, 557, 558, 559], "over": [560, 561, 561, 561, 560, 0, 0, 464, 518, 386, 518, 519, 492, 491, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p141": {"under": [0, 0, 0, 0, 0, 0, 0, 562, 563, 564, 565, 566, 567, 568, 569, 570, 571, 572, 573, 573, 573, 573, 573, 574, 575, 576, 577, 578, 579, 580, 581, 582], "over": [560, 561, 561, 561, 560, 0, 0, 473, 520, 412, 520, 521, 495, 494, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p142": {"under": [0, 0, 0, 0, 0, 0, 0, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 114, 114, 114, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123], "over": [560, 561, 561, 561, 560, 0, 0, 225, 91, 90, 91, 289, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p143": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [198, 514, 515, 514, 198, 188, 188, 189, 190, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p144": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [198, 514, 515, 514, 198, 0, 0, 188, 188, 189, 190, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p145": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [311, 212, 196, 212, 311, 0, 58, 148, 148, 127, 333, 51, 52, 232, 233, 38, 37, 36, 35, 34, 32, 31, 81, 83, 84, 84, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p146": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [311, 212, 196, 212, 311, 0, 0, 58, 148, 148, 127, 333, 51, 52, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p147": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [528, 529, 530, 531, 72, 0, 291, 173, 0, 50, 50, 513, 314, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p148": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [256, 257, 258, 259, 208, 0, 0, 90, 91, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p149": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 0, 0, 90, 91, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p150": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21, 92], "over": [309, 310, 309, 0, 0, 0, 225, 91, 90, 91, 226, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p151": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 225, 91, 90, 91, 226, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p152": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 345, 346], "over": [583, 248, 23, 584, 585, 586, 127, 128, 128, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p153": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [583, 248, 23, 584, 585, 587, 0, 58, 127, 128, 128, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p154": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 58, 127, 128, 128, 231, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p155": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 241, 588, 589, 244, 590, 516, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p156": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 591, 592, 593, 594, 595, 595, 595, 595, 595, 596, 597, 598, 599, 600, 381, 382, 383, 345], "over": [94, 95, 96, 97, 96, 0, 506, 229, 0, 429, 429, 491, 492, 491, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p157": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 601, 602, 603, 604, 605, 605, 605, 605, 605, 606, 607, 608, 609, 610, 406, 407, 408, 409], "over": [94, 95, 96, 97, 96, 0, 507, 234, 0, 447, 447, 494, 495, 494, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p158": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [94, 95, 96, 97, 96, 0, 508, 58, 0, 50, 50, 200, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p159": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 486, 235, 235, 252, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p160": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 229, 230, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p161": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 58, 148, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p162": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [227, 228, 227, 0, 0, 0, 58, 127, 128, 128, 129, 130, 0, 254, 255, 83, 82, 81, 32, 34, 35, 79, 36, 38, 39, 39, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p163": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 58, 127, 128, 128, 129, 130, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p164": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [227, 228, 227, 0, 0, 0, 307, 308, 307, 209, 326, 326, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p165": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 0, 307, 308, 307, 209, 326, 326, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p166": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [482, 483, 484, 485, 482, 0, 0, 307, 308, 307, 51, 52, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p167": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 0, 307, 308, 307, 51, 52, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p168": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [198, 514, 515, 514, 198, 0, 307, 308, 307, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p169": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [198, 514, 515, 514, 198, 0, 0, 0, 307, 308, 307, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p170": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 345, 346], "over": [85, 86, 87, 88, 89, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p171": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 0, 0, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p172": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [560, 561, 561, 561, 560, 0, 0, 0, 0, 58, 263, 0, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p173": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [560, 561, 561, 561, 560, 0, 0, 0, 0, 0, 58, 263, 0, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p174": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [253, 253, 0, 0, 0, 0, 58, 127, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p175": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [253, 253, 0, 0, 0, 0, 0, 58, 127, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p176": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [487, 488, 488, 487, 489, 487, 0, 90, 91, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p177": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [487, 488, 488, 487, 489, 487, 0, 0, 0, 90, 91, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p178": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [509, 510, 511, 311, 511, 311, 0, 58, 127, 128, 128, 129, 130, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p179": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 58, 225, 318, 172, 333, 236, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p180": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [612, 95, 613, 95, 94, 0, 0, 0, 90, 91, 52, 51, 52, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p181": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [612, 95, 613, 95, 94, 0, 0, 0, 0, 90, 91, 52, 51, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p182": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [509, 510, 511, 311, 511, 311, 0, 188, 355, 356, 357, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p183": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 188, 188, 82, 615, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p184": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 92], "over": [320, 321, 322, 96, 322, 96, 0, 0, 0, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p185": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [320, 321, 322, 96, 322, 96, 0, 0, 0, 0, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p186": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 188, 617, 618, 619, 620, 621, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p187": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 188, 622, 261, 262, 620, 621, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p188": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 188, 260, 261, 262, 620, 621, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p189": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [623, 239, 624, 625, 626, 96, 0, 58, 128, 128, 127, 58, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p190": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 0, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p191": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21, 92], "over": [623, 239, 624, 625, 626, 96, 0, 49, 50, 50, 627, 628, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p192": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [623, 239, 624, 625, 626, 96, 0, 0, 49, 50, 50, 627, 628, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p193": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 345, 346], "over": [629, 630, 631, 632, 633, 634, 363, 364, 365, 635, 636, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p194": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [629, 630, 631, 637, 638, 639, 354, 55, 363, 364, 365, 635, 636, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p195": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [143, 144, 145, 146, 144, 147, 506, 229, 0, 429, 429, 640, 641, 468, 147, 642, 36, 79, 35, 643, 431, 81, 83, 644, 645, 254, 254, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p196": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [143, 144, 145, 146, 144, 147, 507, 234, 0, 447, 447, 646, 647, 477, 0, 648, 649, 649, 38, 36, 450, 650, 32, 31, 81, 188, 188, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p197": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [143, 144, 145, 146, 144, 147, 508, 58, 0, 50, 50, 209, 210, 52, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p198": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [68, 69, 70, 71, 72, 188, 188, 82, 615, 651, 652, 30, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p199": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 188, 188, 82, 615, 651, 652, 30, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p200": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [653, 653, 653, 653, 0, 654, 655, 73, 75, 76, 656, 657, 79, 79, 79, 79, 35, 80, 80, 34, 32, 31, 81, 83, 84, 84, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p201": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [653, 653, 653, 653, 0, 653, 654, 658, 73, 75, 76, 656, 657, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p202": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 58, 127, 128, 128, 58, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p203": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 0, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p204": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [85, 86, 87, 88, 89, 0, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p205": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 0, 0, 0, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p206": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [311, 212, 196, 212, 311, 0, 0, 0, 0, 0, 229, 659, 492, 491, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p207": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [311, 212, 196, 212, 311, 0, 0, 0, 0, 0, 234, 660, 495, 494, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p208": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [311, 212, 196, 212, 311, 0, 0, 0, 0, 0, 58, 661, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p209": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [334, 335, 336, 337, 338, 0, 338, 229, 250, 524, 524, 496, 492, 0, 147, 642, 36, 79, 35, 643, 431, 81, 83, 644, 645, 254, 254, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p210": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [334, 335, 336, 337, 338, 0, 338, 234, 252, 525, 525, 499, 495, 0, 0, 648, 649, 649, 38, 36, 450, 650, 32, 31, 81, 188, 188, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p211": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [334, 335, 336, 337, 338, 0, 338, 58, 127, 128, 128, 129, 130, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p212": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 486, 252, 525, 525, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p213": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 229, 250, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p214": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 58, 127, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p215": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [72, 72, 341, 72, 72, 188, 664, 665, 666, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p216": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [72, 72, 341, 72, 72, 0, 0, 188, 664, 665, 666, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p217": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 92], "over": [662, 662, 663, 662, 662, 0, 0, 0, 0, 58, 263, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p218": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 0, 0, 0, 58, 263, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p219": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [94, 616, 667, 95, 94, 0, 0, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p220": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [94, 616, 667, 95, 94, 0, 0, 0, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p221": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [124, 125, 126, 125, 124, 0, 0, 0, 0, 58, 517, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p222": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [124, 125, 126, 125, 124, 0, 0, 0, 0, 0, 58, 517, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p223": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [290, 94, 616, 290, 290, 241, 668, 669, 670, 671, 672, 78, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p224": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 241, 668, 669, 670, 671, 672, 78, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]}
    },
    "looks": {
      "state_lifecycle_requested": {"kind": "state", "name": "Asked for", "loop": true, "still": 0, "steps": [["p0", 0, 200], ["p0", 30, 200], ["p0", 330, 200], ["p0", 15, 200], ["p0", 345, 200], ["p0", 0, 200], ["p0", 0, 200], ["p0", 0, 200]]},
      "state_lifecycle_open": {"kind": "state", "name": "Open", "loop": true, "still": 0, "steps": [["p1", 0, 2200], ["p2", 0, 140]]},
      "state_lifecycle_part_answered": {"kind": "state", "name": "Some answered", "loop": false, "still": 0, "steps": [["p3", 0, 1000]]},
      "state_lifecycle_all_answered": {"kind": "state", "name": "All answered", "loop": true, "still": 0, "steps": [["p4", 0, 700], ["p5", 0, 700]]},
      "state_lifecycle_closed": {"kind": "state", "name": "Finished", "loop": false, "still": 0, "steps": [["p6", 0, 1000]]},
      "state_lifecycle_withdrawn": {"kind": "state", "name": "Withdrawn", "loop": false, "still": 0, "steps": [["p7", 0, 1000]]},
      "state_lifecycle_replaced": {"kind": "state", "name": "Replaced", "loop": false, "still": 0, "steps": [["p8", 0, 1000]]},
      "state_send_idle": {"kind": "state", "name": "No send", "loop": false, "still": 0, "steps": [["p9", 90, 1000]]},
      "state_send_sending": {"kind": "state", "name": "Sending", "loop": true, "still": 0, "steps": [["p10", 0, 50], ["p10", 15, 50], ["p10", 30, 50], ["p10", 45, 50], ["p10", 60, 50], ["p10", 75, 50], ["p10", 90, 50], ["p10", 105, 50], ["p10", 120, 50], ["p10", 135, 50], ["p10", 150, 50], ["p10", 165, 50], ["p10", 180, 50], ["p10", 195, 50], ["p10", 210, 50], ["p10", 225, 50], ["p10", 240, 50], ["p10", 255, 50], ["p10", 270, 50], ["p10", 285, 50], ["p10", 300, 50], ["p10", 315, 50], ["p10", 330, 50], ["p10", 345, 50]]},
      "state_send_refused": {"kind": "state", "name": "Not sent", "loop": true, "still": 0, "steps": [["p11", 0, 80], ["p11", 15, 80], ["p11", 345, 80], ["p11", 15, 80], ["p11", 345, 80], ["p11", 0, 80]]},
      "state_send_saved_waiting": {"kind": "state", "name": "Saved, heard", "loop": true, "still": 0, "steps": [["p12", 0, 200], ["p12", 30, 200], ["p12", 330, 200], ["p12", 15, 200], ["p12", 345, 200], ["p12", 0, 200], ["p12", 0, 200], ["p12", 0, 200]]},
      "state_send_saved_unheard": {"kind": "state", "name": "Saved, unheard", "loop": true, "still": 0, "steps": [["p13", 0, 600], ["p14", 0, 600]]},
      "state_send_taken": {"kind": "state", "name": "Picked up", "loop": false, "still": 0, "steps": [["p15", 0, 1000]]},
      "state_send_working": {"kind": "state", "name": "Working", "loop": true, "still": 0, "steps": [["p16", 0, 50], ["p16", 15, 50], ["p16", 30, 50], ["p16", 45, 50], ["p16", 60, 50], ["p16", 75, 50], ["p16", 90, 50], ["p16", 105, 50], ["p16", 120, 50], ["p16", 135, 50], ["p16", 150, 50], ["p16", 165, 50], ["p16", 180, 50], ["p16", 195, 50], ["p16", 210, 50], ["p16", 225, 50], ["p16", 240, 50], ["p16", 255, 50], ["p16", 270, 50], ["p16", 285, 50], ["p16", 300, 50], ["p16", 315, 50], ["p16", 330, 50], ["p16", 345, 50]]},
      "state_send_stopped": {"kind": "state", "name": "Stopped", "loop": false, "still": 0, "steps": [["p17", 270, 1000]]},
      "state_send_handed_off": {"kind": "state", "name": "Waiting elsewhere", "loop": true, "still": 0, "steps": [["p18", 0, 600], ["p19", 0, 600]]},
      "state_send_done": {"kind": "state", "name": "Done", "loop": true, "still": 0, "steps": [["p20", 0, 700], ["p21", 0, 700]]},
      "state_send_touring": {"kind": "state", "name": "Touring", "loop": true, "still": 0, "steps": [["p22", 0, 450], ["p22", 45, 450], ["p22", 0, 450], ["p22", 315, 450]]},
      "state_send_stranded": {"kind": "state", "name": "Left unanswered", "loop": false, "still": 0, "steps": [["p23", 180, 1000]]},
      "state_answer_idle": {"kind": "state", "name": "No answer waits", "loop": false, "still": 0, "steps": [["p24", 0, 1000]]},
      "state_answer_saved_waiting": {"kind": "state", "name": "Answer saved", "loop": true, "still": 0, "steps": [["p25", 270, 600], ["p26", 270, 600]]},
      "state_answer_taken": {"kind": "state", "name": "Answer taken", "loop": true, "still": 0, "steps": [["p27", 0, 130], ["p27", 15, 130], ["p27", 30, 130], ["p27", 45, 130], ["p27", 60, 130], ["p27", 75, 130], ["p27", 90, 130], ["p27", 105, 130], ["p27", 120, 130], ["p27", 135, 130], ["p27", 150, 130], ["p27", 165, 130], ["p27", 180, 130], ["p27", 195, 130], ["p27", 210, 130], ["p27", 225, 130], ["p27", 240, 130], ["p27", 255, 130], ["p27", 270, 130], ["p27", 285, 130], ["p27", 300, 130], ["p27", 315, 130], ["p27", 330, 130], ["p27", 345, 130]]},
      "state_agent_listening": {"kind": "state", "name": "Listening", "loop": true, "still": 0, "steps": [["p28", 0, 200], ["p28", 30, 200], ["p28", 330, 200], ["p28", 15, 200], ["p28", 345, 200], ["p28", 0, 200], ["p28", 0, 200], ["p28", 0, 200]]},
      "state_agent_not_listening": {"kind": "state", "name": "Not listening", "loop": false, "still": 0, "steps": [["p29", 90, 1000]]},
      "state_agent_busy": {"kind": "state", "name": "Busy", "loop": true, "still": 0, "steps": [["p30", 0, 130], ["p30", 15, 130], ["p30", 30, 130], ["p30", 45, 130], ["p30", 60, 130], ["p30", 75, 130], ["p30", 90, 130], ["p30", 105, 130], ["p30", 120, 130], ["p30", 135, 130], ["p30", 150, 130], ["p30", 165, 130], ["p30", 180, 130], ["p30", 195, 130], ["p30", 210, 130], ["p30", 225, 130], ["p30", 240, 130], ["p30", 255, 130], ["p30", 270, 130], ["p30", 285, 130], ["p30", 300, 130], ["p30", 315, 130], ["p30", 330, 130], ["p30", 345, 130]]},
      "state_agent_session_gone": {"kind": "state", "name": "Session closed", "loop": false, "still": 0, "steps": [["p31", 0, 1000]]},
      "state_agent_ended": {"kind": "state", "name": "Wait ended", "loop": false, "still": 0, "steps": [["p32", 180, 1000]]},
      "state_connection_connected": {"kind": "state", "name": "Connected", "loop": false, "still": 0, "steps": [["p33", 45, 1000]]},
      "state_connection_reconnecting": {"kind": "state", "name": "Reconnecting", "loop": true, "still": 0, "steps": [["p34", 0, 80], ["p34", 15, 80], ["p34", 345, 80], ["p34", 15, 80], ["p34", 345, 80], ["p34", 0, 80]]},
      "state_connection_service_down": {"kind": "state", "name": "Service down", "loop": false, "still": 0, "steps": [["p35", 0, 1000]]},
      "state_connection_restarted": {"kind": "state", "name": "Restarted", "loop": true, "still": 0, "steps": [["p36", 0, 50], ["p36", 15, 50], ["p36", 30, 50], ["p36", 45, 50], ["p36", 60, 50], ["p36", 75, 50], ["p36", 90, 50], ["p36", 105, 50], ["p36", 120, 50], ["p36", 135, 50], ["p36", 150, 50], ["p36", 165, 50], ["p36", 180, 50], ["p36", 195, 50], ["p36", 210, 50], ["p36", 225, 50], ["p36", 240, 50], ["p36", 255, 50], ["p36", 270, 50], ["p36", 285, 50], ["p36", 300, 50], ["p36", 315, 50], ["p36", 330, 50], ["p36", 345, 50]]},
      "state_connection_other_port": {"kind": "state", "name": "Moved", "loop": true, "still": 0, "steps": [["p37", 0, 600], ["p38", 0, 600]]},
      "state_connection_wrong_project": {"kind": "state", "name": "Wrong project", "loop": false, "still": 0, "steps": [["p39", 0, 1000]]},
      "state_page_idle": {"kind": "state", "name": "Ready", "loop": false, "still": 0, "steps": [["p40", 30, 1000]]},
      "state_page_writing": {"kind": "state", "name": "Typing", "loop": true, "still": 0, "steps": [["p41", 0, 700], ["p42", 0, 700]]},
      "state_page_stale": {"kind": "state", "name": "Out of date", "loop": false, "still": 0, "steps": [["p43", 0, 1000]]},
      "state_page_reloading": {"kind": "state", "name": "Reloading", "loop": true, "still": 0, "steps": [["p44", 345, 50], ["p44", 330, 50], ["p44", 315, 50], ["p44", 300, 50], ["p44", 285, 50], ["p44", 270, 50], ["p44", 255, 50], ["p44", 240, 50], ["p44", 225, 50], ["p44", 210, 50], ["p44", 195, 50], ["p44", 180, 50], ["p44", 165, 50], ["p44", 150, 50], ["p44", 135, 50], ["p44", 120, 50], ["p44", 105, 50], ["p44", 90, 50], ["p44", 75, 50], ["p44", 60, 50], ["p44", 45, 50], ["p44", 30, 50], ["p44", 15, 50], ["p44", 0, 50]]},
      "state_page_rebuilt": {"kind": "state", "name": "Rebuilt", "loop": false, "still": 0, "steps": [["p45", 0, 1000]]},
      "state_page_offer_newer": {"kind": "state", "name": "Newer waits", "loop": true, "still": 0, "steps": [["p46", 0, 200], ["p46", 30, 200], ["p46", 330, 200], ["p46", 15, 200], ["p46", 345, 200], ["p46", 0, 200], ["p46", 0, 200], ["p46", 0, 200]]},
      "state_tab_owner": {"kind": "state", "name": "This tab", "loop": false, "still": 0, "steps": [["p47", 315, 1000]]},
      "state_tab_other_tab": {"kind": "state", "name": "Other tab", "loop": false, "still": 0, "steps": [["p48", 0, 1000]]},
      "state_verdict_unanswered": {"kind": "state", "name": "Not answered", "loop": false, "still": 0, "steps": [["p49", 225, 1000]]},
      "state_verdict_approved": {"kind": "state", "name": "Approved", "loop": false, "still": 0, "steps": [["p50", 0, 1000]]},
      "state_verdict_changes": {"kind": "state", "name": "Changes asked", "loop": false, "still": 0, "steps": [["p51", 0, 1000]]},
      "state_next_no_next": {"kind": "state", "name": "No next", "loop": false, "still": 0, "steps": [["p52", 180, 1000]]},
      "state_next_preparing": {"kind": "state", "name": "Preparing", "loop": true, "still": 0, "steps": [["p53", 0, 130], ["p53", 15, 130], ["p53", 30, 130], ["p53", 45, 130], ["p53", 60, 130], ["p53", 75, 130], ["p53", 90, 130], ["p53", 105, 130], ["p53", 120, 130], ["p53", 135, 130], ["p53", 150, 130], ["p53", 165, 130], ["p53", 180, 130], ["p53", 195, 130], ["p53", 210, 130], ["p53", 225, 130], ["p53", 240, 130], ["p53", 255, 130], ["p53", 270, 130], ["p53", 285, 130], ["p53", 300, 130], ["p53", 315, 130], ["p53", 330, 130], ["p53", 345, 130]]},
      "state_next_next_ready": {"kind": "state", "name": "Next ready", "loop": true, "still": 0, "steps": [["p54", 0, 200], ["p54", 30, 200], ["p54", 330, 200], ["p54", 15, 200], ["p54", 345, 200], ["p54", 0, 200], ["p54", 0, 200], ["p54", 0, 200]]},
      "event_lifecycle_page_claims": {"kind": "event", "name": "Claimed", "loop": false, "still": 2, "steps": [["p55", 0, 160], ["p56", 0, 200], ["p56", 0, 700]], "settle": "state_lifecycle_open"},
      "event_lifecycle_first_answer": {"kind": "event", "name": "One answered", "loop": false, "still": 2, "steps": [["p57", 0, 160], ["p58", 0, 200], ["p58", 0, 700]], "settle": "state_lifecycle_part_answered"},
      "event_lifecycle_only_answer": {"kind": "event", "name": "Answered", "loop": false, "still": 2, "steps": [["p59", 0, 160], ["p60", 0, 200], ["p60", 0, 700]], "settle": "state_lifecycle_all_answered"},
      "event_lifecycle_last_answer": {"kind": "event", "name": "Last answered", "loop": false, "still": 3, "steps": [["p61", 0, 200], ["p62", 0, 120], ["p61", 0, 200], ["p61", 0, 700]], "settle": "state_lifecycle_all_answered"},
      "event_lifecycle_answer_revised": {"kind": "event", "name": "Answer changed", "loop": false, "still": 1, "steps": [["p63", 0, 180], ["p64", 0, 700]], "settle": "state_lifecycle_all_answered"},
      "event_lifecycle_finish_pressed": {"kind": "event", "name": "Finish pressed", "loop": false, "still": 2, "steps": [["p65", 0, 160], ["p66", 0, 200], ["p66", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_lifecycle_finish_refused_working": {"kind": "event", "name": "Finish refused", "loop": false, "still": 4, "steps": [["p67", 0, 80], ["p68", 0, 80], ["p67", 0, 80], ["p68", 0, 80], ["p69", 0, 700]], "settle": "state_lifecycle_requested"},
      "event_lifecycle_finish_refused_open_questions": {"kind": "event", "name": "Finish asks first", "loop": false, "still": 4, "steps": [["p70", 0, 80], ["p71", 0, 80], ["p70", 0, 80], ["p71", 0, 80], ["p72", 0, 700]], "settle": "state_lifecycle_requested"},
      "event_lifecycle_close_command": {"kind": "event", "name": "Closed by Compass", "loop": false, "still": 1, "steps": [["p73", 0, 180], ["p74", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_lifecycle_time_closes": {"kind": "event", "name": "Closed by time", "loop": false, "still": 1, "steps": [["p75", 0, 180], ["p76", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_lifecycle_cancelled": {"kind": "event", "name": "Cancelled", "loop": false, "still": 1, "steps": [["p77", 0, 180], ["p78", 0, 700]], "settle": "state_lifecycle_withdrawn"},
      "event_lifecycle_newer_review": {"kind": "event", "name": "Newer review", "loop": false, "still": 2, "steps": [["p79", 0, 160], ["p80", 0, 200], ["p80", 0, 700]], "settle": "state_lifecycle_replaced"},
      "event_lifecycle_answer_refused_ended": {"kind": "event", "name": "Answer too late", "loop": false, "still": 4, "steps": [["p81", 0, 80], ["p82", 0, 80], ["p81", 0, 80], ["p82", 0, 80], ["p83", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_send_send_pressed": {"kind": "event", "name": "Send pressed", "loop": false, "still": 2, "steps": [["p84", 0, 200], ["p85", 0, 200], ["p86", 0, 700]], "settle": "state_send_sending"},
      "event_send_save_with_listener": {"kind": "event", "name": "Saved with listener", "loop": false, "still": 2, "steps": [["p87", 0, 160], ["p88", 0, 200], ["p88", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_send_save_without_listener": {"kind": "event", "name": "Saved, no listener", "loop": false, "still": 1, "steps": [["p89", 0, 180], ["p90", 0, 700]], "settle": "state_send_saved_unheard"},
      "event_send_send_failed": {"kind": "event", "name": "Send failed", "loop": false, "still": 4, "steps": [["p91", 0, 80], ["p92", 0, 80], ["p91", 0, 80], ["p92", 0, 80], ["p93", 0, 700]], "settle": "state_send_refused"},
      "event_send_reload_during_send": {"kind": "event", "name": "Reload mid-send", "loop": false, "still": 4, "steps": [["p94", 0, 80], ["p95", 0, 80], ["p94", 0, 80], ["p95", 0, 80], ["p96", 0, 700]], "settle": "state_send_refused"},
      "event_send_repeat_send_kept_once": {"kind": "event", "name": "Kept once", "loop": false, "still": 3, "steps": [["p97", 0, 200], ["p98", 0, 120], ["p97", 0, 200], ["p97", 0, 700]], "settle": "state_send_refused"},
      "event_send_send_back_on": {"kind": "event", "name": "Send on again", "loop": false, "still": 2, "steps": [["p99", 0, 160], ["p100", 0, 200], ["p100", 0, 700]], "settle": "state_send_idle"},
      "event_send_listener_lost": {"kind": "event", "name": "Listener lost", "loop": false, "still": 1, "steps": [["p101", 0, 180], ["p102", 0, 700]], "settle": "state_send_saved_unheard"},
      "event_send_waiter_takes_send": {"kind": "event", "name": "Taken", "loop": false, "still": 2, "steps": [["p103", 0, 160], ["p104", 0, 200], ["p104", 0, 700]], "settle": "state_send_taken"},
      "event_send_second_waiter_refused": {"kind": "event", "name": "Second refused", "loop": false, "still": 4, "steps": [["p105", 0, 80], ["p106", 0, 80], ["p105", 0, 80], ["p106", 0, 80], ["p107", 0, 700]], "settle": "state_send_taken"},
      "event_send_delivery_repeated": {"kind": "event", "name": "Printed twice", "loop": false, "still": 3, "steps": [["p108", 0, 200], ["p109", 0, 120], ["p108", 0, 200], ["p108", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_send_agent_working": {"kind": "event", "name": "Started", "loop": false, "still": 12, "steps": [["p110", 0, 40], ["p110", 30, 40], ["p110", 60, 40], ["p110", 90, 40], ["p110", 120, 40], ["p110", 150, 40], ["p110", 180, 40], ["p110", 210, 40], ["p110", 240, 40], ["p110", 270, 40], ["p110", 300, 40], ["p110", 330, 40], ["p110", 0, 700]], "settle": "state_send_working"},
      "event_send_agent_done": {"kind": "event", "name": "Finished round", "loop": false, "still": 2, "steps": [["p111", 0, 160], ["p112", 0, 200], ["p112", 0, 700]], "settle": "state_send_done"},
      "event_send_stale_done_ignored": {"kind": "event", "name": "Old done ignored", "loop": false, "still": 1, "steps": [["p113", 0, 180], ["p114", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_send_agent_stopped": {"kind": "event", "name": "Compass stopped", "loop": false, "still": 4, "steps": [["p115", 0, 80], ["p116", 0, 80], ["p115", 0, 80], ["p116", 0, 80], ["p117", 0, 700]], "settle": "state_send_stopped"},
      "event_send_agent_hands_off": {"kind": "event", "name": "Passed on", "loop": false, "still": 4, "steps": [["p118", 0, 150], ["p118", 45, 150], ["p118", 315, 150], ["p118", 30, 150], ["p118", 0, 700]], "settle": "state_send_handed_off"},
      "event_send_agent_returns": {"kind": "event", "name": "Back", "loop": false, "still": 2, "steps": [["p119", 0, 160], ["p120", 0, 200], ["p120", 0, 700]], "settle": "state_send_working"},
      "event_send_tour_starts": {"kind": "event", "name": "Tour starts", "loop": false, "still": 4, "steps": [["p121", 0, 150], ["p121", 45, 150], ["p121", 315, 150], ["p121", 30, 150], ["p121", 0, 700]], "settle": "state_send_touring"},
      "event_send_tour_ends": {"kind": "event", "name": "Tour ends", "loop": false, "still": 1, "steps": [["p122", 0, 180], ["p123", 0, 700]], "settle": "state_send_done"},
      "event_send_send_stranded": {"kind": "event", "name": "Send stranded", "loop": false, "still": 4, "steps": [["p124", 0, 80], ["p125", 0, 80], ["p124", 0, 80], ["p125", 0, 80], ["p126", 0, 700]], "settle": "state_send_stranded"},
      "event_send_send_refused_nothing": {"kind": "event", "name": "Nothing to send", "loop": false, "still": 1, "steps": [["p127", 0, 180], ["p128", 0, 700]], "settle": "state_send_idle"},
      "event_send_reload_keeps_send": {"kind": "event", "name": "Reload kept it", "loop": false, "still": 3, "steps": [["p129", 0, 200], ["p130", 0, 120], ["p129", 0, 200], ["p129", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_agent_wait_started": {"kind": "event", "name": "Wait started", "loop": false, "still": 2, "steps": [["p131", 0, 160], ["p132", 0, 200], ["p132", 0, 700]], "settle": "state_agent_listening"},
      "event_agent_wait_stopped": {"kind": "event", "name": "Wait stopped", "loop": false, "still": 1, "steps": [["p133", 0, 180], ["p134", 0, 700]], "settle": "state_agent_not_listening"},
      "event_agent_wait_hands_on": {"kind": "event", "name": "Handed on", "loop": false, "still": 2, "steps": [["p135", 0, 200], ["p136", 0, 200], ["p137", 0, 700]], "settle": "state_agent_busy"},
      "event_agent_turn_ends": {"kind": "event", "name": "Turn ended", "loop": false, "still": 1, "steps": [["p138", 0, 180], ["p139", 0, 700]], "settle": "state_agent_not_listening"},
      "event_agent_session_ends": {"kind": "event", "name": "Session ends", "loop": false, "still": 4, "steps": [["p140", 0, 80], ["p141", 0, 80], ["p140", 0, 80], ["p141", 0, 80], ["p142", 0, 700]], "settle": "state_agent_session_gone"},
      "event_agent_session_returns": {"kind": "event", "name": "Session back", "loop": false, "still": 2, "steps": [["p143", 0, 160], ["p144", 0, 200], ["p144", 0, 700]], "settle": "state_agent_not_listening"},
      "event_agent_wait_sees_end": {"kind": "event", "name": "Saw the end", "loop": false, "still": 1, "steps": [["p145", 0, 180], ["p146", 0, 700]], "settle": "state_agent_ended"},
      "event_connection_stream_lost": {"kind": "event", "name": "Link dropped", "loop": false, "still": 4, "steps": [["p147", 0, 70], ["p147", 15, 70], ["p147", 345, 70], ["p147", 15, 70], ["p147", 0, 700]], "settle": "state_connection_reconnecting"},
      "event_connection_stream_back": {"kind": "event", "name": "Link back", "loop": false, "still": 2, "steps": [["p148", 0, 160], ["p149", 0, 200], ["p149", 0, 700]], "settle": "state_connection_connected"},
      "event_connection_service_stops": {"kind": "event", "name": "Service stops", "loop": false, "still": 1, "steps": [["p150", 0, 180], ["p151", 0, 700]], "settle": "state_connection_service_down"},
      "event_connection_service_respawns": {"kind": "event", "name": "Respawned", "loop": false, "still": 2, "steps": [["p152", 0, 160], ["p153", 0, 200], ["p153", 0, 700]], "settle": "state_connection_restarted"},
      "event_connection_restart_catches_up": {"kind": "event", "name": "Caught up", "loop": false, "still": 12, "steps": [["p154", 0, 40], ["p154", 30, 40], ["p154", 60, 40], ["p154", 90, 40], ["p154", 120, 40], ["p154", 150, 40], ["p154", 180, 40], ["p154", 210, 40], ["p154", 240, 40], ["p154", 270, 40], ["p154", 300, 40], ["p154", 330, 40], ["p154", 0, 700]], "settle": "state_connection_connected"},
      "event_connection_service_moves": {"kind": "event", "name": "Service moves", "loop": false, "still": 4, "steps": [["p155", 0, 150], ["p155", 45, 150], ["p155", 315, 150], ["p155", 30, 150], ["p155", 0, 700]], "settle": "state_connection_other_port"},
      "event_connection_port_taken": {"kind": "event", "name": "Address taken", "loop": false, "still": 4, "steps": [["p156", 0, 80], ["p157", 0, 80], ["p156", 0, 80], ["p157", 0, 80], ["p158", 0, 700]], "settle": "state_connection_wrong_project"},
      "event_connection_page_follows": {"kind": "event", "name": "Page follows", "loop": false, "still": 2, "steps": [["p159", 0, 200], ["p160", 0, 200], ["p161", 0, 700]], "settle": "state_connection_connected"},
      "event_connection_port_freed": {"kind": "event", "name": "Address free", "loop": false, "still": 1, "steps": [["p162", 0, 180], ["p163", 0, 700]], "settle": "state_connection_reconnecting"},
      "event_connection_service_back": {"kind": "event", "name": "Service back", "loop": false, "still": 2, "steps": [["p164", 0, 160], ["p165", 0, 200], ["p165", 0, 700]], "settle": "state_connection_connected"},
      "event_answer_answer_written": {"kind": "event", "name": "Answer written", "loop": false, "still": 1, "steps": [["p166", 45, 180], ["p167", 45, 700]], "settle": "state_answer_saved_waiting"},
      "event_answer_waiter_takes_answer": {"kind": "event", "name": "Answer taken up", "loop": false, "still": 2, "steps": [["p168", 0, 160], ["p169", 0, 200], ["p169", 0, 700]], "settle": "state_answer_taken"},
      "event_answer_agent_done_with_answer": {"kind": "event", "name": "Answer done", "loop": false, "still": 2, "steps": [["p170", 0, 160], ["p171", 0, 200], ["p171", 0, 700]], "settle": "state_answer_idle"},
      "event_answer_answer_ends_with_review": {"kind": "event", "name": "Answer dropped", "loop": false, "still": 1, "steps": [["p172", 270, 180], ["p173", 270, 700]], "settle": "state_answer_idle"},
      "event_page_note_typed": {"kind": "event", "name": "Note typed", "loop": false, "still": 1, "steps": [["p174", 0, 180], ["p175", 0, 700]], "settle": "state_page_writing"},
      "event_page_note_saved": {"kind": "event", "name": "Note saved", "loop": false, "still": 2, "steps": [["p176", 0, 160], ["p177", 0, 200], ["p177", 0, 700]], "settle": "state_page_idle"},
      "event_page_page_file_changed": {"kind": "event", "name": "File changed", "loop": false, "still": 4, "steps": [["p178", 0, 70], ["p178", 15, 70], ["p178", 345, 70], ["p178", 15, 70], ["p178", 0, 700]], "settle": "state_page_stale"},
      "event_page_reload_when_quiet": {"kind": "event", "name": "Reload starts", "loop": false, "still": 12, "steps": [["p179", 0, 40], ["p179", 30, 40], ["p179", 60, 40], ["p179", 90, 40], ["p179", 120, 40], ["p179", 150, 40], ["p179", 180, 40], ["p179", 210, 40], ["p179", 240, 40], ["p179", 270, 40], ["p179", 300, 40], ["p179", 330, 40], ["p179", 0, 700]], "settle": "state_page_reloading"},
      "event_page_reload_finished": {"kind": "event", "name": "Reload done", "loop": false, "still": 1, "steps": [["p180", 0, 180], ["p181", 0, 700]], "settle": "state_page_idle"},
      "event_page_rebuilt_replays": {"kind": "event", "name": "Drafts back", "loop": false, "still": 3, "steps": [["p182", 0, 200], ["p183", 0, 120], ["p182", 0, 200], ["p182", 0, 700]], "settle": "state_page_rebuilt"},
      "event_page_replay_done": {"kind": "event", "name": "Replay done", "loop": false, "still": 1, "steps": [["p184", 0, 180], ["p185", 0, 700]], "settle": "state_page_idle"},
      "event_page_newer_with_unsaved": {"kind": "event", "name": "Newer, unsaved", "loop": false, "still": 2, "steps": [["p186", 0, 200], ["p187", 0, 200], ["p188", 0, 700]], "settle": "state_page_offer_newer"},
      "event_tab_second_tab_opens": {"kind": "event", "name": "Second tab", "loop": false, "still": 3, "steps": [["p189", 0, 200], ["p190", 0, 120], ["p189", 0, 200], ["p189", 0, 700]], "settle": "state_tab_owner"},
      "event_tab_tab_loses_review": {"kind": "event", "name": "Tab loses it", "loop": false, "still": 1, "steps": [["p191", 0, 180], ["p192", 0, 700]], "settle": "state_tab_other_tab"},
      "event_tab_use_this_tab": {"kind": "event", "name": "Use this tab", "loop": false, "still": 2, "steps": [["p193", 0, 160], ["p194", 0, 200], ["p194", 0, 700]], "settle": "state_tab_owner"},
      "event_verdict_rival_answer_refused": {"kind": "event", "name": "Rival refused", "loop": false, "still": 4, "steps": [["p195", 0, 80], ["p196", 0, 80], ["p195", 0, 80], ["p196", 0, 80], ["p197", 0, 700]], "settle": "state_verdict_unanswered"},
      "event_verdict_approve_pressed": {"kind": "event", "name": "Approve", "loop": false, "still": 2, "steps": [["p198", 0, 160], ["p199", 0, 200], ["p199", 0, 700]], "settle": "state_verdict_approved"},
      "event_verdict_changes_pressed": {"kind": "event", "name": "Needs changes", "loop": false, "still": 1, "steps": [["p200", 0, 180], ["p201", 0, 700]], "settle": "state_verdict_changes"},
      "event_verdict_same_answer_again": {"kind": "event", "name": "Same answer", "loop": false, "still": 3, "steps": [["p202", 0, 200], ["p203", 0, 120], ["p202", 0, 200], ["p202", 0, 700]], "settle": "state_verdict_approved"},
      "event_verdict_finish_approves": {"kind": "event", "name": "Left approved", "loop": false, "still": 2, "steps": [["p204", 0, 160], ["p205", 0, 200], ["p205", 0, 700]], "settle": "state_verdict_approved"},
      "event_verdict_answer_refused_working": {"kind": "event", "name": "Answer waits", "loop": false, "still": 4, "steps": [["p206", 0, 80], ["p207", 0, 80], ["p206", 0, 80], ["p207", 0, 80], ["p208", 0, 700]], "settle": "state_verdict_unanswered"},
      "event_verdict_approve_refused_open_questions": {"kind": "event", "name": "Approve asks first", "loop": false, "still": 4, "steps": [["p209", 0, 80], ["p210", 0, 80], ["p209", 0, 80], ["p210", 0, 80], ["p211", 0, 700]], "settle": "state_verdict_unanswered"},
      "event_next_changes_pending": {"kind": "event", "name": "Changes wait", "loop": false, "still": 2, "steps": [["p212", 0, 200], ["p213", 0, 200], ["p214", 0, 700]], "settle": "state_next_preparing"},
      "event_next_next_exists": {"kind": "event", "name": "Next exists", "loop": false, "still": 2, "steps": [["p215", 0, 160], ["p216", 0, 200], ["p216", 0, 700]], "settle": "state_next_next_ready"},
      "event_next_last_changes_approved": {"kind": "event", "name": "No next needed", "loop": false, "still": 1, "steps": [["p217", 0, 180], ["p218", 0, 700]], "settle": "state_next_no_next"},
      "event_next_time_drops_next": {"kind": "event", "name": "Next dropped", "loop": false, "still": 1, "steps": [["p219", 0, 180], ["p220", 0, 700]], "settle": "state_next_no_next"},
      "event_next_cancel_drops_next": {"kind": "event", "name": "Withdrawn, no next", "loop": false, "still": 1, "steps": [["p221", 0, 180], ["p222", 0, 700]], "settle": "state_next_no_next"},
      "event_next_next_opened": {"kind": "event", "name": "Opened next", "loop": false, "still": 2, "steps": [["p223", 0, 160], ["p224", 0, 200], ["p224", 0, 700]], "settle": "state_next_no_next"}
    },
    "rest": "state_agent_listening"
  };
  // ART end

  const CSS = [
    ".cn-character{position:fixed;right:12px;bottom:12px;width:max-content;max-width:calc(100vw - 24px);display:flex;flex-direction:column;align-items:flex-end;gap:6px;pointer-events:none;font:13px/1.4 var(--font-interface,system-ui,sans-serif)}",
    ".cn-character[data-side=left]{align-items:flex-start}",
    ".cn-character [hidden]{display:none !important}",
    ".cn-character-art{display:block;flex:none;width:64px;height:64px;pointer-events:auto}",
    ".cn-character-message{box-sizing:border-box;max-width:15rem;padding:6px 10px;color:var(--cn-fg,#f1f4f8);background:var(--cn-bg2,#1b212a);border:1px solid var(--cn-line,#46546a);border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.35);cursor:pointer;pointer-events:auto;animation:cn-character-pop .25s ease-out}",
    ".cn-character-message:focus-visible{outline:2px solid var(--cn-accent,#82c4ff);outline-offset:2px}",
    "@keyframes cn-character-pop{from{transform:translateY(4px);opacity:0}to{transform:none;opacity:1}}",
    "@media (prefers-reduced-motion:reduce){.cn-character-message{animation:none}}",
  ].join("\n");

  const LOOKS = Object.freeze(Object.keys(ART.looks));
  const STATES = Object.freeze(LOOKS.filter((id) => ART.looks[id].kind === "state"));
  const EVENTS = Object.freeze(LOOKS.filter((id) => ART.looks[id].kind === "event"));
  const GRID = ART.grid;
  const PALETTE = ART.palette;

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

  const rowsOf = (indexes) => indexes.map((i) => ART.rows[i]);

  // The milliseconds an event's own steps take.
  function eventMs(id) {
    return ART.looks[id].steps.reduce((sum, step) => sum + step[2], 0);
  }

  function create(options) {
    if (!options || !options.doc || !options.root) throw new Error("create needs a doc and a root element");
    const doc = options.doc;
    const win = doc.defaultView || null;
    const clock = options.timer || {
      set: (fn, ms) => (win && win.setTimeout ? win.setTimeout(fn, ms) : setTimeout(fn, ms)),
      clear: (id) => (win && win.clearTimeout ? win.clearTimeout(id) : clearTimeout(id)),
    };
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
    let waiting = null;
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

    // A state's look moves for about this long after it is entered, then rests on its first
    // step, so a page nobody changes draws nothing.
    const LOOK_PLAY_MS = 6000;

    // The group that shows while `shownAt(step)` is true, with the animate that switches it on
    // and off at the step times; a group shown at every step is plain.
    function timed(group, steps, shownAt, once) {
      const values = steps.map((step) => (shownAt(step) ? 1 : 0));
      if (values.every((v) => v === 1)) return group;
      const total = steps.reduce((sum, step) => sum + step[2], 0);
      let at = 0;
      const times = steps.map((step) => {
        const start = at / total;
        at += step[2];
        return Number(start.toFixed(5));
      });
      group.setAttribute("opacity", String(values[0]));
      const attributes = {
        attributeName: "opacity",
        calcMode: "discrete",
        values: values.join(";"),
        keyTimes: times.join(";"),
        dur: `${total}ms`,
        repeatCount: once ? "1" : String(Math.max(1, Math.ceil(LOOK_PLAY_MS / total))),
      };
      if (once) attributes.fill = "freeze";
      group.appendChild(svg("animate", attributes));
      return group;
    }

    function figure(id) {
      const data = ART.looks[id];
      const once = data.kind === "event";
      const steps = data.steps;
      const picture = svg("svg", {
        class: "cn-character-art",
        viewBox: `0 0 ${GRID} ${GRID}`,
        "shape-rendering": "crispEdges",
        role: "img",
        "aria-label": `Compass character, ${data.name}`,
        focusable: "false",
        title: id,
      });
      const hover = svg("title");
      hover.textContent = id;
      picture.appendChild(hover);
      const body = svg("g", { stroke: "none" });
      const layer = (key) => {
        for (const poseId of new Set(steps.map((step) => step[0]))) {
          const group = svg("g", { "data-pose": poseId });
          pixels(group, rowsOf(ART.poses[poseId][key]));
          body.appendChild(timed(group, steps, (step) => step[0] === poseId, once));
        }
      };
      layer("under");
      const needle = svg("g", { "data-part": "needle", "data-heading": steps[0][1] });
      const seen = new Set();
      for (const [poseId, heading] of steps) {
        const disc = ART.poses[poseId].disc;
        const key = `${heading}@${disc[0]},${disc[1]}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const frame = svg("g", { "data-heading": heading });
        pixels(frame, ART.arrow[String(heading)], disc);
        needle.appendChild(timed(frame, steps, (step) => `${step[1]}@${ART.poses[step[0]].disc.join(",")}` === key, once));
      }
      body.appendChild(needle);
      layer("over");
      picture.appendChild(body);
      return { picture, total: eventMs(id) };
    }

    function holdStill(total, once) {
      if (!art || typeof art.pauseAnimations !== "function") return;
      if (reduced && reduced.matches) {
        if (typeof art.setCurrentTime === "function") art.setCurrentTime(once ? total / 1000 : 0);
        art.pauseAnimations();
      } else if (doc.hidden) art.pauseAnimations();
      else if (typeof art.unpauseAnimations === "function") art.unpauseAnimations();
    }

    // Holds or releases the running picture as the reader's motion setting or the tab's
    // visibility changes.
    function holdAgain() {
      const data = look ? ART.looks[look] : null;
      holdStill(data ? eventMs(look) : 0, !!data && data.kind === "event");
    }

    function draw(id) {
      const previous = art;
      look = id;
      const made = figure(id);
      art = made.picture;
      el.setAttribute("data-look", id);
      if (previous) {
        el.insertBefore(art, previous);
        el.removeChild(previous);
      } else {
        el.appendChild(art);
      }
      holdStill(made.total, ART.looks[id].kind === "event");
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

    function sayLook(id) {
      const line = typeof options.words === "function" ? options.words(id) : null;
      if (line) say(line);
    }

    function cancel() {
      if (waiting !== null) clock.clear(waiting);
      waiting = null;
    }

    function setState(id) {
      if (!STATES.includes(id)) return;
      cancel();
      if (id === look) return;
      draw(id);
      sayLook(id);
    }

    function playEvent(id, settleInto) {
      if (!EVENTS.includes(id)) return false;
      cancel();
      draw(id);
      sayLook(id);
      const settle = STATES.includes(settleInto) ? settleInto : ART.looks[id].settle;
      waiting = clock.set(() => {
        waiting = null;
        draw(settle);
      }, eventMs(id) + 100);
      return true;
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
    if (win && typeof win.matchMedia === "function") {
      reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
      onReducedChange = holdAgain;
      if (typeof reduced.addEventListener === "function") reduced.addEventListener("change", onReducedChange);
    }
    if (typeof doc.addEventListener === "function") doc.addEventListener("visibilitychange", holdAgain);
    draw(STATES.includes(options.look) ? options.look : ART.rest);
    options.root.appendChild(el);
    sayLook(look);

    function dispose() {
      cancel();
      if (typeof doc.removeEventListener === "function") doc.removeEventListener("visibilitychange", holdAgain);
      if (reduced && onReducedChange && typeof reduced.removeEventListener === "function") reduced.removeEventListener("change", onReducedChange);
      el.remove();
    }

    return { el, setState, playEvent, say, dismiss, dispose };
  }

  return { create, place, STATES, EVENTS, LOOKS };
});
