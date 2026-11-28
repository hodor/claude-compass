---
title: A background codex exec needs stdin closed
type: lesson
status: active
category: process
area: workflow
tags: [codex, stdin, background, headless, hang]
created: 2026-11-28
updated: 2026-11-28
score: 5
summary: "codex exec run in the background hangs on 'Reading additional input from stdin' unless stdin is closed with < /dev/null"
source: extract-lessons:OPP-20261128T214834443793Z
seen: []
---

`codex exec` launched as a background job waits on stdin and never starts the task.
It prints "Reading additional input from stdin" and hangs until the job times out.
Close stdin at launch: `codex exec ... < /dev/null`.
