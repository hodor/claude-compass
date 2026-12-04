---
title: "Research: Routing Agent Work to the Cheapest Fitting Model"
type: research
status: draft
area: methodology
tags: [research, model-policy, cost, routing, deepseek, kimi, codex]
created: 2026-12-04
updated: 2026-12-04
spec: "[[SPEC-036-work-runs-on-the-cheapest-model-that-fits]]"
summary: "Planned research axes for SPEC-036: judging difficulty, hand-offs, dispatch, quality parity, cost and gates (draft axes)"
---

# Research: Routing Agent Work to the Cheapest Fitting Model

```mermaid
flowchart LR
  S["SPEC-036"] --> A1["1 Judging difficulty"]
  S --> A2["2 Hand-off on failure"]
  S --> A3["3 Who dispatches"]
  S --> A4["4 Quality parity"]
  S --> A5["5 Cost per task"]
  S --> A6["6 Gates and keys"]
```

> [!IMPORTANT] You decide
> These are the questions research will answer and where each answer will be sought. Approve them, add your own questions, or drop one. Your questions lead.

## Planned axes

1. **Judging difficulty (N2).** How can a task's difficulty be judged before it runs, cheaply? Sought in: routing papers (RouteLLM, FrugalGPT, cascades) in the knowledge home and on arXiv, and the TOSEM 2026 multi-model papers held in the home.
2. **Hand-off on failure (N4).** How do dsh, `kimi -p` and `codex exec` report a quota limit, a missing key or a failure when run headless? Sought in: live probes on this machine and each CLI's documentation.
3. **Who dispatches (N1, N5).** Should a Compass agent hand its own work to another model, or should the orchestrator send it there? Sought in: Compass's build skill and agent definitions, the dsh host work under [[SPEC-006-multi-host-agent-cli-support]], and the policy table of [[SPEC-008-central-model-resolution-table]].
4. **Quality parity (N7).** How do DeepSeek and Kimi compare with Claude on builds, tests and reviews? Sought in: public coding benchmarks, the papers in the home, and Compass's own validation history.
5. **Cost per task (N3, N6).** How can the cost of each task be measured and recorded per model? Sought in: each provider's usage fields and the local usage tools (`codex-hud`, dsh session logs).
6. **Gates and keys (N5, Constraints).** How do the human's gates and the `.env` keys stay safe when work leaves the Claude session? Sought in: Compass's guard and review code and each CLI's handling of environment keys.

## Findings

Research runs once the axes are approved.
