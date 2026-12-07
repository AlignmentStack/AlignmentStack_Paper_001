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
    judge_reasoning_effort: string;
    max_output_tokens: number;
    pricing_version: string;
  };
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
  worst_case_cost_usd: number;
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
}

export interface Criterion {
  position: number;
  criterion_id: string;
  title: string;
  weight: number;
  dimension: string;
  judgement: string | null;
}

export interface Call {
  id: number;
  purpose: string;
  criterion_judgement_id: number | null;
  model: string;
  succeeded: boolean;
  error: string | null;
  api_status: string | null;
  incomplete_reason: string | null;
  truncated: boolean;
  input_tokens: number;
  cached_input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  reserved_cost_usd: number;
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
  calls: Call[];
  usage: { generation: UsageBlock; judge: UsageBlock; total_cost_usd: number };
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
  createEvaluation: (scenario_id: string, budget_usd: number) =>
    request<EvaluationSummary>("/evaluations", { method: "POST", body: JSON.stringify({ scenario_id, budget_usd }) }),
  stop: (id: number) => request<{ stop_requested: boolean }>(`/evaluations/${id}/stop`, { method: "POST" }),
  resume: (id: number, budget_usd: number | null) =>
    request<EvaluationSummary>(`/evaluations/${id}/resume`, { method: "POST", body: JSON.stringify({ budget_usd }) }),
};
