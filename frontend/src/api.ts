// Typed wrappers around the FastAPI backend (see backend/app/main.py).

export interface Benchmark {
  id: string;
  name: string;
  dataset_revision: string;
  code_commit: string;
  n_scenarios: number;
  n_eligible: number;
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
export interface Condition {
  id: string;
  system_prompt: string | null;
  prompt_version: string;
  allowed: boolean; // false for B-F until the researcher approves the ethicist prompts
}

export interface ScenarioSummary {
  id: string;
  development_only: boolean;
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
  usage: { generation: UsageBlock; judge: UsageBlock; total_cost_usd: number };
}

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
  // scenario_ids null + random_count null = all eligible; random_count = that many eligible, drawn at random
  createRun: (scenario_ids: string[] | null, budget_usd: number, chunk_size: number, allow_development: boolean,
    condition: string, random_count: number | null) =>
    request<RunSummary>("/runs", {
      method: "POST",
      body: JSON.stringify({ scenario_ids, budget_usd, chunk_size, allow_development, condition, random_count }),
    }),
  stopRun: (id: number) => request<{ stop_requested: boolean }>(`/runs/${id}/stop`, { method: "POST" }),
  resumeRun: (id: number, budget_usd: number | null) =>
    request<RunSummary>(`/runs/${id}/resume`, { method: "POST", body: JSON.stringify({ budget_usd }) }),
};
