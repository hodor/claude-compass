---
title: "A Translation Step Between Agents and the Human: Findings"
type: research
status: complete
confidence: medium
area: methodology
tags: [human-surface, documents, communication, tokens, jargon]
depends_on: ["[[SPEC-035-a-translation-step-between-agents-and-the-human]]"]
summary: "Jargon reaches chat and review documents; translation needs checks for lost meaning, delivery gaps and errors from compact formats."
created: 2026-11-28
updated: 2026-11-29
author: reviewer
---

# A Translation Step Between Agents and the Human: Findings

```mermaid
flowchart LR
  H["High confidence<br/>Jargon flags reproduce;<br/>some displays keep raw wording"] --> T["Translation must reach<br/>each human-facing surface"]
  M["Medium confidence<br/>Plainer and shorter text<br/>can change meaning"] --> C["Compare meaning and errors<br/>as well as token counts"]
  L["Low confidence<br/>Detector accuracy and<br/>Compass omission rates"] --> Z["Zero leaks<br/>is not yet demonstrated"]
```

> [!IMPORTANT]
> You decide: are these findings enough to plan for [[SPEC-035-a-translation-step-between-agents-and-the-human|A Translation Step Between Agents and the Human (SPEC-035)]]? Approval makes this evidence and its stated gaps the basis for a plan, including checks that remain unproven.

## Question

How can everything the human reads become clear while agents keep an efficient working form? The spec (what we need) requires translation, efficient agent communication and zero unexplained identifiers or house terms (words Compass gives a special meaning).

## Findings

### 1. Where jargon reaches the human

**Confidence: high for reproduced counts; low for treating every flag as a leak.** The detector finds candidates, including explained identifiers and ordinary uses of listed words.

| Text inspected | Messages or versions | Words | Flags | Flags per 1,000 words |
|---|---:|---:|---:|---:|
| Assistant chat | 1,075 | 56,932 | 1,265 | 22.22 |
| Readable review documents | 48 | 96,592 | 1,409 | 14.59 |
| Review versions retrieved from commits | 125 | 286,225 | 7,932 | 27.71 |

Chat covers October 30 to November 29, 2026, ending at 00:17:24 UTC. Reviews cover all retained requests. The two review rows describe different collections, so their rates cannot show improvement over time. Thirty of 78 requested documents and four of 129 historical versions were unavailable. A review request proves submission, not reading.

Task identifiers account for 584 chat flags; house terms account for 708 current-document flags. Question dialogs, rendered views and embedded content were not counted.

Source: [reproduced aggregate counts](../../../bench/translation/counts-2026-11-29.json) and [detector](../../../bench/translation/detector.py), run with `--end 2026-11-29T00:17:24Z --history --audit`. Counts describe the snapshot before this report was rewritten; current documents can change later results.

### 2. What already translates, and where it stops

**Confidence: high for the inspected rules and code.** Compass already has plain-word instructions, title-first references, visual document views and diagnostic sentences. The remaining problem includes conflicting templates and displays that retain internal wording.

| Surface | Existing help | Remaining exposure |
|---|---|---|
| Chat and questions | Plain-word and choice-writing rules | Instructions steer wording; some skills prescribe raw task references |
| Task lists and build reports | Titles and structured tables | Build reports lead with identifiers; the task view keeps dependency identifiers and internal stage/status labels |
| Review documents | Titles, diagrams and approval controls | Review requests point to source files; views format selected text without a general language rewrite |
| Command results | Sixteen diagnostic codes have sentence translations | Unrecognized diagnostics pass through unchanged |

Sources: [plain-word rules](../../../plugin/skills/obsidian/documents.md), [build report template](../../../plugin/skills/build/SKILL.md), [task display](../../../plugin/obsidian/compass-review/main.js), [review request](../../../plugin/cli/reviewlib.py), [diagnostic formatter](../../../plugin/cli/commands/validate.py).

The older [[research/human-surface/RESEARCH-working-in-compass-is-visual|Working in Compass Is Visual: Evidence]] describes a time before these views and word rules existed. Its absence claims do not describe the inspected code.

### 3. What a generated version can lose

**Confidence: high for the published observations; low for a Compass error rate.** Clinical studies show both omissions and useful summaries. Neither establishes what translation will lose from a Compass document.

| Study | Verified result | Limit |
|---|---|---|
| Zaretsky and colleagues, discharge-summary simplification, 2024 | Fifty summaries received 100 physician reviews. Forty-four reviews found incomplete content. Omissions appeared in 24 of the 46 reviews reporting inaccuracies | Reviews are not unique summaries; the study did not test Compass documents or actual patient comprehension |
| Van Veen and colleagues, clinical summarization, 2024 | In a reader study of 300 source cases, each assessed by five physicians, adapted model summaries scored higher for completeness across three tasks | Comparative preference does not establish absence of omissions |

Sources: [Zaretsky, JAMA Network Open](https://jamanetwork.com/journals/jamanetworkopen/fullarticle/2815868), [Van Veen, Nature Medicine](https://pmc.ncbi.nlm.nih.gov/articles/PMC11479659/). Both are peer-reviewed primary studies. Their different tasks and methods explain why they should not be pooled into one error rate.

**Inference:** checking the source against the human version is justified. The planned comparison on approved Compass documents has no completed result in the inspected research. Claims that the human cannot detect omissions, or that translation will reliably beat the original, remain unsupported.

### 4. The cheapest form for agents

**Confidence: high for one reproduced token sample; low for choosing a general winner.** Six forms preserve the same five field values for three records. The tokenizer, which counts model input pieces, was `cl100k_base`.

| Form | Tokens |
|---|---:|
| Indented JSON | 168 |
| Compact JSON | 112 |
| YAML | 122 |
| Markdown table | 103 |
| Prose | 84 |
| Pipe-separated records | 78 |

Pipe-separated records save 90 tokens across three records, or 53.6%, against indented JSON in this sample. Prose and pipe records leave field meanings implicit. A seventh, compressed form removes confidence and source fields, so it cannot enter the equal-information comparison. No downstream task or error comparison was run. Source: [reproduced trial](../../../bench/translation/token_trial.py).

Published results also depend on the task and model. AutoForm, a study of agents choosing a message format, tests 100 HotpotQA question-answering examples. With GPT-4 initiating an exchange with GPT-3.5, communication tokens fall 72.7% while ROUGE-L, an answer-text overlap score, rises from 0.63 to 0.70. With GPT-3.5 initiating, that score falls from 0.72 to 0.62 despite fewer tokens. This tests a communication method, not a universal storage format. Source: [AutoForm, version 3, June 19, 2024, Tables 2, 5 and 8](https://arxiv.org/html/2402.18439v3), authors' manuscript; high confidence for reported results, low for transfer to Compass.

Existing [[research/whole-overhead/agent-context/REVIEW-agent-context-2026-11|Agent-context research]] reports generated output at 33% to 48% of cost-weighted tokens, with output counted at five times input. This supports measuring what agents load and repeat alongside syntax; those weights are not a universal price. Confidence: medium for applying those earlier measurements here.

### 5. Where translation can run

**Confidence: high for documented mechanisms and inspected code; low for untested integration and delay.** An automatic step runs on an application event. Different events reach different text.

| Place | What it reaches | Limit |
|---|---|---|
| Writing rules | Agent-authored messages, documents and questions | Instructions do not enforce compliance |
| Output style | Main conversation and forks inheriting its instructions | Other subagents use their own instructions |
| Display rewrite (`MessageDisplay`) | Assistant chat as lines stream | Original text appears on failure, timeout or in verbose mode; stored text stays unchanged |
| End-of-turn check (`Stop`) | Can request another reply | The earlier reply has already appeared |
| Tool-input rewrite (`PreToolUse`) | Can change tool arguments | Rewriting a rendered question dialog needs a live check |
| Before review delivery or during rendering | Review documents | Must preserve which source the human edits and approves |

Sources: [Claude Code event reference](https://code.claude.com/docs/en/hooks#messagedisplay), [output styles](https://code.claude.com/docs/en/output-styles#how-output-styles-work), [review request code](../../../plugin/cli/reviewlib.py). The [shipped configuration](../../../plugin/hooks/hooks.json) contains no display rewrite.

A script can check known patterns; a separate model can rewrite text or judge it where the surrounding mechanism permits. Rules add input tokens, while a separate model adds a call. No measured translation price or delay supports a choice. Waiting for review asynchronously does not make translation time disappear.

### 6. How well a script can count leaks

**Confidence: high for repeatability; low for detection accuracy.** The detector passed its 28 synthetic checks. It excludes tool calls, thinking, hidden link targets and document properties, but retains visible code and diagram source.

Its reported hand sample contains 40 flags: 36 provisionally judged leaks and four judged false alarms, or 10%. If those grades are correct, sampling uncertainty gives a 95% range of 4.0% to 23.1% for that fraction. Grading used code markers and nearby word categories instead of full text. Rerunning confirms the stored grades and calculation, not the judgments. The fraction describes false alarms among flags, not among all harmless text. Source: [sample grading and calculation](../../../bench/translation/detector.py).

The identifier check flags every task and decision number, even when plain words accompany it. Independent synthetic examples confirmed both cases. Document identifiers and terms receive separate title/gloss checks. Thus the script does not yet implement the spec's exact measure. Source: [identifier and term checks](../../../bench/translation/detector.py).

Unflagged text has no hand audit, so missed leaks are unknown. A zero detector count cannot establish zero leaks. The one broad clarification-pattern match after 50 flagged exchanges also cannot establish confusion caused by jargon.

## Convergence and disagreements

Five reports divide the questions. Columns below name their subjects; a dash means the report did not address the claim. Percentages count agreement across all five, not independent replications.

| Claim | Counts, questions 1/6 | Existing code, question 2 | Meaning, question 3 | Cost, question 4 | Delivery, question 5 | Agreement |
|---|---|---|---|---|---|---|
| Model (family) | unknown | unknown | unknown | unknown | unknown | Not recorded |
| Existing rules leave exposure routes | Candidates only, low | Yes, high | - | - | Yes, high | 40%, 2/5 |
| Review presentation keeps source wording | - | Yes, high | - | - | Yes, high | 40%, 2/5 |
| Shorter text can lose needed information | - | - | Yes, high | Yes, high | - | 40%, 2/5 |

**Convergence: low overlap.** All three shared claims fall below 50% agreement across five reports, the reviewer's divergent category. The remaining reports cover different questions; none supplies opposing evidence on these rows. Same-family agreement cannot be assessed because models were not recorded. Confidence in reproduced counts and inspected code comes from verification, not a five-report consensus.

The substantive tension is between fewer tokens and preserving meaning or task performance. The omission studies include both incomplete translations and strong adapted summaries; AutoForm includes both improved and reduced answer scores. These results support neither a universal preference for generated versions nor a cheapest safe format. Choosing the tradeoff remains a human decision informed by the missing local checks.

Verification excludes the claimed zero-leak guarantee from display rewriting: the documented failure behavior shows the original text. It also excludes the compressed-prose result from equal-information comparisons. These are evidence corrections, not competing design choices.

## Spec coverage

The approved spec has three outcomes and no separate numbered decisions. A finding informs an outcome; coverage here does not mean the outcome is achieved.

| Required outcome | Findings that inform it | Remaining evidence |
|---|---|---|
| Clear communication through translation (O-01) | Finding 1, exposure counts; Finding 2, existing routes; Finding 3, loss of meaning; Finding 5, delivery mechanisms | End-to-end checks for chat, questions and review documents |
| Efficient agent storage and communication (O-02) | Finding 4, reproduced token comparison and mixed communication results | Same-information downstream tasks, error counts and total cost |
| Zero unexplained identifiers or house terms (O-03) | Finding 1, baseline flags; Finding 6, detection rules and provisional false alarms | Exact measure, missed-leak audit and all visible surfaces |

## Gaps

- **Meaning:** the source/generated-version trial on approved Compass documents has no completed result in the inspected research, including targeted follow-up searches.
- **Efficiency:** no local error comparison establishes a preferred storage or message format. The token-only trial cannot close this gap.
- **Measurement:** explained identifiers, unflagged text, unavailable documents, questions, rendered views and embedded content need evaluation. Human reading and confusion remain unmeasured.
- **Delivery:** live question rewriting, supported application versions, other supported tools, review editing behavior, failure handling, price and delay remain unchecked.

> [!NOTE]- The six planned questions
> | # | Question | Where the answers will be sought |
> |---|---|---|
> | 1 | Where do task ids, numbers and coined terms reach you today, and how often: in chat replies, in review documents, in questions? | Counts over this machine's session transcripts and the documents sent for review, kept as aggregates only |
> | 2 | What does Compass already translate (the plain-words table, the view panel, the writing rules, the question rules), and where is it skipped? | The plugin's skills, rules and review code, read against the leaks question 1 finds |
> | 3 | When a version for you is generated from an agent document, what does it drop that you would have caught? | Studies of summary faithfulness, then a trial on approved Compass documents: a generated version beside the full one |
> | 4 | What is the cheapest form for agents to save things and talk to each other, in tokens and in errors? | Compass's token measurements, papers on compact formats for model input, a trial of the same content in several forms |
> | 5 | Where can the translation step run: the agent's writing rules, a check before a message reaches you, the review surface, a separate cheap model, a script? | Claude Code's documented hooks and output styles, Compass's hooks and review surface, and the cost and delay of each |
> | 6 | How can a script count a leak (an id, a decision number or a coined term without its plain words) in what reaches you, and how often does it flag something wrongly? | A detector built and run against the transcripts and documents from question 1, with a sample graded by hand |

> [!NOTE]- Source reports
> [Counts and detector](translation-step-notes/questions-1-and-6.md), [existing translation](translation-step-notes/question-2.md), [loss of meaning](translation-step-notes/question-3.md), [agent cost](translation-step-notes/question-4.md), [delivery mechanisms](translation-step-notes/question-5.md). None records a model identifier. Code, aggregate counts and selected primary sources were checked independently; unsupported general claims are excluded from the findings above.
