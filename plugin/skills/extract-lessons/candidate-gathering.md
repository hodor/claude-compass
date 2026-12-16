# Gather candidate findings

Read the evidence for each fired trigger in `triggers.md`.

- Scan a looping task's build report for unexpected findings when fix-loop >=2 fires.
- Read validator Deviation (problem) entries from the phase report or named subagent capture.
- Read Root Cause and Remediation from the debug report or named subagent capture.
- Compare Found and Expected in a build report carrying STOP-and-report.
- Read the revision rationale when a plan revision fires.
- Read open work and surprising findings from a named handoff.
- Extract one candidate per distinct finding in an agent note.
- State the implied rule when an agent note names only the incident.
- Read every evidence file when an interval trigger fires.
- Keep an interval finding only when it independently justifies a lesson or convention.
- Gather recurring corrections and review findings with evidence from those sources.
- Apply step 5's filter for the candidate's store.

## Draft each payload

- State one rule and its reason per candidate.
- Write a summary of at most 120 characters.
- Write a lesson body of at most 5 lines.
- Write a convention rule of at most 6 lines above `Evidence:`.
- Choose a lesson category from `process` or `domain`.
- Read the area from the parent plan when the evidence names one.
- Use the active plan or spec's area when no parent plan is named.
- Extract tags from the task and finding.
- Record the sighting date and evidence source.
- Classify a standing rule about the project's own artifacts as a convention.
- Record its path globs and its `mechanical` or `judgment` tier.
- Route each candidate to one store in step 6.
