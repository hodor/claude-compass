# Grow project conventions

Capture standing rules about the project's own artifacts after the lesson candidates.
Never ask the human a question in this step.

## 1. Match the whole store

- Send lesson-shaped findings to `lesson-write` only.
- Send convention-shaped findings to this step only.
- Read every entry in `.compass/conventions/`, including draft and retired entries.
- Read prior extraction logs in `.compass/tmp/extraction-log-*.md` and `.compass/archive/logs/` by subject.
- Route contradictory evidence to the retirement check in step 5.
- Log a draft or retired match with its id and status, write nothing and create no duplicate.
- Judge each remaining correction or review finding as recurrence, refinement or new.
- Choose recurrence when an active entry states the same rule.
- Choose refinement when the finding generalizes an active rule or adds a condition.
- Choose new only when no entry states the rule.
- Never edit the rule text or retire an escalated entry on your own.
- Log a proposed change to an escalated entry for the human to resolve.

## 2. Record recurrence

- Run `compass conventions seen CONV-NNN` for an exact repeat of an active rule.
- Count a successful date addition as `seen`.
- Keep today's date once when the command runs twice on the same day.
- Treat the command's `nothing changed` output as zero changes.
- Count the third distinct date as `escalated` when the command prints `escalated: CONV-NNN`.
- Relay that line to the human through the caller once.
- Keep recording exact repeats after escalation.
- Report no new escalation for a fourth date.

## 3. Refine in place

- Edit the matched rule in place under its existing file and id.
- Keep the rule text above `Evidence:` within 6 lines.
- Compress a longer rule into a short checkable statement.
- Move every displaced line verbatim under `## Record (preserved)` below the evidence.
- Preserve the existing evidence and record.
- Append the new evidence below `Evidence:`.
- Set `updated` to today's date.
- Run `compass conventions show CONV-NNN` to validate the edit.
- Fix validation errors before counting the entry as `refined`.

## 4. Promote a new rule

- Count a review finding with evidence as one sighting.
- Log a lone sighting without writing an entry.
- Write its date, rule, paths and evidence in the extraction log.
- Promote only on a second dated sighting on a different date.
- Read the first sighting from a prior extraction log.
- Use today's pass as the second sighting when it finds the rule again.
- Pipe the rule body into `compass conventions add --title TITLE --summary SUMMARY --paths GLOBS --tier TIER --area AREA --evidence EVIDENCE --seen YYYY-MM-DD`.
- Pass one or more globs separated by commas to `--paths`.
- Repeat `--seen YYYY-MM-DD` for each earlier sighting date.
- Allow today's date to be added automatically.
- Keep dates sorted and unique through the command.
- Include evidence for both sightings in `--evidence`.
- Count the returned active entry as `added`.

## 5. Retire a contradicted rule

- Retire only an active entry whose rule the evidence contradicts.
- Keep an escalated entry for the human to resolve.
- Run `compass conventions retire CONV-NNN --reason "<contradiction and evidence>"`.
- Keep the file, id, body and sightings.
- Count a successful retirement as `retired`.
- Run `compass sync` after an addition, refinement or retirement to refresh the index.

## 6. Record the outcome

- Log each candidate's date, source, rule, paths, evidence, matched id and outcome.
- Record a lone sighting as `convention sighting: <date> | <rule> | paths=<globs> | evidence=<source>`.
- Record lesson and convention outcomes in the same extraction log.
- Include `conventions=<added>/<seen>/<refined>/<retired>/<escalated>` in the report line.
- Count a failed command under `errors`.
- Keep failed commands out of the convention counts.
