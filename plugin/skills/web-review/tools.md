# Ready tools

Details the web-review skill points to.

Pictures, images and motion come first on a card; words come last. Before you write text for a card, pick from this list in this order: a picture kind, a moving picture, an icon, then a control. Write sentences only for what none of them shows. A card shows its point as a picture or a motion first; the words explain it.

Each entry says what the human sees, when to use it and the one call or card line that makes it. A Python call runs with `compass code -c "..."`; list the API modules with `compass code --list`. Add a tool that is missing with `widget-example.md`.

## Picture kinds

A picture is an inline SVG in the card's `picture`. Draw the card's own content as shapes; a label is 1 to 3 words and a picture holds at least 3 shapes (`compass deck check` fails both rules). Give each SVG an `id`, `role="img"` and an `aria-label`.

| Content | Draw it as | Example below |
|---|---|---|
| Numbers | Bars, one per number, length by value | Bars |
| Steps | A flow: boxes joined by arrows, in order | Flow |
| Parts | A grid: one box per part | Grid |
| Options | Side by side, same size, same order of facts | Side by side |
| A plan's order | A Gantt chart: one bar per piece of work, placed on a time line; or the critical path as a flow | Gantt |
| A change | Before and after side by side, each labelled | Before and after |
| What the result should look like | A screenshot of the correct result with a label beside each part it names | What you should see |
| Events over time | A time line: a line with a mark and a label for each event, in order | Time line |
| A choice with two outcomes | A fork: one box, a yes path and a no path, each ending in its result | Fork |

Bars, 12 seconds before and 3 seconds after:

```svg
<svg id="pic-bars" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 100" role="img" aria-label="Before 12 seconds, after 3 seconds"><line x1="60" y1="8" x2="60" y2="92" stroke="#94a3b8" stroke-width="2"/><rect x="60" y="14" width="168" height="28" fill="#ef4444"/><rect x="60" y="56" width="42" height="28" fill="#22c55e"/><text x="8" y="33" font-size="13" fill="#e2e8f0">Before</text><text x="8" y="75" font-size="13" fill="#e2e8f0">After</text></svg>
```

Flow, three steps:

```svg
<svg id="pic-flow" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 80" role="img" aria-label="Write, check, send"><rect x="8" y="20" width="76" height="40" rx="6" fill="#1e293b" stroke="#82c4ff"/><rect x="112" y="20" width="76" height="40" rx="6" fill="#1e293b" stroke="#82c4ff"/><rect x="216" y="20" width="76" height="40" rx="6" fill="#1e293b" stroke="#82c4ff"/><line x1="84" y1="40" x2="112" y2="40" stroke="#94a3b8" stroke-width="2"/><line x1="188" y1="40" x2="216" y2="40" stroke="#94a3b8" stroke-width="2"/><text x="46" y="45" font-size="13" text-anchor="middle" fill="#e2e8f0">Write</text><text x="150" y="45" font-size="13" text-anchor="middle" fill="#e2e8f0">Check</text><text x="254" y="45" font-size="13" text-anchor="middle" fill="#e2e8f0">Send</text></svg>
```

Grid, four parts:

```svg
<svg id="pic-grid" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 120" role="img" aria-label="Four parts: pages, chat, terminal, editor"><rect x="8" y="8" width="96" height="48" rx="6" fill="#1e293b" stroke="#22c55e"/><rect x="116" y="8" width="96" height="48" rx="6" fill="#1e293b" stroke="#22c55e"/><rect x="8" y="64" width="96" height="48" rx="6" fill="#1e293b" stroke="#22c55e"/><rect x="116" y="64" width="96" height="48" rx="6" fill="#1e293b" stroke="#f59e0b"/><text x="56" y="37" font-size="13" text-anchor="middle" fill="#e2e8f0">Pages</text><text x="164" y="37" font-size="13" text-anchor="middle" fill="#e2e8f0">Chat</text><text x="56" y="93" font-size="13" text-anchor="middle" fill="#e2e8f0">Terminal</text><text x="164" y="93" font-size="13" text-anchor="middle" fill="#e2e8f0">Editor</text></svg>
```

Side by side, two options with the same facts:

```svg
<svg id="pic-sides" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 110" role="img" aria-label="Flat costs 2 days, nested costs 5 days"><rect x="8" y="8" width="108" height="94" rx="8" fill="#1e293b" stroke="#82c4ff"/><rect x="124" y="8" width="108" height="94" rx="8" fill="#1e293b" stroke="#82c4ff"/><rect x="24" y="60" width="76" height="20" fill="#22c55e"/><rect x="140" y="40" width="76" height="40" fill="#f59e0b"/><text x="62" y="30" font-size="14" text-anchor="middle" fill="#e2e8f0">Flat</text><text x="178" y="30" font-size="14" text-anchor="middle" fill="#e2e8f0">Nested</text></svg>
```

Gantt, three pieces of work on a time line:

```svg
<svg id="pic-gantt" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 280 110" role="img" aria-label="Design, build and test placed in time"><line x1="70" y1="96" x2="270" y2="96" stroke="#94a3b8" stroke-width="2"/><rect x="70" y="12" width="60" height="20" fill="#82c4ff"/><rect x="130" y="40" width="100" height="20" fill="#22c55e"/><rect x="210" y="68" width="60" height="20" fill="#f59e0b"/><text x="8" y="27" font-size="13" fill="#e2e8f0">Design</text><text x="8" y="55" font-size="13" fill="#e2e8f0">Build</text><text x="8" y="83" font-size="13" fill="#e2e8f0">Test</text></svg>
```

Name each piece of work by what it does; keep task numbers out of the picture.

Before and after side by side. `anim.before_after(before_svg, after_svg)` draws this from two small pictures and fades the after side in; the plain form:

```svg
<svg id="pic-change" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 120" role="img" aria-label="Before: three steps, after: one step"><rect x="8" y="24" width="124" height="88" rx="8" fill="none" stroke="#475569"/><rect x="168" y="24" width="124" height="88" rx="8" fill="none" stroke="#22c55e"/><line x1="138" y1="68" x2="162" y2="68" stroke="#94a3b8" stroke-width="2"/><rect x="24" y="36" width="92" height="16" fill="#ef4444"/><rect x="24" y="60" width="92" height="16" fill="#ef4444"/><rect x="24" y="84" width="92" height="16" fill="#ef4444"/><rect x="184" y="60" width="92" height="16" fill="#22c55e"/><text x="70" y="16" font-size="14" text-anchor="middle" fill="#e2e8f0">Before</text><text x="230" y="16" font-size="14" text-anchor="middle" fill="#e2e8f0">After</text></svg>
```

What you should see: a screenshot of the correct result (made as `screenshots.md` describes) as an `<image>` whose `href` names the PNG file beside the record (`card-format.md`, "Pictures and videos"), with a circle and a line at each part and a label of 1 to 3 words beside it. The picture below holds a one-pixel stand-in; put the screenshot's file name in its place and move each label to its part.

```svg
<svg id="pic-see" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 160" role="img" aria-label="Where to look on the page"><image x="8" y="8" width="180" height="144" preserveAspectRatio="none" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="/><rect x="8" y="8" width="180" height="144" fill="none" stroke="#475569"/><circle cx="60" cy="40" r="10" fill="none" stroke="#f59e0b" stroke-width="2"/><line x1="70" y1="40" x2="200" y2="40" stroke="#f59e0b" stroke-width="2"/><circle cx="120" cy="110" r="10" fill="none" stroke="#22c55e" stroke-width="2"/><line x1="130" y1="110" x2="200" y2="110" stroke="#22c55e" stroke-width="2"/><text x="206" y="44" font-size="13" fill="#e2e8f0">Light on top</text><text x="206" y="114" font-size="13" fill="#e2e8f0">Your note</text></svg>
```

Time line, three events in order:

```svg
<svg id="pic-timeline" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 90" role="img" aria-label="Asked, built, checked in order"><line x1="20" y1="40" x2="280" y2="40" stroke="#94a3b8" stroke-width="2"/><circle cx="40" cy="40" r="8" fill="#82c4ff"/><circle cx="150" cy="40" r="8" fill="#22c55e"/><circle cx="260" cy="40" r="8" fill="#f59e0b"/><text x="40" y="70" font-size="13" text-anchor="middle" fill="#e2e8f0">Asked</text><text x="150" y="70" font-size="13" text-anchor="middle" fill="#e2e8f0">Built</text><text x="260" y="70" font-size="13" text-anchor="middle" fill="#e2e8f0">Checked</text><text x="40" y="22" font-size="12" text-anchor="middle" fill="#94a3b8">Monday</text><text x="260" y="22" font-size="12" text-anchor="middle" fill="#94a3b8">Friday</text></svg>
```

Fork, one question with a yes path and a no path:

```svg
<svg id="pic-fork" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 130" role="img" aria-label="If the page is ready, send it; if not, fix it"><rect x="100" y="8" width="100" height="36" rx="6" fill="#1e293b" stroke="#82c4ff"/><line x1="130" y1="44" x2="60" y2="84" stroke="#22c55e" stroke-width="2"/><line x1="170" y1="44" x2="240" y2="84" stroke="#ef4444" stroke-width="2"/><rect x="8" y="84" width="104" height="36" rx="6" fill="#1e293b" stroke="#22c55e"/><rect x="188" y="84" width="104" height="36" rx="6" fill="#1e293b" stroke="#ef4444"/><text x="150" y="31" font-size="13" text-anchor="middle" fill="#e2e8f0">Page ready?</text><text x="84" y="62" font-size="12" text-anchor="middle" fill="#22c55e">Yes</text><text x="216" y="62" font-size="12" text-anchor="middle" fill="#ef4444">No</text><text x="60" y="107" font-size="13" text-anchor="middle" fill="#e2e8f0">Send it</text><text x="240" y="107" font-size="13" text-anchor="middle" fill="#e2e8f0">Fix it</text></svg>
```

## Motion

`compassapi.anim` returns plain CSS and SVG as strings. Every motion stops under the reader's `prefers-reduced-motion` setting and shows its final state. The last four rows each return one `<svg>` that a card takes as its picture: labels of at most 3 words, 3 or more drawn shapes, no script. Use motion only to show state, never as decoration. More about each function: `animations.md`.

| Tool | The human sees | Use it when | Call |
|---|---|---|---|
| Working band | A light sweeping along the top edge of the page | Compass works and the page stays open | `anim.working_band()` returns `(html, css)` |
| Card entry | A card sliding in from the left, once | A card appears after load, such as a changed card of the next round | `anim.card_enter('article.card')` returns `css` |
| Compass working | The figure's needle turning a full circle | A task is running | `anim.character('working')` returns `svg` |
| Compass done | The figure hopping and smiling, a sparkle twinkling | A result is ready | `anim.character('done')` returns `svg` |
| Compass waiting | An arm waving, the needle swinging, an exclamation mark blinking | Compass waits on the reader | `anim.character('waiting')` returns `svg` |
| Steps lighting up | Boxes joined by arrows that light one after another and stay lit | A process of 2 to 6 steps in order | `anim.flow_steps(['Write', 'Check', 'Send'])` returns `svg` |
| Before and after | The before picture, then the after picture fading in beside it, each labelled | A change the reader should see, from two small pictures | `anim.before_after(before_svg, after_svg)` returns `svg` |
| Bars growing | Bars that grow to their values, each value shown at the end | 2 to 8 numbers to compare | `anim.bars_grow([12, 3], ['Before', 'After'])` returns `svg` |
| Step through | Small pieces shown one at a time, with Next and Back buttons the reader clicks | An idea of 2 to 6 small parts, taken at the reader's pace | `anim.step_through(['Ask', 'Build', 'Check'])` returns `svg` |

Example, which prints the band, one figure and the CSS for the band and the card entry:

```
compass code -c "from compassapi import anim; band, band_css = anim.working_band(); print(band); print(anim.character('done', size=48)); print(band_css + anim.card_enter('article.card'))"
```

Example, which prints the steps lighting up, and a before and after made from two steps pictures:

```
compass code -c "from compassapi import anim; print(anim.flow_steps(['Write', 'Check', 'Send'])); print(anim.before_after(anim.flow_steps(['Ask', 'Wait']), anim.flow_steps(['Ask', 'Build', 'Check'])))"
```

Paste a printed `<svg>` as the card's `picture`. `step_through` shows its first piece at the start; clicking Next or Back swaps the pieces inside the picture, with no change of address and no scroll.

## Icons

An icon is a drawn symbol of the shipped set with a word beside it; the word carries the meaning. List the set, one meaning per line with its word and file: `compass icons list`. Meanings with an icon include review, waiting on you, approved, needs changes, note, done, current, ready, passed, warning, failed and info.

Example, the warning icon as an inline SVG at 20 pixels:

```
compass code -c "import iconlib; print(iconlib.inline('warning', 20))"
```

Place the printed SVG next to the word "warning" in a card's text or picture.

## Widgets

The review layer draws a widget for each saved answer. Built-in types are in `plugin/obsidian/compass-review/widgets/index.js`. You never draw one by hand: a card line makes it.

| Widget | The human sees | Made by |
|---|---|---|
| `answer` | One-word choices and a text field under a question | A card with part `question`; `choices` sets the words (default Yes, No, Not sure) and `recommended` names the one to go with |
| `choice` | A pick between pictures, texts or videos, and a text field | A card with `options` |
| `waiting` | Right, Wrong, Not sure and a text field beside a "Waiting on you" point | `[guess: the words]` in the text of a card with `"ask_guesses": "yes"` |
| `note` | A note box with its kind | The human, on any area of the page |
| `mark` | A Good or Bad mark | The human, on any area of the page |
| `verdict` | Approve and Needs changes, and a note | The review bar, on every document |
| `done` | The Finish review control | The review bar, once you report done |

Example, a question card with its own words and one recommended:

```json
{"id": "c-layout", "part": "question", "headline": "Which layout should the page use?",
 "picture": "<svg>...</svg>", "text": ["Both fit the record."],
 "choices": ["Flat", "Nested", "Neither"], "recommended": "Flat",
 "sources": [], "lines": "10-14"}
```

A pick between pictures puts the options on the card in place of `choices`: `"options": [{"id": "flat", "kind": "picture", "src": "flat.png", "label": "Flat"}, {"id": "keep", "kind": "text", "text": "Keep it"}]`. The card format: `card-format.md`.

## Reporting done after an answer

Once a wait prints an answer, the bar and the character say "Compass took your answer and is acting on it" until a done status follows. After you act on the answer, or when there is nothing to do for it, run `compass review --progress <id> done "<what you did>"`. It works on a review with no notes file once any document is answered.
