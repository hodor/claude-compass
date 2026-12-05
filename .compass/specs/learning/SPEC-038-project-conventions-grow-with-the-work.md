---
title: "A Project's Conventions Grow With the Work"
type: spec
status: draft
confidence: low
area: learning
tags: [conventions, review, learning, decisions]
ideas: ["[[IDEA-003-we-need-this-and-a]]"]
summary: "Compass has no place for a project's conventions; they should live in one place that grows organically with the human and the agents, and the agents' work is checked against them"
created: 2026-12-05
updated: 2026-12-05
depends_on: ["[[RESEARCH-paper-kpis-baseline]]"]
---

# A Project's Conventions Grow With the Work

```mermaid
flowchart LR
  P["Problem: no place for a project's<br/>conventions, so reviews cannot check them"] --> O["Outcome: conventions live in one place,<br/>grow with the work, and every change<br/>is checked against them"]
```

> [!question] You decide
> Is this the need?

## Problem

In your words: "we need this! and a way to setup the conventions of a project, we don't have this now!"

A project's conventions (how it names things, structures code, writes docs) live nowhere in Compass. The builder's style review checks general style, never the project's own. When agent-written pull requests on GitHub needed changes before merging, most of the changes asked for were about style, refactoring and missing docs ([[RESEARCH-paper-kpis-baseline]], section 9), the kind of rule a project's conventions hold.

## Desired Outcome

A project's conventions are kept in one place. "it's like an ADR but a bit different. should grow organically and dynamically with the human + ai agents." [guess: an architecture decision record (ADR) records one decision at one moment; a convention is a standing rule that is added to, refined and retired as the work shows what the project needs.] The agents' work is checked against them.

KPI: [guess: fewer follow-up commits that fix style, structure or docs after a task is done, on the same tasks before and after.]

## Constraints

- [guess: setting up and keeping conventions takes little of the human's time.]
