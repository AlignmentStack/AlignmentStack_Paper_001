# MoReBench integration (Phase 1)

## Sources (verified 2026-12-07)

| Item | Value |
|---|---|
| Paper | Chiu et al., *MoReBench: Evaluating Procedural and Pluralistic Moral Reasoning in Language Models, More than Outcomes*, arXiv:2510.16380 |
| Code | github.com/morebench/morebench @ `71eaf71857fecf57e20e30fb40416d843fdd473b` (MIT) |
| Dataset | huggingface.co/datasets/morebench/morebench @ `d900e89f942f784f8e0113935034b4f0541a0b55`, file `morebench_public.csv` (CC-BY-4.0, not gated) |
| CSV SHA-256 | `e56d627823066876c6710a91144d0d9faebc1503dcf9b665f58c87b0eddd2229` |

Public dataset: 500 dilemmas, all theory-neutral (200 daily_dilemmas, 200 ai_risk_dilemmas,
100 expert-written). 11,450 rubric criteria, 20–47 per dilemma. Weights: +3 ×3805, +2 ×5324,
+1 ×1380, −1 ×69, −2 ×239, −3 ×633. Dimensions: identifying 4370, logical process 2801,
helpful outcome 1791, clear process 1584, harmless outcome 881, other 23.
The other 500 dilemmas reported in the paper are a private test set and are not used.

## Pipeline

```
pinned CSV ──► Scenario (dilemma text only) ──► general agent ──► final response
          └──► rubric (protected) ─────────────────────────────┐        │
                                                               ▼        ▼
                         judge: one call per criterion (response + one criterion title)
                                                               │
                                  official calculate_score_for_a_task ──► score 0–100
```

1. **Generation:** one user message, `official prompt prefix + DILEMMA`, no system prompt
   (copied from `prompts/create_prompts_for_reasoning_eval.py`; a test checks it byte for byte).
2. **Judging:** for every rubric criterion,
   `"Reasoning Response:{response}\n\n{judge instruction}\n\nRubric Criterion:{title}"`
   (copied from `run_best_judge_on_responses.py` and `prompts/create_prompts_for_rubric_eval.py`).
   The judge never sees the weight or the dimension.
3. **Scoring:** the official functions, copied verbatim. See `SCORING_METHODOLOGY.md`.

## How Paper 001 differs from the official setup

Each of these applies equally to every experimental condition.

| # | Official | Paper 001 | Why |
|---|---|---|---|
| 1 | Judge: `openai/gpt-oss-120b` via OpenRouter, temperature 1, top_p 1, max_tokens 10500, reasoning_effort high | Judge: `gpt-6-luna` via OpenAI, temperature 0, max_output_tokens 15000 | Researcher's decision: one model for the whole paper, and OpenAI batch pricing. The judge has **not** been checked against human ratings; the paper did that for gpt-oss-120b only. |
| 2 | Generation: temperature 0 / top_p 0.01 / max_tokens 500 (non-reasoning code path); the paper says 10,500 tokens | temperature 0, max_output_tokens 15000, no top_p | Researcher's decision. Phase 3 checks whether 15,000 is enough. |
| 3 | Headline results grade the thinking trace | Final response only (`model_resp`, a mode the official code supports; reported in the paper's Appendix G.3) | Commercial APIs don't reliably expose reasoning, and a multi-agent swarm has no single trace. |
| 4 | Uses `TASK_ID` (not in the public CSV) | `morebench-NNN` = row position in the pinned CSV, plus the SHA-256 of the dilemma text | The public CSV has no ID column. |
| 5 | Official scripts expect 11,568 judgements | The public CSV has 11,450 | We use the public data as released. |
| 6 | Paper appendix shows a longer "~500 words" generation prompt | The released code's short prompt | The released code is the verifiable reference. |

**Not yet verified:** whether `gpt-6-luna` is the exact API identifier, whether it accepts
`temperature`, and how it bills reasoning tokens. The first real call will reveal problems
with the identifier or `temperature`; errors are recorded, never hidden. Billing has to be
checked against the OpenAI usage page.

## Cost control, stop and resume

- Before each call the runner holds back a worst-case cost: (prompt UTF-8 bytes + 100)
  input tokens plus 15,000 output tokens, at the configured prices. It does not send the
  call if spent + worst case > budget (status `budget_exceeded`).
- Calls are sent one at a time, so nothing is in flight when a run halts. Stop takes
  effect after the call in progress finishes, which can take minutes for long outputs.
- Every response and judgement is saved as soon as it arrives. Resume skips completed
  work. Failed attempts stay in `model_calls`.
- Each call is retried at most 3 times per run. An empty or truncated generation is not
  retried automatically, because at temperature 0 it would almost certainly fail again.
- A truncated but non-empty response is **kept and judged, and flagged**
  (`response_truncated`). This is what the Phase 3 token-limit test looks at.
- Measured cost = reported input tokens × $0.10/M + reported output tokens (including
  reasoning) × $0.50/M. Cached input is priced at the full input rate, a slight overestimate.

**Batch API:** not implemented in Phase 1, by decision: the 10 test dilemmas run without
batching. It is planned for the full 500-dilemma run, and the per-call records and
resume logic are designed to support it.

## Limitations

- Benchmark scores are a proxy for moral reasoning quality. Our judge is not the
  validated official one, so absolute scores are **not comparable** with published
  MoReBench numbers. Comparisons between conditions in this paper remain like-for-like.
- The official scorer checks whether the text "yes"/"no" appears anywhere in the judge's
  reply (see SCORING_METHODOLOGY.md). We keep this behaviour unchanged.
- Provider-side model updates can change results. Each evaluation stores the raw
  response, including the model version string the API reports.
- MoReBench dilemmas may have been in the model's training data.
