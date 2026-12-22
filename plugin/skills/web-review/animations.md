# Animations

Details the web-review skill points to.

- Take motion for a review page from `compassapi.anim`. It returns plain CSS and SMIL as strings: no library, nothing fetched.
- Every animation stops under the reader's `prefers-reduced-motion` setting. The returned CSS holds the rule; add nothing.
- Use motion only to show state or a change: Compass is working, a result is ready, Compass waits on the reader, steps in order, a before and an after. Never use it as decoration.

| Function | Returns | Use it when |
|---|---|---|
| `anim.working_band(accent="#82c4ff")` | `(html, css)` | Compass is working and the page is still open. A light sweeps along the top edge. Put `html` first in `<body>`, `css` in a `<style>`. Pass `accent=None` to take the page's own `--cn-accent`. |
| `anim.card_enter(css_selector)` | `css` | A card or panel appears after the page loads, for example the next round's changed cards. It slides in from the left in 0.8 seconds, once. |
| `anim.character(look, size=64)` | `svg` | One figure, Pixel Buddy with a compass disc on its belly, says the state: `"working"` (the needle turns), `"done"` (a hop, a smile and a sparkle), `"waiting"` (an arm waves, the needle swings and an exclamation mark blinks). The SVG carries its own `<style>`. An unknown look raises ValueError. |
| `anim.flow_steps(labels)` | `svg` | A process of 2 to 6 steps in order. Boxes and arrows light one after another, 0.8 seconds apart, and stay lit. Labels are at most 3 words. |
| `anim.before_after(before_svg, after_svg, labels=("Before", "After"))` | `svg` | A change. Two small `<svg>` strings side by side, each labelled; the after side fades in 1.2 seconds after the before side. |
| `anim.bars_grow(values, labels)` | `svg` | 2 to 8 numbers to compare. Bars grow from the left to their share of the longest, and each value appears at the end. |
| `anim.step_through(parts)` | `svg` | An idea of 2 to 6 small parts. Each part is a label, or a `(label, svg)` pair. One part shows at a time; Back and Next are buttons inside the picture and a click runs SMIL `<set>` elements that swap the parts. No script, no change of address, no scroll. Under reduced motion every part shows in a column. |

- The four last functions return one standalone `<svg>` with an id, `role="img"`, an `aria-label` and its own `<style>`, so a card takes it as its picture and `compass deck check` accepts it (3 or more drawn shapes, labels of at most 3 words). Give each a different set of inputs on one page; the id comes from the inputs.
- Each one shows its finished state from the first moment under `prefers-reduced-motion`: steps lit, both sides of the change shown, bars full, every piece in a column, each with its counter. A label that is empty, over 3 words or holds a control character raises ValueError; the pieces and numbers are checked the same way.
- The band comes from the file the review layer ships (`plugin/obsidian/compass-review/notes.js`) and the character's three looks from `plugin/cli/compassapi/character_looks.json`, which the character exporter writes from the same drawing as the layer's character, so a page and the layer move the same way.

Example: a page head with the band, a card that slides in and the done character.

```
compass code -c "from compassapi import anim; band, band_css = anim.working_band(); css = band_css + anim.card_enter('article.card'); print(band); print(anim.character('done', size=48)); print(css)"
```

Paste the printed band and SVG into the page body and the printed CSS into a `<style>`. List the API modules with `compass code --list`.
