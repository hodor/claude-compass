---
title: "platform"
type: domain
status: active
tags: [domain, lessons, windows, platform]
summary: "host and OS quirks - line endings, shells, Windows"
created: 2026-08-30
updated: 2026-08-30
sizing_id: sz-2026-08-30-24
---

# platform

## Scope

Class here: host and OS quirks - line endings, shells, Windows

## Lessons

- [[lessons/platform/LESSON-codex-exec-background-needs-closed-stdin|LESSON-codex-exec-background-needs-closed-stdin]] - codex exec run in the background hangs on 'Reading additional input from stdin' unless stdin is closed with < /dev/null
- [[lessons/platform/LESSON-load-deferred-ask-tool-before-asking|LESSON-load-deferred-ask-tool-before-asking]] - AskUserQuestion can be a deferred tool in Claude Code; load it with ToolSearch before a gate question or the question silently degrades to plain text
- [[lessons/platform/LESSON-windows-heredoc-backslash-escapes|LESSON-windows-heredoc-backslash-escapes]] - Git Bash heredocs on Windows collapse backslash escapes; scratchpad script files carry code patches instead
