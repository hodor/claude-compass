---
title: "Translation step researcher notes: questions 1 and 6"
type: research
status: complete
confidence: medium
area: methodology
tags: [human-surface, jargon]
depends_on: ["[[RESEARCH-translation-step]]"]
summary: "where jargon reaches the human, and the detector that counts it"
created: 2026-11-29
updated: 2026-11-29
author: researcher
---

**The detector found 22.22 leak candidates per 1,000 words in chat and 14.59 in available review documents.** These are uncorrected flags. Confidence: **high for detector counts**, lower for whether every flag is a leak.

All measurement results below come from this command, run in the requested scratch directory:

```text
python detector.py --end 2026-11-29T00:17:24Z --history --audit
```

| Surface | Messages or documents | Words | Flags | Flags per 1,000 words |
|---|---:|---:|---:|---:|
| Assistant chat | 1,075 | 56,932 | 1,265 | **22.22** |
| Available review documents | 48 | 96,592 | 1,409 | **14.59** |
| Review versions retrieved from commits | 125 | 286,225 | 7,932 | **27.71** |

Chat covers October 30 through November 29, 2026, bounded at 00:17:24 UTC. Reviews cover all retained requests. Current files and historical versions are different populations; their rates do not establish improvement over time. **Confidence: high. Source: command output above.**

The review requests named 78 unique files; 48 remained readable at their recorded locations. Historical retrieval recovered 125 of 129 distinct file-and-commit combinations. **Confidence: high. Source: `review_discovery` and `review_history_discovery` output.**

The leading flag kinds differed by surface:

| Kind | Chat | Available review documents |
|---|---:|---:|
| Task identifiers | 584 | 257 |
| Document identifiers without preceding titles | 419 | 350 |
| Coined terms without recognized plain wording | 261 | 708 |
| Decision numbers | 1 | 91 |
| Outcome numbers | 0 | 3 |

The most frequent coined terms were `hook` and numbered `Wave` labels in chat, with 78 each; review documents had `host` 132 times and `hook` 108 times. **Confidence: high for counts. Source: `kinds` and `top_terms` output.**

Following-user-turn analysis found **one possible clarification request among 50 distinct human turns following flagged assistant text: 2%**. It matched broad explanation wording, with zero explicit meaning-pattern matches. Multiple assistant messages can precede the same human turn. This does not establish that jargon caused confusion. **Confidence: low. Source: `meaning_candidates_after_flags: 1`, `following_turns_after_flags: 50`, `explicit_meaning_candidates_after_flags: 0`.**

I provisionally graded a seeded random sample of **40 flags** from the combined 2,674 chat and current-review flags:

- **36 true leaks; 4 false positives: 10.0% false-positive fraction.**
- Sample composition: 21 chat flags and 19 review flags.
- False positives: two ordinary verb uses, one executable path and one directory listing.
- Conditional 95% Wilson interval: **4.0% to 23.1%**.

**Confidence: low. Source: `manual_audit` output, seed 35.** Grading used privacy-filtered structural evidence and vocabulary counts, without complete semantic context. The interval covers sampling variability conditional on those provisional labels. This measures the fraction of flags judged false, not the classical false-positive rate across non-leaks.

The standard-library detector passed **28 synthetic checks**. It excludes tool calls, thinking blocks, hidden link destinations and review properties. Word counts retain visible code and diagram source. **Confidence: high for these implementation checks. Source: `python detector.py --self-test`, output `self_tests_passed: 28`.**

**Gaps**

- Thirty current documents and four historical versions were unavailable.
- Complete semantic validation of the 40 provisional grades remains unsettled.
- Unflagged text was not audited, so missed leaks and a zero-leak guarantee remain unmeasured.
- Historical-version flags were outside the manual sample.
- Rendered views, embedded content and questions delivered through tool calls were not measured.
- Review requests establish submission, not that the human read the document.