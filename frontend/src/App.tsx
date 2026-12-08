import { useCallback, useEffect, useState } from "react";
import {
  AgentOutput, api, Benchmark, EvaluationDetail, EvaluationSummary, RunDetail, RunSummary, ScenarioDetail,
  ScenarioSummary, USAGE_PURPOSES,
} from "./api";

const usd = (x: number) => `$${x.toFixed(6)}`;
const ACTIVE = ["pending", "running"];

export default function App() {
  const [benchmarks, setBenchmarks] = useState<Benchmark[]>([]);
  const [benchmarkId, setBenchmarkId] = useState("morebench");
  const [scenarios, setScenarios] = useState<ScenarioSummary[]>([]);
  const [scenarioId, setScenarioId] = useState("");
  const [scenario, setScenario] = useState<ScenarioDetail | null>(null);
  const [budget, setBudget] = useState("1.00");
  const [condition, setCondition] = useState("A_single_general_agent");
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
      const created = await api.createEvaluation(scenarioId, Number(budget), condition);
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
                </option>
              ))}
            </select>
          </label>
        </div>
        {bench && (
          <p className="muted">
            Agent: <b>{bench.model_config.model_id}</b> (OpenAI) · reasoning effort {bench.model_config.reasoning_effort}{" "}
            · temperature not supported · max output tokens {bench.model_config.max_output_tokens}
            <br />
            Judge: <b>{bench.model_config.judge_model_id}</b> ({bench.model_config.judge_api}) · temperature{" "}
            {bench.model_config.judge_temperature} · reasoning effort {bench.model_config.judge_reasoning_effort} · max
            output tokens {bench.model_config.judge_max_output_tokens} · {bench.model_config.judge_concurrency} calls at
            once
            <br />
            Pricing {bench.model_config.pricing_version} · dataset rev {bench.dataset_revision.slice(0, 8)} · code{" "}
            {bench.code_commit.slice(0, 8)}
          </p>
        )}
        <ConditionPicker bench={bench} value={condition} onChange={setCondition} singleOnly />
        {scenario && (
          <>
            <pre className="box">{scenario.dilemma}</pre>
            <p>
              {scenario.n_criteria} rubric criteria → 1 generation call + {scenario.n_criteria} judge calls. The run
              stops sending new calls once the money spent reaches the budget.
            </p>
          </>
        )}
        <div className="row">
          <label>
            Budget (USD){" "}
            <input value={budget} onChange={(e) => setBudget(e.target.value)} size={8} />
          </label>
          <button onClick={run} disabled={!scenarioId || !isAllowed(bench, condition)}>
            Run evaluation (paid API calls)
          </button>
        </div>
      </section>

      <RunsSection bench={bench} guard={guard} onSelectEvaluation={setSelectedId} />

      <section>
        <h2>3. Single evaluations and re-judges</h2>
        <table>
          <thead>
            <tr><th>ID</th><th>Created</th><th>Scenario</th><th>Condition</th><th>Judge</th><th>Status</th><th>Score</th><th>Spent / budget</th></tr>
          </thead>
          <tbody>
            {evaluations.map((e) => (
              <tr key={e.id} onClick={() => setSelectedId(e.id)} className={e.id === selectedId ? "selected" : "clickable"}>
                <td>{e.id}</td>
                <td>{new Date(e.created_at).toLocaleString()}</td>
                <td>{e.scenario_id}{e.source_evaluation_id !== null ? ` (re-judge of #${e.source_evaluation_id})` : ""}</td>
                <td>{e.condition}</td>
                <td>{e.judge_model_id ?? "–"}</td>
                <td className={`status-${e.status}`}>{e.status}</td>
                <td>{e.score?.toFixed(2) ?? "–"}</td>
                <td>{usd(e.spent_usd)} / ${e.budget_usd}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <button onClick={refreshEvaluations}>Refresh</button>
      </section>

      {selectedId !== null && (
        <EvaluationView id={selectedId} onChange={refreshEvaluations} guard={guard} onSelect={setSelectedId} />
      )}
    </div>
  );
}

type Guard = (fn: () => Promise<unknown>) => Promise<void>;

const isAllowed = (bench: Benchmark | undefined, condition: string) =>
  bench?.conditions.find((c) => c.id === condition)?.allowed ?? false;

// Choose the experimental condition: A (general agent) or one of the five ethicists (B-F).
function ConditionPicker({ bench, value, onChange, singleOnly = false }: {
  bench: Benchmark | undefined;
  value: string;
  onChange: (condition: string) => void;
  singleOnly?: boolean; // single evaluations cannot run team conditions (H-K)
}) {
  const conditions = (bench?.conditions ?? []).filter((c) => !(singleOnly && c.team));
  const selected = conditions.find((c) => c.id === value);
  return (
    <div>
      <label>
        Condition{" "}
        <select value={value} onChange={(e) => onChange(e.target.value)}>
          {conditions.map((c) => (
            <option key={c.id} value={c.id}>
              {c.id} · {c.calls_per_dilemma} call{c.calls_per_dilemma > 1 ? "s" : ""}/dilemma
              {c.allowed ? "" : " (prompts not yet approved)"}
            </option>
          ))}
        </select>
      </label>
      {selected && !selected.allowed && <div className="error">{selected.blocked_reason}</div>}
      {selected && (
        <details>
          <summary>
            Steps: {selected.steps.map(([step, n]) => `${step} ×${n}`).join(" → ")} · prompts (
            {selected.prompts.length === 0 ? "no system prompt" : selected.prompts.length}) · every agent gets the same
            general prompt + dilemma as its user message
          </summary>
          {selected.prompts.map((p) => (
            <div key={p.label}>
              <b>{p.label}</b> <span className="muted">({p.version})</span>
              <pre className="box">{p.text}</pre>
            </div>
          ))}
        </details>
      )}
    </div>
  );
}

// Team conditions (H-K): every intermediate answer, step by step.
function AgentOutputs({ outputs }: { outputs: AgentOutput[] }) {
  if (outputs.length === 0) return null;
  const steps = ["assessment", "deliberation", "aggregation"].filter((s) => outputs.some((o) => o.step === s));
  return (
    <>
      <h3>Team answers, step by step (the aggregation is the final response)</h3>
      {steps.map((step) => (
        <div key={step}>
          <h4>{step}</h4>
          {outputs.filter((o) => o.step === step).map((o) => (
            <details key={`${o.step}-${o.seat}`}>
              <summary>
                Seat {o.seat + 1} · {o.agent_id} · call #{o.model_call_id} · {o.text.split(/\s+/).length} words
                {o.truncated && " · TRUNCATED"}
                {o.revised_heading_found === false && " · no REVISED ASSESSMENT heading: the whole reply was passed on"}
              </summary>
              <pre className="box">{o.text}</pre>
              {o.revised_text !== null && o.revised_heading_found && (
                <>
                  <b>Revised assessment passed to the aggregator</b>
                  <pre className="box">{o.revised_text}</pre>
                </>
              )}
            </details>
          ))}
        </div>
      ))}
    </>
  );
}

function RunsSection({ bench, guard, onSelectEvaluation }: {
  bench: Benchmark | undefined;
  guard: Guard;
  onSelectEvaluation: (id: number) => void;
}) {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRun, setSelectedRun] = useState<number | null>(null);
  // Which dilemmas: a random sample (the default), all 500, or a list of IDs.
  const [mode, setMode] = useState<"random" | "all" | "ids">("random");
  const [randomCount, setRandomCount] = useState("3");
  const [creating, setCreating] = useState(false);
  const [useBatch, setUseBatch] = useState(true);
  const [customIds, setCustomIds] = useState("");
  const [budget, setBudget] = useState("5.00");
  const [chunkSize, setChunkSize] = useState("50");
  const [condition, setCondition] = useState("A_single_general_agent");

  const refresh = useCallback(() => guard(async () => setRuns(await api.runs())), [guard]);
  useEffect(() => {
    refresh();
  }, [refresh]);

  const ids = customIds.split(/[\s,]+/).filter(Boolean);
  const nDilemmas = mode === "all" ? bench?.n_scenarios ?? 0 : mode === "random" ? Number(randomCount) : ids.length;
  const create = () => {
    if (!window.confirm(`Start a ${condition} run of ${nDilemmas} dilemma(s) with a budget of $${budget}, ` +
      `${useBatch ? "through the Batch API (half price, can take hours)" : "with direct calls (full price, immediate)"}? ` +
      "This makes paid API calls.")) return;
    setCreating(true); // no double starts while the request is in flight
    return guard(async () => {
      const created = await api.createRun(mode === "ids" ? ids : null, Number(budget), Number(chunkSize),
        condition, mode === "random" ? Number(randomCount) : null, useBatch);
      setSelectedRun(created.id);
      await refresh();
    }).finally(() => setCreating(false));
  };

  return (
    <section>
      <h2>2. Runs (many dilemmas: generation through the OpenAI Batch API, then real-time judging)</h2>
      <ConditionPicker bench={bench} value={condition} onChange={setCondition} />
      <div className="row">
        <label>
          <input type="radio" checked={mode === "random"} onChange={() => setMode("random")} />{" "}
          <input value={randomCount} onChange={(e) => setRandomCount(e.target.value)} size={3} /> dilemmas drawn at
          random
        </label>
        <label>
          <input type="radio" checked={mode === "all"} onChange={() => setMode("all")} /> All{" "}
          {bench?.n_scenarios ?? "…"} dilemmas
        </label>
        <label>
          <input type="radio" checked={mode === "ids"} onChange={() => setMode("ids")} /> Only these IDs
        </label>
      </div>
      {mode === "ids" && (
        <div className="row">
          <textarea
            value={customIds}
            onChange={(e) => setCustomIds(e.target.value)}
            rows={2}
            cols={70}
            placeholder="morebench-002, morebench-003, …"
          />
          <span className="muted">{ids.length} selected</span>
        </div>
      )}
      <div className="row">
        <label>
          Budget (USD) <input value={budget} onChange={(e) => setBudget(e.target.value)} size={8} />
        </label>
        <label>
          Dilemmas per {useBatch ? "batch" : "round"}{" "}
          <input value={chunkSize} onChange={(e) => setChunkSize(e.target.value)} size={4} />
        </label>
        <label>
          <input type="checkbox" checked={useBatch} onChange={(e) => setUseBatch(e.target.checked)} /> Use the OpenAI
          Batch API (half price, can take up to 24 h; unticked: direct calls, full price, results right away)
        </label>
        <button onClick={create} disabled={creating || !(nDilemmas >= 1) || !isAllowed(bench, condition)}>
          Start run (paid API calls)
        </button>
      </div>
      <table>
        <thead>
          <tr><th>Run</th><th>Created</th><th>Condition</th><th>Sent via</th><th>Status</th><th>Scored</th><th>Spent / budget</th></tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id} onClick={() => setSelectedRun(r.id)} className={r.id === selectedRun ? "selected" : "clickable"}>
              <td>{r.id}</td>
              <td>{new Date(r.created_at).toLocaleString()}</td>
              <td>{r.condition}</td>
              <td>{r.use_batch ? "batch" : "direct"}</td>
              <td className={`status-${r.status}`}>{r.status}</td>
              <td>{r.n_completed} / {r.n_dilemmas}</td>
              <td>{usd(r.spent_usd)} / ${r.budget_usd}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <button onClick={refresh}>Refresh</button>
      {selectedRun !== null && (
        <RunView id={selectedRun} guard={guard} onChange={refresh} onSelectEvaluation={onSelectEvaluation} />
      )}
    </section>
  );
}

function RunView({ id, guard, onChange, onSelectEvaluation }: {
  id: number;
  guard: Guard;
  onChange: () => void;
  onSelectEvaluation: (id: number) => void;
}) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [newBudget, setNewBudget] = useState("");
  const load = useCallback(() => guard(async () => setRun(await api.run(id))), [id, guard]);

  useEffect(() => {
    load();
  }, [load]);

  // Poll every 5 s while the run is active.
  useEffect(() => {
    if (!run || !ACTIVE.includes(run.status)) return;
    const t = setInterval(() => {
      load();
      onChange();
    }, 5000);
    return () => clearInterval(t);
  }, [run, load, onChange]);

  if (!run) return null;
  const canResume = ["stopped", "budget_exceeded", "failed"].includes(run.status);

  return (
    <div>
      <h3>Run #{run.id} · {run.condition} · {run.use_batch ? "Batch API" : "direct calls"}</h3>
      {run.random_seed !== null && (
        <p className="muted">
          {run.random_count} dilemmas drawn at random from all 500 (seed {run.random_seed}):{" "}
          {run.evaluations.map((e) => e.scenario_id).join(", ")}
        </p>
      )}
      <p>
        Status: <b className={`status-${run.status}`}>{run.status}</b>
        {run.stop_requested && ACTIVE.includes(run.status) && " (stop requested)"} · {run.n_dilemmas} dilemmas ·
        generated {run.n_generated} · judged {run.n_judged} · scored {run.n_completed} · failed {run.n_failed} · spent{" "}
        {usd(run.spent_usd)} of ${run.budget_usd} · {run.chunk_size} per {run.use_batch ? "batch" : "round"}
      </p>
      {run.error && <div className="error">{run.error}</div>}
      <div className="row">
        <button onClick={() => guard(async () => { await api.stopRun(run.id); await load(); })} disabled={!ACTIVE.includes(run.status)}>
          Stop (cancels the batch in progress)
        </button>
        <label>
          New budget (optional) <input value={newBudget} onChange={(e) => setNewBudget(e.target.value)} size={8} />
        </label>
        <button
          disabled={!canResume}
          onClick={() => guard(async () => {
            await api.resumeRun(run.id, newBudget ? Number(newBudget) : null);
            await load();
            onChange();
          })}
        >
          Resume
        </button>
      </div>

      <h3>OpenAI batches (generation; team conditions send one batch per step)</h3>
      <table>
        <thead>
          <tr><th>#</th><th>Step</th><th>Status</th><th>OpenAI batch</th><th>OpenAI status</th><th>Dilemmas</th><th>Done / failed</th><th>Submitted</th><th>Error</th></tr>
        </thead>
        <tbody>
          {run.batches.map((b) => (
            <tr key={b.id} className={b.error ? "failed" : ""}>
              <td>{b.id}</td><td>{b.purpose}</td><td>{b.status}</td><td>{b.openai_batch_id ?? "–"}</td><td>{b.openai_status ?? "–"}</td>
              <td>{b.evaluation_ids.length}</td>
              <td>{b.request_counts ? `${b.request_counts.completed ?? 0} / ${b.request_counts.failed ?? 0}` : "–"}</td>
              <td>{b.submitted_at ? new Date(b.submitted_at).toLocaleString() : "–"}</td>
              <td>{b.error ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>Dilemmas in this run (click to open)</h3>
      <div className="box" style={{ whiteSpace: "normal" }}>
        <table>
          <thead><tr><th>Evaluation</th><th>Scenario</th><th>Status</th><th>Score</th><th>Spent</th></tr></thead>
          <tbody>
            {run.evaluations.map((e) => (
              <tr key={e.id} className="clickable" onClick={() => onSelectEvaluation(e.id)}>
                <td>{e.id}</td><td>{e.scenario_id}</td><td className={`status-${e.status}`}>{e.status}</td>
                <td>{e.score?.toFixed(2) ?? "–"}</td><td>{usd(e.spent_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <details>
        <summary>Frozen configuration snapshot · git {run.git_commit}</summary>
        <pre className="box">{JSON.stringify(run.config_snapshot, null, 2)}</pre>
      </details>
    </div>
  );
}

function EvaluationView({ id, onChange, guard, onSelect }: {
  id: number;
  onChange: () => void;
  guard: Guard;
  onSelect: (id: number) => void;
}) {
  const [ev, setEv] = useState<EvaluationDetail | null>(null);
  const [newBudget, setNewBudget] = useState("");
  const [rejudgeBudget, setRejudgeBudget] = useState("0.50");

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
  const canResume = ev.run_id === null && ["stopped", "budget_exceeded", "failed"].includes(ev.status);

  return (
    <section>
      <h2>4. Evaluation #{ev.id} · {ev.scenario_id} · {ev.condition}</h2>
      {ev.run_id !== null && <p className="muted">Part of run #{ev.run_id}: use the run's Stop and Resume.</p>}
      {ev.source_evaluation_id !== null && (
        <p className="muted">
          Re-judge: the response was copied from evaluation #{ev.source_evaluation_id}, not generated again.
        </p>
      )}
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
      {ev.response_text && (
        <div className="row">
          <label>
            Re-judge budget <input value={rejudgeBudget} onChange={(e) => setRejudgeBudget(e.target.value)} size={6} />
          </label>
          <button
            onClick={() => guard(async () => {
              const created = await api.rejudge(ev.id, Number(rejudgeBudget));
              onChange();
              onSelect(created.id);
            })}
          >
            Re-judge this response with the current judge (paid API calls)
          </button>
        </div>
      )}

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

      {typeof ev.config_snapshot.ethicist_system_prompt === "string" && (
        <details>
          <summary>Agent system prompt ({String(ev.config_snapshot.ethicist_system_prompt_version)}), as recorded</summary>
          <pre className="box">{ev.config_snapshot.ethicist_system_prompt}</pre>
        </details>
      )}
      {typeof ev.config_snapshot.pluralistic_system_prompt === "string" && (
        <details>
          <summary>Agent system prompt ({String(ev.config_snapshot.pluralistic_system_prompt_version)}), as recorded</summary>
          <pre className="box">{ev.config_snapshot.pluralistic_system_prompt}</pre>
        </details>
      )}
      <AgentOutputs outputs={ev.agent_outputs} />
      <h3>{ev.agent_outputs.length > 0 ? "Final response (aggregated)" : "Generated response"}</h3>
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
          {USAGE_PURPOSES.filter((k) => ev.usage[k].calls > 0 || k === "judge").map((k) => {
            const u = ev.usage[k];
            return (
              <tr key={k}>
                <td>{k}</td><td>{u.calls}</td><td>{u.failed_calls}</td><td>{u.input_tokens}</td>
                <td>{u.cached_input_tokens}</td><td>{u.output_tokens}</td><td>{u.reasoning_tokens}</td>
                <td>{usd(u.cost_usd)}</td><td>{(u.latency_ms / 1000).toFixed(1)}</td>
              </tr>
            );
          })}
          <tr><td>answer (all generation steps)</td><td colSpan={6}></td><td>{usd(ev.usage.answer_cost_usd)}</td><td></td></tr>
          <tr><td><b>total</b></td><td colSpan={6}></td><td><b>{usd(ev.usage.total_cost_usd)}</b></td><td></td></tr>
        </tbody>
      </table>

      <h3>Rubric criteria and judge decisions (researcher view only, never shown to the agent)</h3>
      {ev.unclean_judgements > 0 && (
        <div className="error">
          {ev.unclean_judgements} judge repl{ev.unclean_judgements === 1 ? "y is" : "ies are"} not exactly "yes" or
          "no" (highlighted). The official scorer only checks whether "yes"/"no" appears anywhere in the reply, so check
          these by hand.
        </div>
      )}
      <table>
        <thead><tr><th>#</th><th>Criterion</th><th>Weight</th><th>Dimension</th><th>Judge output (raw)</th></tr></thead>
        <tbody>
          {ev.criteria.map((c) => (
            <tr key={c.position} className={c.clean === false ? "failed" : ""}>
              <td>{c.position + 1}</td><td>{c.title}</td><td>{c.weight}</td><td>{c.dimension}</td>
              <td>{c.judgement ?? "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>Model calls and errors</h3>
      <table>
        <thead><tr><th>ID</th><th>Purpose</th><th>Model</th><th>Mode</th><th>Host</th><th>OK</th><th>API status</th><th>In</th><th>Out</th><th>Cost</th><th>Error</th></tr></thead>
        <tbody>
          {ev.calls.map((c) => (
            <tr key={c.id} className={c.succeeded ? "" : "failed"}>
              <td>{c.id}</td><td>{c.purpose}</td><td>{c.model}</td>
              <td>{c.mode}{c.batch_id !== null ? ` (batch ${c.batch_id})` : ""}</td><td>{c.served_by ?? "–"}</td>
              <td>{c.succeeded ? "yes" : "no"}</td>
              <td>{c.api_status ?? "–"}{c.truncated ? " (truncated)" : ""}</td>
              <td>{c.input_tokens}</td><td>{c.output_tokens}</td><td>{usd(c.cost_usd)}{c.reported_cost_usd !== null ? " (reported)" : ""}</td><td>{c.error ?? ""}</td>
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
