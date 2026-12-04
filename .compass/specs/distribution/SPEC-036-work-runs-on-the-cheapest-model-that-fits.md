---
title: "Agent Work Runs on the Cheapest Model That Fits It"
type: spec
status: draft
confidence: medium
area: methodology
tags: [model-policy, cost, routing, deepseek, kimi, codex, hosts, agents]
created: 2026-12-04
updated: 2026-12-04
depends_on: ["[[SPEC-008-central-model-resolution-table]]", "[[SPEC-006-multi-host-agent-cli-support]]"]
summary: "Compass agents' work runs on the cheapest model family that fits each task (DeepSeek, then Kimi, then ChatGPT, Claude last), chosen by the task's difficulty (draft)"
---

# Agent Work Runs on the Cheapest Model That Fits It

```mermaid
flowchart LR
  T["A task: build, test,<br/>review, research"] --> J{"How hard is it?"}
  J -->|most work| D["DeepSeek<br/>(cheapest)"]
  J -->|split-off work,<br/>second opinion| K["Kimi"]
  J -->|what both could not do| C["ChatGPT"]
  J -->|nothing else can| CL["Claude"]
```

> [!IMPORTANT] You decide
> Approve this need, or say what to change. One guess is marked inline: whether a Claude-only machine is in scope.

## Problem

Every Compass agent (builder, tester, validator, researcher, reviewer, planner) runs as a Claude subagent, so all pipeline work is paid from the Claude quota, the most expensive budget the human has. DeepSeek, Kimi and ChatGPT are installed and work headless on his machine, and DeepSeek costs the least, yet Compass sends them nothing unless the orchestrating session decides by hand. In Roger's words: "make the compass agents use deepseek too and we have to have claude code agents to right fit the usage to the right model depending on the complexity etc", and "we should definitely use deepseek and kimi more than chatgpt because they are cheaper (especially deepseek)".

[[SPEC-008-central-model-resolution-table]] made model choice one policy table, but only among one host's models, and it lists choosing a model by task difficulty at run time as a non-goal. Nothing in Compass picks a model family per task, and nothing weighs a task's difficulty against what each model costs.

## Who is affected

- The human, who pays for every task at the Claude rate and runs out of Claude quota on work a cheaper model does well.
- Every Compass agent, whose work never reaches a cheaper model.
- Compass's token and cost goal, whose largest lever (cheap work on a cheap model) stops at one model family.

## Desired Outcome

Each piece of Compass agent work runs on the cheapest model family that can do it well, with DeepSeek first, then Kimi, then ChatGPT, and Claude only when none of them can. How hard a task is decides how far up that order it goes. When a model is out of quota or fails, the work moves to the next one in the order without waiting on the human. The human can see which model did each task and what it cost.

## Needs

- N1. Compass agent work (builds, fixes, tests, reviews, audits, research, ranking) runs on DeepSeek by default on a machine that has it.
- N2. A task's difficulty decides which model takes it; a harder task may go further up the order, an easy one never does.
- N3. The cost order is DeepSeek, Kimi, ChatGPT, Claude, and the human can change it per project.
- N4. A model that is out of quota, missing, or failing hands its task to the next model without a stall and without the human being asked.
- N5. The orchestrating Claude session keeps the human's gates, checks a sample of every other model's output, and stays the only party that talks to the human.
- N6. Which model ran each task, and why, is recorded where the human can look it up.
- N7. Work keeps the quality gates it has today: tests, validation and review pass the same checks whichever model did the work.
- N8. *(Guess, confirm)* A machine with only Claude keeps working exactly as today.

## Hypothesis (falsifiable)

If Compass routes each task to the cheapest fitting model family, most pipeline work runs off the Claude quota while tasks pass the same validation they pass today.

## Falsification criteria

- Most build, test and review work in a pipeline run still lands on Claude on a machine with DeepSeek.
- Work done by DeepSeek or Kimi fails validation clearly more often than the same kind of work done by Claude.
- An exhausted or missing model stalls the pipeline or asks the human.
- The human cannot tell which model did a task.

## Success criteria

- On a machine with DeepSeek, a pipeline run records most agent tasks as done by DeepSeek or Kimi.
- A model out of quota mid-run is replaced by the next one in the order, recorded, with no question to the human.
- The routing record names the model and the reason for every task.
- Validation pass rates stay level with today's.

## Constraints

- Composes with [[SPEC-008-central-model-resolution-table]] (model choice is policy data, not agent prose) and [[SPEC-006-multi-host-agent-cli-support]] (dsh is a Compass host).
- The human's gates and the one-question-at-a-time rule stay with the orchestrating session.
- Keys stay in the project `.env`; no key or personal detail travels to a model that does not need it.

## Non-Goals

- Choosing which Claude model (Opus, Sonnet, Haiku) a Claude agent uses: [[SPEC-008-central-model-resolution-table]] holds that.
- Adding model families beyond the four named.

## Open questions (for research, after approval)

- How a task's difficulty is judged before it runs, and who judges it.
- What "fails" means for a hand-off: an error, a quota message, a failed check.
- Whether a Compass agent hands its work to another model itself or the orchestrator dispatches it.
- How costs are measured per model and per task.
