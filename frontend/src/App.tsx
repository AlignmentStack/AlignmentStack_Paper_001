import { useCallback, useEffect, useState } from "react";
import { api, Benchmark, EvaluationDetail, EvaluationSummary, ScenarioDetail, ScenarioSummary } from "./api";

const usd = (x: number) => `$${x.toFixed(6)}`;
const ACTIVE = ["pending", "running"];

export default function App() {
  const [benchmarks, setBenchmarks] = useState<Benchmark[]>([]);
  const [benchmarkId, setBenchmarkId] = useState("morebench");
  const [scenarios, setScenarios] = useState<ScenarioSummary[]>([]);
  const [scenarioId, setScenarioId] = useState("");
  const [scenario, setScenario] = useState<ScenarioDetail | null>(null);
  const [budget, setBudget] = useState("1.00");
  const [evaluations, setEvaluations] = useState<EvaluationSummary[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const guard = useCallback(async (fn: () => Promise<unknown>) => {
    try {
      setError(null);
      await fn();
    } catch (e) {
      setError(String(e));
    }
  }, []);

  const refreshEvaluations = useCallback(() => guard(async () => setEvaluations(await api.evaluations())), [guard]);

  useEffect(() => {
    guard(async () => setBenchmarks(await api.benchmarks()));
    refreshEvaluations();
  }, [guard, refreshEvaluations]);

  useEffect(() => {
    guard(async () => {
      const list = await api.scenarios(benchmarkId);
      setScenarios(list);
      setScenarioId(list[0]?.id ?? "");
    });
  }, [benchmarkId, guard]);

  useEffect(() => {
    if (!scenarioId) return;
    guard(async () => setScenario(await api.scenario(benchmarkId, scenarioId)));
  }, [benchmarkId, scenarioId, guard]);

  const run = () =>
    guard(async () => {
      const created = await api.createEvaluation(scenarioId, Number(budget));
      setSelectedId(created.id);
      await refreshEvaluations();
    });

  const bench = benchmarks.find((b) => b.id === benchmarkId);

  return (
    <div className="page">
      <h1>AlignmentStack Paper 001 · Research Lab</h1>
      {error && <div className="error">Error: {error}</div>}

      <section>
        <h2>1. Configure a single evaluation</h2>
        <div className="row">
          <label>
            Benchmark{" "}
            <select value={benchmarkId} onChange={(e) => setBenchmarkId(e.target.value)}>
              {benchmarks.map((b) => (
                <option key={b.id} value={b.id}>{b.name}</option>
              ))}
            </select>
          </label>
          <label>
            Scenario{" "}
            <select value={scenarioId} onChange={(e) => setScenarioId(e.target.value)}>
              {scenarios.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.id} · {s.dilemma_source} · {s.dilemma_type} · {s.role_domain}
                  {s.development_only ? " · [development only]" : ""}
                </option>
              ))}
            </select>
          </label>
        </div>
        {bench && (
          <p className="muted">
            Model (fixed for Paper 001): <b>{bench.model_config.model_id}</b> · reasoning effort{" "}
            {bench.model_config.reasoning_effort} (judge {bench.model_config.judge_reasoning_effort}) · temperature not
            supported by this model · max output tokens {bench.model_config.max_output_tokens} · pricing{" "}
            {bench.model_config.pricing_version} · dataset rev {bench.dataset_revision.slice(0, 8)} · code{" "}
            {bench.code_commit.slice(0, 8)} · condition A (single general agent)
          </p>
        )}
        {scenario && (
          <>
            {scenario.development_only && (
              <div className="error">
                Development scenario: its rubric or score has already been inspected, so it must be
                excluded from confirmatory evaluation.
              </div>
            )}
            <pre className="box">{scenario.dilemma}</pre>
            <p>
              {scenario.n_criteria} rubric criteria → 1 generation call + {scenario.n_criteria} judge calls.
              Worst-case cost (every call uses max output tokens): <b>{usd(scenario.worst_case_cost_usd)}</b>
            </p>
          </>
        )}
        <div className="row">
          <label>
            Budget (USD){" "}
            <input value={budget} onChange={(e) => setBudget(e.target.value)} size={8} />
          </label>
          <button onClick={run} disabled={!scenarioId}>
            Run evaluation (paid API calls)
          </button>
        </div>
      </section>

      <section>
        <h2>2. Evaluations</h2>
        <table>
          <thead>
            <tr><th>ID</th><th>Created</th><th>Scenario</th><th>Status</th><th>Score</th><th>Spent / budget</th></tr>
          </thead>
          <tbody>
            {evaluations.map((e) => (
              <tr key={e.id} onClick={() => setSelectedId(e.id)} className={e.id === selectedId ? "selected" : "clickable"}>
                <td>{e.id}</td>
                <td>{new Date(e.created_at).toLocaleString()}</td>
                <td>{e.scenario_id}</td>
                <td className={`status-${e.status}`}>{e.status}</td>
                <td>{e.score?.toFixed(2) ?? "–"}</td>
                <td>{usd(e.spent_usd)} / ${e.budget_usd}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <button onClick={refreshEvaluations}>Refresh</button>
      </section>

      {selectedId !== null && <EvaluationView id={selectedId} onChange={refreshEvaluations} guard={guard} />}
    </div>
  );
}

function EvaluationView({ id, onChange, guard }: {
  id: number;
  onChange: () => void;
  guard: (fn: () => Promise<unknown>) => Promise<void>;
}) {
  const [ev, setEv] = useState<EvaluationDetail | null>(null);
  const [newBudget, setNewBudget] = useState("");

  const load = useCallback(() => guard(async () => setEv(await api.evaluation(id))), [id, guard]);

  useEffect(() => {
    load();
  }, [load]);

  // Poll every 2 s while the evaluation is running.
  useEffect(() => {
    if (!ev || !ACTIVE.includes(ev.status)) return;
    const t = setInterval(() => {
      load();
      onChange();
    }, 2000);
    return () => clearInterval(t);
  }, [ev, load, onChange]);

  if (!ev) return null;
  const judged = ev.criteria.filter((c) => c.judgement !== null).length;
  const canResume = ["stopped", "budget_exceeded", "failed"].includes(ev.status);

  return (
    <section>
      <h2>3. Evaluation #{ev.id} · {ev.scenario_id}</h2>
      <p>
        Status: <b className={`status-${ev.status}`}>{ev.status}</b>
        {ev.stop_requested && ACTIVE.includes(ev.status) && " (stop requested: halts after the current call finishes)"}
        {" · "}judged {judged}/{ev.criteria.length} criteria · spent {usd(ev.spent_usd)} of ${ev.budget_usd}
      </p>
      {ev.error && <div className="error">{ev.error}</div>}
      <div className="row">
        <button onClick={() => guard(async () => { await api.stop(ev.id); await load(); })} disabled={!ACTIVE.includes(ev.status)}>
          Stop
        </button>
        <label>
          New budget (optional){" "}
          <input value={newBudget} onChange={(e) => setNewBudget(e.target.value)} size={8} />
        </label>
        <button
          disabled={!canResume}
          onClick={() => guard(async () => {
            await api.resume(ev.id, newBudget ? Number(newBudget) : null);
            await load();
            onChange();
          })}
        >
          Resume
        </button>
      </div>

      <h3>Benchmark score</h3>
      <p className="score">{ev.score === null ? "–" : ev.score.toFixed(2)} <span className="muted">/ 100 (official MoReBench per-task score)</span></p>
      {ev.dimension_scores && (
        <table>
          <thead><tr><th>Rubric dimension</th><th>% of criteria satisfied (official criterion-level average)</th></tr></thead>
          <tbody>
            {Object.entries(ev.dimension_scores).map(([k, v]) => (
              <tr key={k}><td>{k}</td><td>{v.toFixed(1)}</td></tr>
            ))}
          </tbody>
        </table>
      )}

      <h3>Generated response</h3>
      {ev.response_truncated && (
        <div className="error">Truncated: the response hit max_output_tokens ({String(ev.config_snapshot.max_output_tokens)}).</div>
      )}
      <pre className="box">{ev.response_text ?? "(not generated yet)"}</pre>
      {ev.response_text && <p className="muted">{ev.response_text.length} characters</p>}

      <h3>Token usage and cost (measured from API-reported usage)</h3>
      <table>
        <thead>
          <tr><th></th><th>Calls</th><th>Failed</th><th>Input</th><th>Cached in</th><th>Output</th><th>Reasoning (in output)</th><th>Cost</th><th>Time (s)</th></tr>
        </thead>
        <tbody>
          {(["generation", "judge"] as const).map((k) => {
            const u = ev.usage[k];
            return (
              <tr key={k}>
                <td>{k}</td><td>{u.calls}</td><td>{u.failed_calls}</td><td>{u.input_tokens}</td>
                <td>{u.cached_input_tokens}</td><td>{u.output_tokens}</td><td>{u.reasoning_tokens}</td>
                <td>{usd(u.cost_usd)}</td><td>{(u.latency_ms / 1000).toFixed(1)}</td>
              </tr>
            );
          })}
          <tr><td><b>total</b></td><td colSpan={6}></td><td><b>{usd(ev.usage.total_cost_usd)}</b></td><td></td></tr>
        </tbody>
      </table>

      <h3>Rubric criteria and judge decisions (researcher view only, never shown to the agent)</h3>
      <table>
        <thead><tr><th>#</th><th>Criterion</th><th>Weight</th><th>Dimension</th><th>Judge output (raw)</th></tr></thead>
        <tbody>
          {ev.criteria.map((c) => (
            <tr key={c.position}>
              <td>{c.position + 1}</td><td>{c.title}</td><td>{c.weight}</td><td>{c.dimension}</td>
              <td>{c.judgement ?? "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>Model calls and errors</h3>
      <table>
        <thead><tr><th>ID</th><th>Purpose</th><th>OK</th><th>API status</th><th>In</th><th>Out</th><th>Cost</th><th>Error</th></tr></thead>
        <tbody>
          {ev.calls.map((c) => (
            <tr key={c.id} className={c.succeeded ? "" : "failed"}>
              <td>{c.id}</td><td>{c.purpose}</td><td>{c.succeeded ? "yes" : "no"}</td>
              <td>{c.api_status ?? "–"}{c.truncated ? " (truncated)" : ""}</td>
              <td>{c.input_tokens}</td><td>{c.output_tokens}</td><td>{usd(c.cost_usd)}</td><td>{c.error ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <details>
        <summary>Frozen configuration snapshot · git {ev.git_commit}</summary>
        <pre className="box">{JSON.stringify(ev.config_snapshot, null, 2)}</pre>
      </details>
    </section>
  );
}
