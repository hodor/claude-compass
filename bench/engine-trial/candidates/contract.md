The page holds one card. Its picture area is an empty box, the element `COMPASS_MOUNT`
(a `div` with id `compass-motion-root`, 960 by 540 CSS pixels, dark: background #11151c).
Draw the animation inside it. The reader sees the card's story as an animation of the steps
listed below, each step about one second, in order, ending on the last step and staying there.

Look: background #11151c, text #e8edf5, accent #5ec8ff, change #ffb454, good #6bd49b, muted
#8a96a8. Text at least 22 px. Give every element that moves or carries words an `id` that starts
with `m-`, so a note can stay on it.

Your script runs as a classic script (no module, no import, no fetch, no network) after the
engine's own script, once the page has loaded. When the animation is ready, call
`CompassMotion.register({ play, pause, replay, end })` exactly once:

- `play()` starts the animation, or continues it from where `pause()` stopped it;
- `pause()` freezes it at the current moment;
- `replay()` goes back to the first step and plays it;
- `end()` shows the last step with no motion, and stays there (the page calls it when the reader
  asked for reduced motion).

Before the first `play()`, the first step is drawn and still. The page adds the Play, Pause and
Replay buttons; draw none.
