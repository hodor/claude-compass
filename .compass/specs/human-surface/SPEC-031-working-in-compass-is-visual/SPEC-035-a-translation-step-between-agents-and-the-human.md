---
title: "A Translation Step Between Agents and the Human"
type: spec
status: draft
confidence: low
area: methodology
tags: [human-surface, documents, communication, tokens, jargon, review]
summary: "agents save and talk to each other in the most efficient form, and everything that reaches the human passes a translation step, so he never gets a list of planned tasks and numbers"
created: 2026-11-28
updated: 2026-11-28
---

# A Translation Step Between Agents and the Human

```mermaid
flowchart LR
  A["Agents save things and<br/>talk to each other<br/>in the most efficient way"] --> T["Translation step"]
  T --> H["The human reads plain,<br/>clear documents and messages"]
```

> [!IMPORTANT]
> You decide: approve this spec? Approving makes the problem and the outcome below binding for the research and the plan that follow.

## Problem

When the agent is using Compass and communicating with the human, it comes back to the human with a weird list of planned tasks and numbers and stuff like that. [guess: the same documents and messages serve agents and the human, so one of them reads a form written for the other.]

## Desired Outcome

"I think we need a layer of documents made for AI and a layer of documents made for humans and a translator between."

- **O-01:** Whenever the agent is using Compass and communicating with the human, there's a translation step there, so that it doesn't come back to the human with a weird list of planned tasks and numbers and stuff like that.
- **O-02:** The agent saves things and talks to each other or internally in the most efficient way possible.
- **O-03:** [guess: measured by how often a message or document that reaches the human carries a task id, a decision number or a coined term without its plain words, with zero as the bar.]

Related: [[SPEC-031-working-in-compass-is-visual|Working in Compass Is Visual (SPEC-031)]], [[SPEC-029-questions-to-the-human-are-clear-and-visual|Questions to the Human Are Clear and Visual (SPEC-029)]].
