# Report fields and close the opportunity

## Run the pass in a subagent

- Run evidence reading and candidate judgment in a spawned subagent.
- Keep the durable record in the extraction log and capture-log row.
- Return step 9's `extracted:` line to the caller.
- Append each new `escalated: CONV-NNN` line once.
- Relay those lines to the human without candidate narration.

## Count lesson outcomes

- Set `created` = lessons written through lesson-write branch 4c.
- Set `recurrence` = lessons score-bumped through branch 4a, including escalations.
- Set `refined` = lessons edited through branch 4b outside the contradiction check.
- Set `revised` = lessons edited through the contradiction check's revise branch.
- Set `archived` = lessons retired through the contradiction check's archive branch.
- Set `rejected` = candidates rejected by the anti-list or prior-pass check.
- Set `errors` = candidates that returned validation or command errors.

## Count convention outcomes

Use `conventions=<added>/<seen>/<refined>/<retired>/<escalated>` in that order.

- Set `added` = new active conventions written after two dated sightings.
- Set `seen` = existing conventions with a date added by `compass conventions seen`.
- Set `refined` = existing convention rules edited in place.
- Set `retired` = conventions retired with contradictory evidence and a reason.
- Set `escalated` = conventions whose third distinct date newly set the escalation flag.
- Count a new escalation under both `seen` and `escalated`.
- Count a same-day repeat as zero changes.
- Log a lone sighting with zero convention counts.
- Keep lesson counts and convention counts separate.

## Close the opportunity

Run this command after writing the extraction log and any phase marker:

```bash
python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" capture-close <opp-id> --outcome fired \
  --candidates <N> --written <C+F+V> --recurrence <U> --rejected <R> \
  --revised <V> --archived <A> --errors <E>
```

- Count all considered candidates in `--candidates`.
- Set `--written` to the sum of lesson `created`, `refined` and `revised`.
- Keep lesson retirements out of `--written`.
- Keep the convention counts in the extraction log and report line.
- Pass only the supported count flags shown above to `capture-close`.
- Omit a count flag when its value is zero and no candidate of that kind was considered.
- Pass an explicit zero when candidates of that kind produced no change.
- Write step 8's `.processed` marker before closing a phase opportunity.
- Close signal and interval opportunities without a phase marker.
