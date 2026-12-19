# Animations

Details the web-review skill points to.

- Take motion for a review page from `compassapi.anim`. It returns plain CSS and SMIL as strings: no library, nothing fetched.
- Every animation stops under the reader's `prefers-reduced-motion` setting. The returned CSS holds the rule; add nothing.
- Use motion only to show state: Compass is working, a result is ready, Compass waits on the reader. Never use it as decoration.

| Function | Returns | Use it when |
|---|---|---|
| `anim.working_band(accent="#82c4ff")` | `(html, css)` | Compass is working and the page is still open. A light sweeps along the top edge. Put `html` first in `<body>`, `css` in a `<style>`. Pass `accent=None` to take the page's own `--cn-accent`. |
| `anim.card_enter(css_selector)` | `css` | A card or panel appears after the page loads, for example the next round's changed cards. It slides in from the left in 0.8 seconds, once. |
| `anim.character(look, size=64)` | `svg` | One figure says the state: `"working"` (the needle turns), `"done"` (smile and sparkle), `"waiting"` (the needle swings and an exclamation mark blinks). The SVG carries its own `<style>`. An unknown look raises ValueError. |

- The band and the character come from the files the review layer ships (`plugin/obsidian/compass-review/notes.js` and `character.js`), so a page and the layer move the same way.

Example: a page head with the band, a card that slides in and the done character.

```
compass code -c "from compassapi import anim; band, band_css = anim.working_band(); css = band_css + anim.card_enter('article.card'); print(band); print(anim.character('done', size=48)); print(css)"
```

Paste the printed band and SVG into the page body and the printed CSS into a `<style>`. List the API modules with `compass code --list`.
