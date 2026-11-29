---
title: "A Translation Step Between Agents and the Human: planned questions"
type: research
status: draft
confidence: low
area: methodology
tags: [human-surface, documents, communication, tokens, jargon]
depends_on: ["[[SPEC-035-a-translation-step-between-agents-and-the-human]]"]
summary: "the six questions research will answer for the translation step between agents and the human, and where each answer will be sought"
created: 2026-11-28
updated: 2026-11-28
author: "orchestrator"
---

# A Translation Step Between Agents and the Human: planned questions

```mermaid
flowchart LR
  Q1["1. Where jargon<br/>reaches you today"] --> S["Translation step"]
  Q2["2. What Compass<br/>already translates"] --> S
  Q3["3. What a translated<br/>version loses"] --> S
  Q4["4. The cheapest form<br/>for agents"] --> A["Agent layer"]
  Q5["5. Where the step<br/>can run"] --> S
  Q6["6. Measuring zero<br/>leaks"] --> K["The measure"]
```

> [!IMPORTANT]
> You decide: are these the right questions for [[SPEC-035-a-translation-step-between-agents-and-the-human|A Translation Step Between Agents and the Human (SPEC-035)]]? Add your own questions; they lead the list. Approving starts the research.

| # | Question | Where the answers will be sought |
|---|---|---|
| 1 | Where do task ids, numbers and coined terms reach you today, and how often: in chat replies, in review documents, in questions? | Counts over this machine's session transcripts and the documents sent for review, kept as aggregates only |
| 2 | What does Compass already translate (the plain-words table, the view panel, the writing rules, the question rules), and where is it skipped? | The plugin's skills, rules and review code, read against the leaks question 1 finds |
| 3 | When a version for you is generated from an agent document, what does it drop that you would have caught? | Studies of summary faithfulness, then a trial on approved Compass documents: a generated version beside the full one |
| 4 | What is the cheapest form for agents to save things and talk to each other, in tokens and in errors? | Compass's token measurements, papers on compact formats for model input, a trial of the same content in several forms |
| 5 | Where can the translation step run: the agent's writing rules, a check before a message reaches you, the review surface, a separate cheap model, a script? | Claude Code's documented hooks and output styles, Compass's hooks and review surface, and the cost and delay of each |
| 6 | How can a script count a leak (an id, a decision number or a coined term without its plain words) in what reaches you, and how often does it flag something wrongly? | A detector built and run against the transcripts and documents from question 1, with a sample graded by hand |
