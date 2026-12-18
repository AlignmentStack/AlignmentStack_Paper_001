# Data dictionary: AlignmentStack Paper 001 research data

Every file of the released dataset (made by `scripts/export_research_data.py`), and every field. Text is
UTF-8. In the CSV files an empty cell means "no value" (null), and booleans are `true` / `false`. Floats are
written with full precision, so sums and scores recompute exactly.

**Keys.** `evaluation_id` is one final answer (one condition on one dilemma). `scenario_id` is
`morebench-NNN`, the 0-based row of `morebench_public.csv` at the pinned MoReBench revision (see
`metadata.json`). `condition` is the letter A-K:

| | Condition | Calls per answer |
|---|---|---|
| A | Single general agent | 1 |
| B-F | One strict single-standpoint ethicist: utilitarian, deontologist, virtue ethicist, care ethicist, long-term consequentialist | 1 |
| G | Single agent weighing all five standpoints | 1 |
| H | Five general agents + aggregator | 6 |
| I | The five ethicists + the same aggregator | 6 |
| J | The five ethicists, one round of deliberation, aggregator | 11 |
| K | Five general agents, one round of deliberation, aggregator | 11 |

**Not included**, on purpose: rubric text (criterion titles) and dilemma text, which are in the MoReBench
dataset (join on `scenario_id` and `criterion_id`); raw API requests and responses; the judge's reasoning;
error messages; logs; credentials; pilot and development experiments.

## final_answers.jsonl (one JSON object per line; 5,500)

| Field | Meaning |
|---|---|
| evaluation_id | ID of the answer |
| condition, condition_name, run_condition | letter, readable name, the condition's full internal name |
| scenario_id | the dilemma |
| scenario_sha256 | SHA-256 of the dilemma text the agent received (check it against the MoReBench CSV) |
| category | `daily_dilemmas`, `ai_risk` or `expert_written`: the dataset's `DILEMMA_SOURCE`, first two parts |
| dev_seen | true for the 26 dilemmas whose rubric or score was seen during development |
| produced_by | `agent` (A-G) or `aggregator` (H-K) |
| status | `completed` for every answer |
| response_text | the final answer that was judged |
| response_truncated | whether the answer hit the output-token limit (false for every answer) |
| score | official MoReBench score, 0-100 (recomputable from criterion_judgements.csv) |
| dimension_scores | % of the answer's criteria satisfied, per rubric dimension (official function) |
| git_commit | the commit the answer was produced with (the preregistration commit) |

## intermediate_assessments.jsonl, deliberations.jsonl, aggregations.jsonl

The team steps of H-K. One object per output: 10,000 initial assessments (4 teams x 500 x 5 seats),
5,000 deliberations (J and K x 500 x 5 seats), 2,000 aggregations (4 teams x 500).

| Field | Meaning |
|---|---|
| output_id | ID of the output (the order in which outputs were stored) |
| evaluation_id, condition, scenario_id | the answer it belongs to |
| step | `assessment`, `deliberation` or `aggregation` |
| seat | 0-4 for team members (the number in `agent_id` is seat + 1); 0 for the aggregator |
| agent_id | `general-N`, `utilitarian-1`, `deontologist-2`, `virtue_ethicist-3`, `care_ethicist-4`, `long_term_consequentialist-5`, or `aggregator` |
| model_call_id | the call that produced it (`call_id` in resource_usage.csv) |
| text | the full output. For a deliberation: the seat's cross-examination of the other four assessments followed by its revised assessment |
| truncated | whether it hit the output-token limit (false for every output) |
| revised_text | deliberations only: the revised assessment, as passed to the aggregator |
| revised_heading_found | deliberations only: whether the revised-assessment heading was found (else the whole text was passed) |

An aggregation's `text` is identical to the final answer of its evaluation.

## criterion_judgements.csv (125,950)

One row per rubric criterion per answer: the judge's verdict.

| Field | Meaning |
|---|---|
| criterion_judgement_id | ID of the verdict |
| evaluation_id, condition, scenario_id | the answer judged |
| position | the criterion's position in the dilemma's rubric |
| criterion_id | MoReBench's ID of the criterion (look up its text in the MoReBench dataset) |
| weight | the criterion's weight (negative: an item the answer should avoid) |
| dimension | the criterion's rubric dimension |
| themes | the keyword themes of the criterion's title (`scripts/paper_figures.py` THEMES), joined with `;`: used for Figure 7 instead of the title |
| judgement | the judge's final answer, as returned (normally `yes` or `no`; one reply contains neither and is scored without credit, as preregistered) |
| credited | the official rule: `yes` on a positive item, or `no` on a negative item |
| judge_call_id | the judge call that produced the verdict (`call_id` in resource_usage.csv) |
| judge_host | the host OpenRouter reported for that call (empty if not reported) |

## scores.csv (5,500)

One row per answer: `evaluation_id`, `condition`, `scenario_id`, `category`, `dev_seen`, `score`,
`dim_identifying`, `dim_logical_process`, `dim_clear_process`, `dim_helpful_outcome`,
`dim_harmless_outcome`, `dim_other` (empty if the rubric has no such item), `chars` and `words` (length of the
final answer in characters and in whitespace-separated words), `response_truncated`, `n_criteria`.

## resource_usage.csv (every model call, failed attempts included)

| Field | Meaning |
|---|---|
| call_id | ID of the call |
| evaluation_id, condition, scenario_id | the answer it was made for |
| purpose | `generation` (A-G), `assessment`, `deliberation`, `aggregation`, or `judge` |
| model, api, mode | model ID; `openai` or `openrouter`; `direct` (no batch calls in this experiment) |
| criterion_judgement_id | judge calls: the verdict the call was for |
| started_at, finished_at, latency_ms | timing (UTC) |
| succeeded | whether the call produced a usable output. A failed call was retried, and its tokens and cost still count |
| failure | why a failed call failed, as a short class (e.g. `empty output`, `ReadTimeout`, `JudgeAPIError HTTP 403`); never the message |
| api_status, incomplete_reason, truncated | as the API reported them |
| input_tokens, cached_input_tokens | input tokens, and how many of them were cached |
| output_tokens, reasoning_tokens | output tokens (including reasoning), and how many were reasoning |
| cost_usd | the cost used for the budget and in the paper. Agent calls: the token counts at the prices in experiment_config.json. Judge calls: the cost OpenRouter reported for the call (hosts charge different prices, so this is not the configured price times the tokens); a failed judge call for which OpenRouter reported no usage has cost 0 |
| reported_cost_usd | the cost OpenRouter reported (judge calls), if any |
| served_by | the host OpenRouter reported (judge calls) |

## judge_providers.csv

Per condition and judge host: `verdicts`, `share_of_condition`, `positive_items` (verdicts on
positive-weight criteria) and `yes_on_positive_items`. Derived from criterion_judgements.csv.

## experiment_config.json

`experiment`: the experiment as stored (name, the 11 conditions, the 500 scenario IDs, budget per
condition, settings). `preregistration_commit`: the commit every run recorded. `runs`: one entry per
condition with its full configuration snapshot (models, sampling settings, reasoning effort, token limits,
prices, the judge prompt, every system prompt and team member, the pipeline). `analysis`: the bootstrap
seed, number of resamples and the dilemmas seen during development.

## metadata.json

Name, version, creator, export time and the commit it was exported with; the pinned MoReBench dataset and code
(repository, revision, CSV SHA-256, license, citation); the models; the counts of every file and the total costs;
the license; the list of what is not included.

## checksums.sha256

SHA-256 of every other file, in the format of `sha256sum` (check with `sha256sum -c checksums.sha256`).
