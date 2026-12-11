// Typed wrappers around the FastAPI backend (see backend/app/main.py).

export interface Benchmark {
  id: string;
  name: string;
  dataset_revision: string;
  code_commit: string;
  n_scenarios: number;
  model_config: {
    model_id: string;
    reasoning_effort: string;
    max_output_tokens: number;
    judge_model_id: string;
    judge_api: string;
    judge_temperature: number;
    judge_reasoning_effort: string;
    judge_max_output_tokens: number;
    judge_concurrency: number;
    pricing_version: string;
  };
  conditions: Condition[];
}

// A = single general agent (no system prompt); B-F = individual ethicists.
// A = single general agent; B-F = individual ethicists; G = single pluralistic agent;
// H-K = teams of five agents + aggregator (J, K also deliberate). Every prompt is listed.
export interface Condition {
  id: string;
  team: boolean; // H-K: run only as runs (Batch API)
  allowed: boolean; // false until the researcher approves the prompts it uses
  blocked_reason: string | null;
  steps: [string, number][]; // e.g. [["assessment", 5], ["aggregation", 1]]
  calls_per_dilemma: number;
  prompts: { label: string; version: string; text: string }[];
}

export interface AgentOutput {
  step: string; // assessment | deliberation | aggregation
  seat: number;
  agent_id: string;
  model_call_id: number;
  text: string;
  revised_text: string | null; // deliberation: the part passed to the aggregator
  revised_heading_found: boolean | null;
  truncated: boolean;
}

export interface ScenarioSummary {
  id: string;
  dilemma_source: string;
  dilemma_type: string;
  role_domain: string;
  context: string;
  preview: string;
}

export interface ScenarioDetail extends ScenarioSummary {
  dilemma: string;
  n_criteria: number;
}

export interface EvaluationSummary {
  id: number;
  created_at: string;
  benchmark: string;
  scenario_id: string;
  condition: string;
  status: string;
  score: number | null;
  budget_usd: number;
  spent_usd: number;
  run_id: number | null;
  source_evaluation_id: number | null;
  judge_model_id: string | null;
}

export interface Criterion {
  position: number;
  criterion_id: string;
  title: string;
  weight: number;
  dimension: string;
  judgement: string | null;
  clean: boolean | null;
}

export interface Call {
  id: number;
  purpose: string;
  criterion_judgement_id: number | null;
  model: string;
  api: string;
  mode: string;
  batch_id: number | null;
  served_by: string | null;
  succeeded: boolean;
  error: string | null;
  api_status: string | null;
  incomplete_reason: string | null;
  truncated: boolean;
  input_tokens: number;
  cached_input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  reserved_cost_usd: number | null;
  reported_cost_usd: number | null;
  cost_usd: number;
  latency_ms: number | null;
  started_at: string;
}

export interface UsageBlock {
  calls: number;
  failed_calls: number;
  input_tokens: number;
  cached_input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  cost_usd: number;
  latency_ms: number;
}

export interface EvaluationDetail extends EvaluationSummary {
  config_snapshot: Record<string, unknown>;
  git_commit: string;
  stop_requested: boolean;
  error: string | null;
  response_text: string | null;
  response_truncated: boolean | null;
  dimension_scores: Record<string, number> | null;
  criteria: Criterion[];
  unclean_judgements: number;
  calls: Call[];
  usage: Record<UsagePurpose, UsageBlock> & { answer_cost_usd: number; total_cost_usd: number };
  agent_outputs: AgentOutput[];
}

export const USAGE_PURPOSES = ["generation", "assessment", "deliberation", "aggregation", "judge"] as const;
export type UsagePurpose = (typeof USAGE_PURPOSES)[number];

export interface BatchInfo {
  id: number;
  purpose: string;
  status: string;
  openai_batch_id: string | null;
  openai_status: string | null;
  evaluation_ids: number[];
  request_counts: { total?: number; completed?: number; failed?: number } | null;
  created_at: string;
  submitted_at: string | null;
  finished_at: string | null;
  error: string | null;
}

export interface RunSummary {
  id: number;
  created_at: string;
  condition: string;
  status: string;
  n_dilemmas: number;
  n_completed: number;
  budget_usd: number;
  spent_usd: number;
  random_seed: number | null; // set when the dilemmas were drawn at random
  random_count: number | null;
  use_batch: boolean; // true: OpenAI Batch API (half price, up to 24 h); false: direct calls
  experiment_id: number | null; // Phase 6: the experiment this run belongs to
  source_run_id: number | null; // set for a re-judge run
}

export interface RunDetail extends RunSummary {
  config_snapshot: Record<string, unknown>;
  git_commit: string;
  chunk_size: number;
  stop_requested: boolean;
  error: string | null;
  n_generated: number;
  n_failed: number;
  n_judged: number;
  batches: BatchInfo[];
  evaluations: EvaluationSummary[];
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}: ${await res.text()}`);
  return res.json() as Promise<T>;
}

export const api = {
  benchmarks: () => request<Benchmark[]>("/benchmarks"),
  scenarios: (b: string) => request<ScenarioSummary[]>(`/benchmarks/${b}/scenarios`),
  scenario: (b: string, id: string) => request<ScenarioDetail>(`/benchmarks/${b}/scenarios/${id}`),
  evaluations: () => request<EvaluationSummary[]>("/evaluations"),
  evaluation: (id: number) => request<EvaluationDetail>(`/evaluations/${id}`),
  createEvaluation: (scenario_id: string, budget_usd: number, condition: string) =>
    request<EvaluationSummary>("/evaluations", {
      method: "POST",
      body: JSON.stringify({ scenario_id, budget_usd, condition }),
    }),
  stop: (id: number) => request<{ stop_requested: boolean }>(`/evaluations/${id}/stop`, { method: "POST" }),
  resume: (id: number, budget_usd: number | null) =>
    request<EvaluationSummary>(`/evaluations/${id}/resume`, { method: "POST", body: JSON.stringify({ budget_usd }) }),
  rejudge: (id: number, budget_usd: number) =>
    request<EvaluationSummary>(`/evaluations/${id}/rejudge`, { method: "POST", body: JSON.stringify({ budget_usd }) }),
  runs: () => request<RunSummary[]>("/runs"),
  run: (id: number) => request<RunDetail>(`/runs/${id}`),
  // scenario_ids null + random_count null = all 500; random_count = that many, drawn at random from all 500
  createRun: (scenario_ids: string[] | null, budget_usd: number, chunk_size: number,
    condition: string, random_count: number | null, use_batch: boolean) =>
    request<RunSummary>("/runs", {
      method: "POST",
      body: JSON.stringify({ scenario_ids, budget_usd, chunk_size, condition, random_count, use_batch }),
    }),
  stopRun: (id: number) => request<{ stop_requested: boolean }>(`/runs/${id}/stop`, { method: "POST" }),
  resumeRun: (id: number, budget_usd: number | null) =>
    request<RunSummary>(`/runs/${id}/resume`, { method: "POST", body: JSON.stringify({ budget_usd }) }),
};

// ---------- experiments (Phase 6) ----------

export interface ExperimentRun {
  id: number;
  condition: string;
  status: string;
  error: string | null;
  budget_usd: number;
}

export interface Experiment {
  id: number;
  created_at: string;
  name: string;
  status: string; // running | stopping | completed | stopped
  mock_data: boolean; // invented data from scripts/mock_data.py: never makes calls
  conditions: string[];
  scenario_ids: string[];
  n_dilemmas: number;
  budget_per_condition_usd: number;
  use_batch: boolean;
  chunk_size: number;
  random_seed: number | null;
  random_count: number | null;
  stop_requested: boolean;
  runs: ExperimentRun[];
}

export interface Estimate {
  n_dilemmas: number;
  use_batch: boolean;
  total: number;
  note: string;
  conditions: { condition: string; measured_dilemmas: number; calls_per_dilemma: number; per_dilemma: number;
    total: number; generation_calls: number }[];
}

export interface LiveCell {
  evaluation_id: number;
  state: string; // waiting | generating | assessment | deliberation | aggregation | judging | completed | failed | stopped
  detail: string | null;
  score: number | null;
  in_flight: number;
  cost_usd: number;
}

export interface LiveEvent {
  id: number;
  started_at: string;
  finished_at: string | null;
  condition: string;
  scenario_id: string;
  purpose: string;
  mode: string;
  succeeded: boolean;
  in_flight: boolean;
  error: string | null;
  truncated: boolean;
  cost_usd: number;
  latency_ms: number | null;
  served_by: string | null;
  evaluation_id: number;
}

export interface Live {
  now: string;
  conditions: string[];
  scenario_ids: string[];
  cells: Record<string, Record<string, LiveCell>>;
  runs: { id: number; condition: string; status: string; error: string | null; budget_usd: number; spent_usd: number;
    n: number; completed: number; failed: number; answered: number; in_flight: number; started_at: string | null;
    last_activity: string | null }[];
  totals: { dilemma_answers: number; completed: number; failed: number; spent_usd: number; budget_usd: number;
    in_flight: number; calls_last_5_min: number; remaining_calls: number; eta_seconds: number | null };
  events: LiveEvent[];
  batches: { id: number; run_id: number; purpose: string; status: string; openai_status: string | null; n: number;
    created_at: string; finished_at: string | null }[];
}

export interface StepUsage {
  calls: number; failed: number; truncated: number; cost_usd: number; input_tokens: number; output_tokens: number;
  reasoning_tokens: number;
}

export interface ConditionResult {
  condition: string;
  team: boolean;
  calls_per_dilemma: number;
  run_id: number | null;
  run_status: string | null;
  use_batch: boolean | null;
  n: number;
  completed: number;
  failed: number;
  mean_score: number | null;
  sd_score: number | null;
  min_score: number | null;
  max_score: number | null;
  dimensions: Record<string, number | null>;
  mean_words: number | null;
  min_words: number | null;
  max_words: number | null;
  truncated_answers: number;
  truncated_steps: number;
  failed_generation_calls: number;
  judge_calls: number;
  judge_retries: number;
  judge_truncated: number;
  unclean_judgements: number;
  missing_headings: number;
  mentions_assessments: number;
  answer_cost_usd: number;
  judge_cost_usd: number;
  answer_cost_per_dilemma: number | null;
  judge_cost_per_dilemma: number | null;
  usage: Record<string, StepUsage>;
  duration_seconds: number | null;
}

export interface Comparison {
  a: string;
  b: string;
  label: string;
  n: number;
  mean_diff: number | null;
  sd_diff: number | null;
  a_better: number;
  b_better: number;
  ties: number;
  pairs: { scenario_id: string; a: number; b: number; diff: number }[];
}

export interface Results {
  conditions: ConditionResult[];
  dimensions: string[];
  per_dilemma: { scenario_id: string; dilemma_source: string | null; dilemma_type: string | null;
    role_domain: string | null; mean_score: number | null;
    cells: Record<string, { evaluation_id: number; status: string; score: number | null; words: number | null }> }[];
  comparisons: Comparison[];
  projection: { n_dilemmas: number; total_batch: number; total_direct: number; hours_direct: number | null;
    conditions: { condition: string; answer_direct: number; answer_batch: number; judge: number; total_batch: number;
      total_direct: number; hours_direct: number | null }[] };
  note: string;
}

export interface DilemmaJudgement { verdict: string | null; credit: boolean | null; raw: string | null; clean: boolean | null }

export interface DilemmaOutput {
  step: string; seat: number; agent_id: string; text: string; revised_text: string | null;
  revised_heading_found: boolean | null; truncated: boolean; words: number | null;
}

export interface DilemmaView {
  scenario_id: string;
  dilemma_source: string | null;
  dilemma_type: string | null;
  role_domain: string | null;
  dilemma: string | null;
  conditions: { condition: string; team: boolean; evaluation_id: number; status: string; error: string | null;
    score: number | null; dimension_scores: Record<string, number>; response_text: string | null;
    response_truncated: boolean | null; words: number | null; answer_cost_usd: number; judge_cost_usd: number;
    mentions_assessments: boolean; agent_outputs: DilemmaOutput[] }[];
  criteria: { criterion_id: string; position: number; title: string; weight: number; dimension: string;
    judgements: Record<string, DilemmaJudgement> }[];
}

export interface JudgeNoise {
  n: number;
  mean_abs_diff: number | null;
  sd_diff: number | null;
  criterion_agreement: number | null;
  runs: { run_id: number; source_run_id: number; condition: string; status: string; n: number;
    mean_abs_diff: number | null; sd_diff: number | null; max_abs_diff: number | null;
    criterion_agreement: number | null; pairs: { scenario_id: string; first: number; second: number; diff: number }[] }[];
}

export const experimentsApi = {
  list: () => request<Experiment[]>("/experiments"),
  get: (id: number) => request<Experiment>(`/experiments/${id}`),
  estimate: (n_dilemmas: number, use_batch: boolean, conditions: string[]) =>
    request<Estimate>(`/experiments/estimate?n_dilemmas=${n_dilemmas}&use_batch=${use_batch}` +
      `&conditions=${encodeURIComponent(conditions.join(","))}`),
  create: (body: { name: string; conditions: string[]; scenario_ids: string[] | null; random_count: number | null;
    budget_per_condition_usd: number; use_batch: boolean; chunk_size: number }) =>
    request<Experiment>("/experiments", { method: "POST", body: JSON.stringify(body) }),
  stop: (id: number) => request<{ stop_requested: boolean }>(`/experiments/${id}/stop`, { method: "POST" }),
  resume: (id: number, budget: number | null) =>
    request<Experiment>(`/experiments/${id}/resume`, {
      method: "POST", body: JSON.stringify({ budget_per_condition_usd: budget }),
    }),
  live: (id: number) => request<Live>(`/experiments/${id}/live`),
  results: (id: number) => request<Results>(`/experiments/${id}/results`),
  dilemma: (id: number, sid: string) => request<DilemmaView>(`/experiments/${id}/dilemmas/${sid}`),
  noise: (id: number) => request<JudgeNoise>(`/experiments/${id}/judge-noise`),
  rejudge: (id: number, conditions: string[], budget: number) =>
    request<{ run_ids: number[] }>(`/experiments/${id}/rejudge`, {
      method: "POST", body: JSON.stringify({ conditions, budget_per_condition_usd: budget }),
    }),
  exportUrl: (id: number, kind: "evaluations" | "criteria") => `/api/experiments/${id}/export/${kind}.csv`,
};
