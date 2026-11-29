---
title: "Translation step researcher notes: question 3"
type: research
status: complete
confidence: medium
area: methodology
tags: [human-surface, jargon]
depends_on: ["[[RESEARCH-translation-step]]"]
summary: "what a generated version for the human drops, from published studies"
created: 2026-11-29
updated: 2026-11-29
author: researcher
---

# Finding 3: What a generated human version drops, from the published literature 2020-2026

  Research question: when a version for the human is generated from an agent document (SPEC-035, question 3), what do LLM summaries and simplifications of technical or decision documents drop, how often, and how was it measured?

  Scope: peer-reviewed or well-cited work on summary faithfulness and omission, plain-language translation of expert documents, and decision-support summaries. News benchmarks are included because that is where omission and hallucination measurement was developed. Dates 2020-2026. No study of software-project artifacts (specs, plans) was found; the nearest domains are clinical notes, radiology reports, news, and scribe systems, and they are used as analogues with that limitation stated.

  Confidence key: high = verified from the paper itself; medium = verified from a primary abstract page or consistent secondary sources; low = single or secondary source only.

  ## A. The measurement landscape: how faithfulness and omission are measured

  The field split early into two failure modes, and this split matters for Compass:

  1. Hallucination or inconsistency: content in the summary not supported by the source. Measured by human annotation with error taxonomies (Maynez 2020, FRANK 2021), question-answering entailment (QAGS 2020, FEQA, QAFactEval, QuestEval), NLI sentence-pair models (SummaC 2022), synthetic-corruption classifiers (FactCC 2020), and LLM-as-judge.
  2. Omission: source content a reader would expect to be there but is not. Measured almost only by human review of source-summary pairs (clinician studies), recall-oriented QA (QuestEval), and one new salience-model approach (OmitEHR 2026). There is no mature automatic omission metric; the newest work argues omission is "the most common failure mode" and detection requires knowing which source facts are salient ([OmitEHR, ML4H 2026 preprint](https://arxiv.org/html/2611.19343v1), confidence high for its abstract, low for peer review status).

  Detector reliability is a finding in itself: on hard cases even the best automatic detectors (including GPT-4o-as-judge) sit near 50% accuracy/balanced accuracy ([FaithBench](https://arxiv.org/html/2410.13210v1), 660 expert-annotated samples), and prior detectors were below 80% on AggreFact and RAGTruth. SummaC's best model reached 74.4% balanced accuracy across six datasets ([SummaC, TACL 2022](https://aclanthology.org/2022.tacl-1.10/)). Bottom line from the literature: a fluent generated version cannot be trusted to flag its own gaps.

  ## B. News summarization benchmarks: what is dropped and how often

  | Study | Sample | What was found | Confidence |
  |---|---|---|---|
  | [Maynez et al. 2020, ACL](https://arxiv.org/html/2005.00661) | 500 XSum articles x 5 systems = 2,500 document-summary pairs, 3 annotators each | Hallucinated content in more than 70% of single-sentence summaries from neural systems; most hallucinations extrinsic (background-knowledge substitutions), and over 90% of those were wrong anyway; the best system (BertS2S) was faithful or factual in only 34.7% of summaries | high |
  | [QAGS, Wang et al. 2020](https://www.semanticscholar.org/paper/d36e39aedd802aea4be1ea303c70dc56e97dbc3c) | 235 CNN/DM summaries annotated (250 XSum reported in secondary sources) | QA-based protocol showed then-SOTA models produce factually inconsistent summaries at high rates (headline figure often cited near 30%, not verified from the paper directly) | medium |
  | [FactCC, Kryscinski et al. 2020, EMNLP](https://arxiv.org/abs/1910.12840) | 503 annotated test pairs plus 1M synthetic training pairs | Weakly supervised consistency checker substantially beat NLI baselines; the synthetic-corruption recipe became the standard training signal | high |
  | [FRANK, Pagnoni et al. 2021, NAACL](https://aclanthology.org/2021.naacl-main.383/) | 2,250 summaries (CNN/DM and XSum), 3 annotators each, 7 error types | Error mix on CNN/DM: entity errors and coreference errors dominate; on the more abstractive XSum: out-of-article additions and entity errors dominate. Pointer-generator: 26% of summaries with factual errors on CNN/DM, over 96% on XSum. Pretraining roughly halved error rates on CNN/DM but improved XSum only ~10 points. Typology raised crowd-expert agreement to kappa 0.86 vs 0.65 for binary factuality labels | high |
  | [SummaC, Laban et al. 2022, TACL](https://aclanthology.org/2022.tacl-1.10/) | Standardizes six datasets (CoGenSumm, XSumFaith, Polytope, FactCC, SummEval, FRANK) | Best detector 74.4% balanced accuracy; cites FRANK for "more than 70%" inconsistency in the worst (XSum-style abstractive) scenarios; notes earlier NLI at document level was near chance (52%) | high |
  | [FaithBench, Bao et al. 2025, NAACL](https://arxiv.org/html/2410.13210v1) | 660 samples (66 passages x 10 LLMs from 8 families), 11 expert annotators, hard samples only | GPT-3.5-Turbo fully consistent on 37.7% of (hard) samples; GPT-4o ~33%; best hallucination detectors ~55% F1-macro, ~58% balanced accuracy. Introduced "questionable" and "benign" gray-zone labels; inter-annotator agreement on gray zones was low, meaning borderline faithfulness is genuinely subjective | high (note: sample is biased toward hard cases, so rates overstate typical output) |

  Reading across these: the more the model rewrites rather than copies, the more it drops and invents; entity and circumstance specifics (who, when, where, how many) are exactly the error classes that dominate; and automated checking of borderline cases is unreliable.

  ## C. Plain-language translation of expert documents (the closest analogue)

  This is the spec/plan case: a technical source, a fluent plain version, a reader who needs the content.

  | Study | Sample | What was found | Confidence |
  |---|---|---|---|
  | [Park et al. 2024, Scientific Reports](https://pmc.ncbi.nlm.nih.gov/articles/PMC11162416/) | 685 spine MRI reports, 3 generated formats each (2,055 outputs), 2 radiologists | Patient-friendly versions lifted lay comprehension from 2.71 to 4.69 (5-point scale), but 1.12% of outputs contained outright hallucinations and 7.40% were "potentially harmful expressions": terms flattened into everyday words that shift meaning, e.g. "C-spine MRI" to "neck MRI," "contrast" to "dye," "cord edema" to "cord swelling" | high |
  | [Zaretsky et al. 2024, JAMA Network Open](https://jamanetwork.com/journals/jamanetworkopen/fullarticle/2815868) | 50 discharge summaries translated to patient-friendly language by GPT-4; 100 reviews by 25 resident physicians | Understandability jumped (PEMAT 13% to 81%). But of 46 reviews noting inaccuracies, 52.1% were omissions vs 8.7% hallucinations. Summaries fully complete in only 56 of 100 reviews; most-missing elements: procedures (39.5% of applicable reviews) and history of present illness (25%). 18 reviews flagged safety concerns. The authors attribute omission directly to the prompt optimizing for short, readable output | high |
  | BRIDGE-AI 8 urology-trial lay summaries, 2025 | identified, not read in detail | Publicly available lay summaries of trials frequently fail content-inclusion guidelines; heterogeneity in what they carry | low |

  Pattern: making text plainer reliably improves comprehension scores and reliably loses specifics, and the loss concentrates in procedures, numbers, secondary findings, and terminology precision.

  ## D. Decision-support and clinical summaries

  | Study | Sample | What was found | Confidence |
  |---|---|---|---|
  | [Williams et al. 2025, PLOS Digital Health](https://journals.plos.org/digitalhealth/article?id=10.1371/journal.pdig.0000899) | 100 randomly sampled ED encounters; GPT-4 and GPT-3.5 summaries; 2 EM residents per summary plus attending | GPT-4: 10% of summaries had inaccuracies, 42% hallucinations, 47% omissions; only 33% error-free. Omissions concentrated in Physical Examination (20% of summaries) and History of Presenting Complaint; hallucinations concentrated in Plan sections (follow-up instructions, return precautions). Many hallucinations were the model filling redacted gaps or inventing plausible boilerplate. Omission had the lowest inter-reviewer agreement (91.9%) of the three error types: what counts as "should have been included" is the least stable judgment | high |
  | [Asgari et al. 2025, npj Digital Medicine](https://pubmed.ncbi.nlm.nih.gov/40360677/) | 450 clinical notes generated across 18 experimental configurations; 12,999 note sentences and 49,590 transcript sentences annotated by 50 physicians | 1.47% of generated sentences hallucinated (44% of those rated major), 3.45% of source sentences omitted (~2.3x the hallucination rate; 16.7% of omissions rated major, via secondary). Refining prompts and workflows cut major-error rates. Direct sentence-level evidence that omission outnumbers hallucination roughly 2 to 1 | high for rates; medium for the 16.7% figure |
  | [Anderson et al. 2025, Mayo Clinic Proceedings: Digital Health](https://pubmed.ncbi.nlm.nih.gov/41234546/) | 5 ambient-scribe platforms x 14 simulated ambulatory encounters | Mean error rate 26.3% of key clinical elements (95% CI 17.0-31.0); errors of omission were ~76.3% of all errors; mean 3.0 errors per case carried moderate-to-severe harm potential | high |
  | [Van Veen et al. 2024, Nature Medicine](https://pmc.ncbi.nlm.nih.gov/articles/PMC11479659/) | 8 LLMs, 4 clinical summarization tasks, 6 datasets; blinded reader study, 10 physicians, 1,500 reader cases | Counterpoint: adapted LLM summaries were rated equivalent to expert summaries in 45% of cases and superior in 36% (expert preferred in 19%); model summaries judged more complete with fewer errors than human-written ones on average | high |
  | [Oncology LLM-CDS simulation, JCO Clin Cancer Inform](https://pmc.ncbi.nlm.nih.gov/articles/PMC12863596/) | 26 oncologists, 10 synthetic cases, 99 paired summaries, 1 blinded reviewer | LLM-assisted summaries rated more complete than clinician-written (3.93 vs 3.13 of 5; complete in 72/99 vs 40/99); correctness similar; 92% of participants agreed the LLM summary included all important information, only 77% agreed it was fully correct | high |
  | [OmitEHR, 2026 preprint](https://arxiv.org/html/2611.19343v1) | 5,000 admissions for training; blinded validation on 25 admissions, 2 clinicians | Reference-free omission detector that learns clinician salience from pre-LLM human summaries: surfaced a mean 5.6 clinician-confirmed omissions per summary vs 3.3 for a full LLM-judge pipeline; 17.7-19.5 s and $0.03-$0.13 per summary, 1.6-1.7x faster and 5.6-6.7x cheaper than an LLM judge. Also aggregates prior evidence: across 147 AI-generated chart summaries, clinicians flagged 46 omissions and 5 hallucinations (Kahl et al. 2026, secondary) | high for abstract; low for review status |

  Reading across C and D: when the target reader is a human facing a consequential document, omission is the dominant failure mode and hallucination the rarer but more severe one; fluency and even blinded-preference scores run high while silent loss persists; and the "what should have been there" judgment is the least reproducible judgment reviewers make, which means the reader cannot be the completeness check.

  ## E. What gets dropped: the consolidated picture

  1. Numbers, names, dates, places, quantities (FRANK entity and circumstance errors; Maynez's background-knowledge substitutions; FaithBench's own "questionable" examples include rounding "2 hours 45 minutes" to "almost 3 hours"). For Compass: task ids, decision numbers, thresholds, dates.
  2. Content off the main narrative: secondary findings, procedures, imaging/lab specifics, follow-up details (Williams omission clusters; Zaretsky procedures and history).
  3. Hedge and qualifier loss: tentative statements read as established ones, negations and conditions flattened. Documented qualitatively in clinical-translation critiques (e.g., "possible drug reaction" rendered as "drug allergy"; arXiv 2608.05800, preprint, low confidence).
  4. Terminology flattened past its meaning in plain-language translation (Park's 7.40% potentially harmful translations). This is the direct analogue of a coined Compass term replaced by hand-wavy plain words.
  5. Compression-driven loss: when the prompt or format pushes brevity and readability, completeness is what gives (Zaretsky's explicit attribution; the one-page constraint).
  6. Omissions cluster differently from hallucinations (Williams: omissions in exam/history, hallucinations in Plan), so a single "accuracy" review of the visible text misses the dominant risk.

  ## F. What this means for a generated human version of a Compass spec or plan

  1. Expect the translation to read well and to be mostly right, and to fail silently. Every close analogue shows high fluency and good blinded-preference scores alongside omission rates of roughly a third to a half of outputs when a reviewer checks against the source. The failure mode most likely to reach the human is a dropped number, id, caveat, secondary requirement, or "not" clause, not a fabricated claim.
  2. The human will not catch it. Omission detection by readers is the least reliable judgment in the studies (Williams 91.9% agreement vs 95.8% for inaccuracies; detectors near 50% on borderline faithfulness in FaithBench; the clinical literature's recurring finding that reviewers check what is on the page, not what is missing). This directly motivates the SPEC-035 measure in O-03 being a script (question 6), not a human scan, and motivates keeping the full agent document beside the human version so nothing exists only in the translation (Zaretsky's own mitigation rests on the original note remaining available to patients).
  3. Give the translator a completeness contract, not just a style instruction. Zaretsky ties omission to prompts optimized for readability. A generated human version should be driven by a required-elements manifest (every decision, number, scope boundary, assumption, and caveat must appear verbatim or mapped), then compress the rest. OmitEHR shows salience can be learned cheaply ($0.03-$0.13, ~20 s per document) if Compass ever wants an automated "what this version dropped" list; until then a checklist pass is the same idea by hand.
  4. Protect identifiers by rule. Surface leaks (task id, decision number, coined term without its plain words) are exactly what scripts can count, unlike semantic faithfulness, which even GPT-4o-as-judge judges at coin-flip level on hard cases. Park's harmful-translation class shows paraphrasing terms is where meaning shifts, so the translator should keep numbers and coined terms verbatim and attach plain words, never substitute.
  5. Budget for a gray zone. FaithBench's "questionable" and "benign" labels, with low annotator agreement even among experts, mean "faithful enough" has a real border (rounding, inference, synonymy). O-03's zero bar is achievable for the narrow leak definition (ids/numbers/coined terms are enumerable) but not for semantic equivalence; the spec should say the zero bar binds the narrow class, with the full document linked for everything else.
  6. Average quality will likely beat the human-written alternative, and that is a risk in itself. Van Veen (45% non-inferior, 36% preferred vs expert summaries) and the oncology CDS study (completeness 3.93 vs 3.13) show generated summaries often beat hurried human ones on preference and even completeness. That is the case for building the translation step; the guardrails above are the case for not trusting its fluency.
  7. For the planned Compass trial (question 3's generated version beside the full one): the literature predicts reviewers will rate the plain version more readable and mostly accurate, and the hand-grading will find its errors are omissions concentrated in numbers, procedures, and caveats. The strongest design borrowed from the field: source-summary paired review with a required-elements checklist, reviewer blindness to which version is which, and per-element (not per-document) scoring, since per-document scores hide exactly the loss being measured.

  ## Gaps

  - QAGS: the two 2020 papers share near-identical titles, and the arXiv page for the commonly cited ID serves FactCC's abstract; the 250-summary XSum portion and the headline inconsistency percentage are from secondary sources only (medium confidence).
  - BRIDGE-AI 8 and the GIN-conference plain-language-summary work were identified but not read; the European PLS guideline-compliance literature (Cochrane, EMA, GPP4 lay summaries) is uncovered.
  - RAGTruth, AggreFact, QAFactEval, QuestEval, HaluEval summarization subset, and SEAHORSE were not examined; long-context and retrieval-grounded faithfulness is thinner than short-news faithfulness, and Compass documents are long.
  - Kahl et al. 2026 (147 chart summaries; 46 omission flags vs 5 hallucination flags) and the 16.7% major-omission figure from Asgari are secondary-source only.
  - OmitEHR (2026) and the hedge-loss critique (2026) are preprints without peer review.
  - No peer-reviewed study evaluates LLM translation of software-engineering planning artifacts for their authors; the nearest evidence is clinical and legal. This finding's transfer to Compass specs and plans is an inference, to be tested by the trial in question 3.
  - Citation counts shown by search results were not independently verified.

