---
title: "A Project's Conventions Grow With the Work: Research Axes"
type: research
status: draft
confidence: low
area: learning
tags: [conventions, review, learning, decisions]
depends_on: ["[[SPEC-038-project-conventions-grow-with-the-work]]", "[[RESEARCH-paper-kpis-baseline]]"]
summary: "the seven questions research answers before a plan for keeping a project's conventions in one place that grows with the human and the agents, and where each answer is sought"
created: 2026-12-05
updated: 2026-12-05
author: "orchestrator"
---

# A Project's Conventions Grow With the Work: Research Axes

```mermaid
flowchart LR
  S["Need: conventions in one place,<br/>growing, checked"] --> A1["1 What a convention is"]
  S --> A2["2 How others hold them"]
  S --> A3["3 Starting from existing code"]
  S --> A4["4 How they grow"]
  S --> A5["5 Checking work against them"]
  S --> A6["6 Cheap to load"]
  S --> A7["7 Measuring the change"]
  A1 & A2 & A3 & A4 & A5 & A6 & A7 --> R["Consolidated review, then a plan"]
```

> [!question] You decide
> Run research on these seven questions? Add your own under "Your questions"; they lead the list.

## Your questions

-

## Axes

1. **What a convention is.** How a standing rule of a project differs from a decision record, a lesson and a pipeline rule, so each piece of knowledge has one home. Sought in: Compass's own decision records, lessons and rules, writing on architecture decision records and team style guides.
2. **How other tools hold them.** How coding agents and teams keep project conventions today (agent instruction files, editor and linter settings, style guides) and what goes wrong with each. Sought in: the tools' documentation, studies of agent instruction files in public repositories.
3. **Starting from the code already there.** How a project's existing conventions are learned from its code and history without asking the human to write them down. Sought in: papers on learning naming and style conventions from code, in the knowledge home.
4. **How they grow.** When a human correction, a review finding or a repeated fix becomes a convention, how one is refined or retired, and how this happens without questions the human did not need to answer. Sought in: how Compass captures lessons and ideas, papers on agent memory and on agents over-asking.
5. **Checking work against them.** Which conventions a tool can check mechanically and which need a reviewer's judgment, and how reviews cite the convention they apply. Sought in: the paper on agent pull requests that needed changes, code-review papers, linter practice.
6. **Cheap to load.** How only the conventions that matter to the files a task touches reach the agent, within Compass's limits on what loads every session. Sought in: Compass's hot-path limits and path-scoped rules, papers on long prompts and lost-in-the-middle.
7. **Measuring the change.** How the agent pull-request paper measured follow-up changes for style, structure and docs, and how the same count runs on Compass's builds before and after. Sought in: that paper, the git histories of the pilot projects.

## Grading

- [x] Researchers grade each finding's evidence (GRADE-style certainty: high, moderate, low), because some axes rest on published studies and others on local history. Untick to refuse grading; research still runs.
