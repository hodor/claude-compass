---
name: report-bug
description: "Record a Compass bug: a CLI error, a validate false positive, a skill doing the wrong thing."
version: 1.0.0
allowed-tools: [Bash]
argument-hint: "<description of the bug>"
when_to_use: "Use when Compass itself misbehaves in any project. The CLI records its own crashes. Triggers: 'report a compass bug', 'compass is broken'."
---

# /compass:report-bug - Record a Compass bug

```bash
compass capture-bug "<what you ran, what you expected, what happened>" --command <command-or-skill>
```

Stop there, unless the reply offers a public GitHub issue and the user has asked for one. Then:

1. Run `compass file-bugs`, the dry run.
2. Show the user every text it would post.
3. Run `compass file-bugs --apply` once the user agrees to those texts.
