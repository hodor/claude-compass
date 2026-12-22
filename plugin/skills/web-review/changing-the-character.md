# Changing the character

The character on a review page shows the look and says the words of the state the page is in, and plays the look of an event once when it happens. Hover over the character: its title is the look id, such as `state_send_working` (a state, which loops) or `event_send_send_failed` (an event, which plays once and then settles into a state). That id names the thing to change. Run these commands in the Compass repository.

- **Words.** Open `plugin/obsidian/compass-review/machine.js` and search for `"look": "<look id>"`. On that line, edit `"message"`. Keep it plain ASCII, with no dash, at most 80 characters and different from every other message. No command is needed. Reload the page to see it.
- **Look.** Open `bench/compass-character/draw.py` and find the one entry for the id: `state_look("<part>.<state>", ...)` or `event_look("<part>.<event>", ...)`. The key is the id without its `state_` or `event_` prefix and with the first underscore turned into a dot, so `state_send_working` is `state_look("send.working", ...)`. The entry is a name, a recipe and a move:
  - The recipe is `eyes mouth arms rim mark` and then optional `tone=`, `lift=`, `lean=` and `h=` (the arrow's heading in degrees). A mark may carry a corner as `mark@tl`, `@tc` or `@tr`.
  - Each word comes from a table in `draw.py`: `EYES`, `MOUTHS`, `ARMS`, `RIMS`, `MARKS` and `TONES`.
  - The move is one of `STATE_MOVES` for a state and `EVENT_MOVES` for an event.
- **Export.** After a look change run `python bench/compass-character/export_character.py`. It writes `plugin/obsidian/compass-review/character.js` and `plugin/cli/compassapi/character_looks.json`. `python bench/compass-character/export_character.py --check` exits 1 and names each file that no longer matches `draw.py` and `machine.js`. Run `python bench/compass-character/export_character.py --out <file>` to write a copy of `character.js` for a look-only test.
- **Check.** Run `python -m pytest bench/compass-character/tests -q` and `node --test plugin/obsidian/tests/*.js`. They refuse two looks that are equal and two states that share words.
- Use `plugin/skills/web-review/glossary.md` for what each name looks like.
