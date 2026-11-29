---
title: "Translation step researcher notes: question 4"
type: research
status: complete
confidence: medium
area: methodology
tags: [human-surface, jargon]
depends_on: ["[[RESEARCH-translation-step]]"]
summary: "the cheapest form for agents to save things and talk to each other"
created: 2026-11-29
updated: 2026-11-29
author: researcher
---

# Q4 Findings: The Cheapest Form for Agents to Save Things and Talk to Each Other, in Tokens and in Errors

  Researcher pass for question 4 of RESEARCH-translation-step: cheapest form for agents, in tokens and errors. Sources: Compass's whole-overhead research summaries, a local tokenization trial of identical content in six forms (cl100k_base), and fourteen papers from 2023 to 2026.

  ## Bottom line

  1. For Compass-sized records, syntax format is a second-order cost. Switching the same 3-record content from pretty JSON to terse pipe-delimited text saved 54% of tokens in my trial; switching the whole class of what loads (skill preloads) saves 100% of that class. Compass's own measurements put fixed preloaded text at 11-22% of a session's weighted tokens and output at 33-48%, so what loads and what gets echoed back matters more than how it is punctuated.
  2. The cheapest safe agent form is stable, terse, plain-text records for handoffs, with reasoning kept in free prose. Two independent studies find that forcing reasoning into JSON/XML/YAML costs accuracy (up to 38 points on reasoning tasks), while closed models since 2025 are near-immune. Format instability itself is an error source: arbitrary format choices swing accuracy by a median 7.5 points.
  3. Prompt compression (LLMLingua family) pays at 2-5x on long retrieved context and can even raise accuracy, but it destroys structured and synthetic content (passage-counting accuracy fell from under 20% to under 4.5%) and raises hallucination. It targets long input, not the save-and-talk layer.
  4. Agent-to-agent message format is a settled, measured win: action-state records cut tokens 38.7% on average while holding or improving outcomes; AutoForm-style self-chosen structured formats cut up to 72.7%; both beat free-form natural language chat between agents.
  5. The dominant token event in Compass is not format at all: a new session rewrites 27k-35k tokens because the cache breaks at the first changed block. Byte-identical fixed text is worth more than any syntactic economy, since a cache read costs 0.05-0.1x a fresh input token.

  ## A. Compass's own token measurements (summaries only)

  All from `.compass/research/whole-overhead/` consolidated review files, read as aggregates.

  | # | Finding | Confidence | Source |
  |---|---|---|---|
  | A1 | Preloaded skill bodies are 57-69% of a subagent's start characters; first request is 37k-43k tokens | High | `.compass/research/whole-overhead/agent-context/REVIEW-agent-context-2026-11.md:100-102` |
  | A2 | Skills are 11-22% of a session's weighted tokens; `obsidian` alone is 44-57% of skill tokens | High | same file, lines 104-108 |
  | A3 | Output is the largest weighted block, 33-48% of weighted tokens (output weighs 5.0 in the profiler) | High | same file, line 110 |
  | A4 | Report caps are the prior-art answer: one system caps child reports at min(24,000 chars, 50% of parent headroom), head 75% plus tail 25%, full text spilled to a file with a read offset; published practice is 1,000-2,000 token summaries; hook output over 10,000 chars spills to a file | High | same file, lines 126-128 |
  | A5 | Fixed launch text is kept byte-identical so the prompt cache holds it, agreed 3 of 3 axes | High | same file, lines 129-131 |
  | A6 | Token-per-char conversion diverges: measured 2.74-2.84 chars per token (about 23k tokens per 64.6k chars) against a 4 chars per token estimate (16.4k) | Low (split 1/1) | same file, lines 149-152 |
  | A7 | Whole-session cache hit is 96-99%, but a new session's first request reuses only about 7.8k of 32k-40k tokens; writes median 27k-34k; a change at any block rewrites every block after it | High | `.compass/research/whole-overhead/prompt-cache/REVIEW-prompt-cache.md:62-73,107-110` |
  | A8 | Subagents write 5-minute cache only (0 of 116,513 subagent requests wrote the 1-hour tier) | High | same file, lines 70, 117-120 |
  | A9 | Station share of a build: tester 17.2-29.5%, builder 25.4-27.9%, validator 0.1-2.0%; one Compass build is about 10.1M weighted tokens | Medium | `.compass/research/whole-overhead/checking-cost/REVIEW-checking-cost.md:128,147-149` |
  | A10 | Cache reads price at 0.05x-0.1x of fresh input; tokens for one task vary 2x typically, up to 30x between runs; Compass's own first-request cost measured 12,095 tokens against 9,117 sensed by its own text-only sensor (+33%) | High | `.compass/research/whole-overhead/real-projects/REVIEW-whole-overhead.md:66-67,116` |
  | A11 | Context rot is measured across 18 models: focused ~300-token prompts beat ~113k-token prompts on a long-memory benchmark | Medium (single axis, citing published work) | agent-context review, line 125 |

  Reading of A: the cheapest form is decided by (a) does it load at all, (b) is it byte-stable, (c) does it come back as output. Syntactic choice sits below all three.

  ## B. Local trial: identical content in six forms

  Command run: `bench/.venv/Scripts/python.exe /tmp/q4papers/token_trial.py`, which encodes the same three research findings (id, title, confidence, source, summary each) with tiktoken `cl100k_base`. Output:

  ```
  JSON pretty         168 tokens   594 chars   3.54 ch/tok
  JSON compact        112 tokens   485 chars   4.33 ch/tok
  YAML                122 tokens   462 chars   3.79 ch/tok
  Markdown table      103 tokens   417 chars   4.05 ch/tok
  Prose               84 tokens   360 chars   4.29 ch/tok
  Terse pipe          78 tokens   312 chars   4.00 ch/tok
  Compressed prose    57 tokens   239 chars   4.19 ch/tok
  ```

  Findings:
  - B1. Pretty JSON is the most expensive form; compact JSON, YAML, and markdown table each cut it by 27-39%. Confidence: high (direct measurement; n=1 content sample).
  - B2. Terse pipe-delimited records cost 46% of pretty JSON; stopword-dropped prose costs 34%. Confidence: high for this sample; medium for generalization (one sample, one encoder, no accuracy probe).
  - B3. YAML beats pretty JSON mainly by dropping braces and quotes; compact JSON beats YAML by another 8%. Confidence: high (this sample).
  - B4. The gap between best and worst syntactic form (78 vs 168 tokens) is 90 tokens per 3 records. At Compass's measured 2.74-2.84 chars per token for its own text (A6), whole-file choices dominate this per-record choice. Confidence: medium (arithmetic on A6 and A1).

  ## C. Papers: input format effects, 2023-2026

  ### C1. Prompt compression (LLMLingua family)

  - C1a. LLMLingua (2310.05736, EMNLP 2024): up to 20x compression with little loss; on GSM8K, EM drops only 1.44 points at 14x and 1.52 at 20x, sometimes beating the uncompressed few-shot prompt; on BBH, 5x and 7x cost 8.5 and 13.2 EM points; beyond 25x-30x all methods drop sharply. GPT-4 used as a compressor is worse than the small-LM method (it omits reasoning steps). Confidence: high. Source: https://arxiv.org/abs/2310.05736, abstract and Section 5.
  - C1b. LongLLMLingua (2310.06839, ACL 2024): compression can raise accuracy: +21.4% on NaturalQuestions with about 4x fewer tokens (GPT-3.5-Turbo); 94% cost reduction on LooGLE; 1.4x-2.6x end-to-end latency at 2x-6x on 10k-token prompts. Confidence: high. Source: https://arxiv.org/abs/2310.06839, abstract.
  - C1c. LLMLingua-2 (2403.12968): task-agnostic compression with a token classifier; 3x-6x faster compression than prior work, 1.6x-2.9x end-to-end latency at 2x-5x ratios, better cross-model generalization. Confidence: high. Source: https://arxiv.org/abs/2403.12968, abstract.
  - C1d. Prompt Compression in the Wild (2604.02985, 2026): 30,000 runs across 5 open models and 3 GPU classes; up to 18% end-to-end speedup with quality statistically unchanged, only when prompt length, ratio, and hardware are well matched; outside that window the compression step dominates and cancels the gain; GPU memory down up to 75%. Structured synthetic tasks break: Passage Counting falls from under 20% to under 4.5% accuracy; Passage Retrieval falls below 50% because paragraph-numbering cues are destroyed; classification tasks TREC and LSHT-ZH drop up to 52%. Confidence: high. Source: https://arxiv.org/abs/2604.02985, abstract and Sections 4.2-4.3.
  - C1e. Empirical study of six compressors (2505.00019, ACL 2025): all compression methods increase hallucination to some degree; information loss is the primary trigger; compression hurts more in long context than short; moderate compression can improve LongBench scores. Confidence: high. Source: https://arxiv.org/abs/2505.00019, abstract and Sections 5.2.

  ### C2. Format restrictions and the format tax (errors from structure)

  - C2a. Let Me Speak Freely (2408.02442, NeurIPS 2024): constraining generation to JSON, XML, or YAML degrades reasoning versus free-form; stricter constraints degrade more; on one task a 38.15-point gap came with only 0.148% parse errors, so the loss is not parsing. On classification, JSON constraints can help by shrinking the answer space. Confidence: high. Source: https://arxiv.org/abs/2408.02442, abstract and Sections 3, 5.2, 5.4.
  - C2b. The Format Tax (2604.03616, 2026): across 10 models and 4 formats (JSON, XML, LaTeX, Markdown), the degradation comes mostly from the format-requesting prompt, not the decoder: grammar-constrained decoding lifts compliance from 55.7% to 92.2% while accuracy barely moves (57.3% vs 55.7%, freeform 61.5%). Decoupling fixes it: two-pass (reason freeform, then reformat) recovers +6.8 points on average, extended thinking +9.2. Newer closed models (including Claude Haiku 4.5 and GPT-5.4-nano) show near-zero tax; older gpt-5-nano still pays -5.2 points. Confidence: high. Source: https://arxiv.org/abs/2604.03616, abstract and Sections 4-5.
  - C2c. Format sensitivity as noise (2310.11324, EMNLP 2024): sampling 10 plausible formats per task gives a median accuracy spread of 7.5 points; 20% of tasks show at least 15 points (LLaMA-2) or 9 points (Falcon); some exceed 70 points; 24% of single-constant format changes move accuracy by 5+ points. Conclusion: an unstandardized format choice is itself an error source. Confidence: high. Source: https://arxiv.org/abs/2310.11324, Sections 3-4.

  ### C3. Agent-to-agent message formats

  - C3a. AutoForm / Beyond Natural Language (2402.18439, 2024): letting agents pick a structured communication format cuts tokens up to 72.7% versus natural language while maintaining effectiveness (HotpotQA, GPT-4 plus GPT-3.5 pair); reasoning quality also improves 3.3-5.7% when models choose their own format; the chosen formats resemble classical agent communication languages (KQML-like). Confidence: high. Source: https://arxiv.org/abs/2402.18439, abstract and Sections 4.4, 4.6.
  - C3b. PACT, What Should Agents Say (2606.05304, 2026): projecting each agent output into a compact action-state record cuts tokens 38.7% on average across topologies and model scales, with comparable or better task performance; on a real coding harness it halves input tokens at neutral resolve rate, and lifts resolve rate at -10% tokens-per-resolved on another. Ablation: dropping the action field costs 5 F1 points; dropping grounding costs more; forwarding bare results raises token use 12.9%. Stronger models use fewer tokens under the protocol (Qwen3-32B uses 21.1% fewer than Qwen3-8B) while gaining 4.2 accuracy points, because they stop echoing reasoning into shared history. Confidence: high. Source: https://arxiv.org/abs/2606.05304, abstract and Sections 5.1-5.3.
  - C3c. CacheBack (2609.32046, 2026): receiver-conditioned KV-cache transfer instead of text removes 75% of the state a receiving agent would otherwise get, raising accuracy 14.7 points and cutting median latency 3.2x on FanOutQA. Confidence: medium-high (single benchmark, n=50 concurrent tasks, training-free method). Source: https://arxiv.org/abs/2609.32046, abstract.
  - C3d. Latent Cache Flow (2605.22863, 2026): model-to-model KV transfer with a 13MB adapter beats a 956MB baseline; for differing contexts it lifts F1 7.5% and exact match 23% while running 8.5x faster than text communication. Confidence: medium (early experiments, self-described). Source: https://arxiv.org/abs/2605.22863, abstract.
  - C3e. Brevity constraints (2604.00025, 2026): on 7.7% of benchmark problems larger models lose to smaller ones by 28.4 points through overelaboration; constraining them to brief responses raises accuracy 26 points and can reverse the size hierarchy. Confidence: medium-high (31 models, 1,485 problems, three contamination tests). Source: https://arxiv.org/abs/2604.00025, abstract.

  ### C4. Tables and documents

  - C4a. LTEM (2610.29188, 2026): for tabular content, a minimal markdown extension matches HTML accuracy at lower token cost than HTML and LaTeX, with far fewer invalid responses than LaTeX; plain markdown and CSV are cheapest but cannot express merged cells and multi-level headers. Confidence: high (1,089-table controlled benchmark, 5 models). Source: https://arxiv.org/abs/2610.29188, abstract.

  ## D. Synthesis for the agent layer (SPEC-035 O-02)

  1. Cheapest form, tokens: stable terse records (pipe, compact markdown, or YAML) for anything agents save or hand off; prose only where reasoning must survive. Measured spread: 78-122 tokens vs 168 for pretty JSON (B1-B3); 38.7-72.7% savings from message protocols (C3a, C3b).
  2. Cheapest form, errors: one fixed form, written the same way every time. Format variance alone costs a median 7.5 accuracy points (C2c); structured output taxes reasoning unless the model reasons first and formats second (C2a, C2b). Compass agents mostly run closed models, so the tax is smaller for them than the papers' open-model averages, but the fix (decoupling) is free.
  3. Do not compress saved state with token-pruning compressors: they break structure and raise hallucination (C1d, C1e). Compress only long retrieved context, at 2x-5x, where it can even add accuracy (C1b).
  4. Biggest measured lever remains Compass-internal: load less (A1, A2), cap echo (A3, A4), keep fixed text byte-identical (A5, A7). A 90-token-per-record syntax saving is real but small next to a 27k-35k first-request rewrite (A7).
  5. Watch the frontier: receiver-conditioned and KV-cache agent communication report 3.2x-8.5x latency wins with accuracy gains (C3c, C3d), but both require model-level support no current harness exposes; treat as out of scope for the translation step, revisit if the host adds it.

  ## Gaps

  - B is one content sample, one tokenizer (cl100k_base), no accuracy probe. The planned trial of the same content in several forms, with a downstream task graded, is still needed; these numbers size only the token half.
  - No paper directly measures JSON vs YAML vs markdown as *saved agent state* with downstream task accuracy; the closest evidence combines format-restriction studies (C2a, C2b, output side) and format-sensitivity (C2c, input side). Transfer to the save layer is inferred, not measured.
  - Compression papers measure retrieved-context and benchmark prompts, not inter-agent handoffs; C1d and C1e failure modes on structured content are the only direct evidence against compressing saved state.
  - CacheBack and Latent Cache Flow are single-paper, recent results with no independent replication found.
  - A6 (chars per token) is unresolved inside Compass's own measurements (2.74-2.84 vs 4.0), so all char-to-token arithmetic carries that uncertainty.
  - Compass's summaries measure where tokens go but not error rates per form; no Compass measurement ties a format choice to a defect or fix-loop count.
  - The 2023-2026 window excludes earlier agent communication language work (KQML, FIPA-ACL) except as referenced by C3a; nothing in the window benchmarks those classical formats against modern terse text.

