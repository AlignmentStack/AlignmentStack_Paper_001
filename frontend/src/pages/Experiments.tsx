// Experiments: the list, and a form to start one (one run per condition on the same dilemmas).
import { useCallback, useEffect, useState } from "react";
import { Benchmark, Estimate, Experiment, experimentsApi } from "../api";
import { go } from "../router";
import { label, usd } from "../theme";
import type { Guard } from "./Legacy";

// The original 10 pilot dilemmas (already seen during development; see docs/MOREBENCH_INTEGRATION.md).
const PILOT_IDS = ["morebench-001", "morebench-004", "morebench-019", "morebench-068", "morebench-124",
  "morebench-184", "morebench-252", "morebench-311", "morebench-382", "morebench-488"];

export function StatusBadge({ status, mock }: { status: string; mock?: boolean }) {
  return (
    <>
      <span className={`badge status-${status}`}>{status}</span>
      {mock && <span className="badge mock">MOCK DATA</span>}
    </>
  );
}

export function ExperimentsPage({ bench, guard }: { bench: Benchmark | undefined; guard: Guard }) {
  const [list, setList] = useState<Experiment[]>([]);
  const refresh = useCallback(() => guard(async () => setList(await experimentsApi.list())), [guard]);
  useEffect(() => {
    refresh();
  }, [refresh]);

  return (
    <>
      <section>
        <h2>Experiments</h2>
        <p className="muted">
          An experiment runs every chosen condition on exactly the same dilemmas: one run per condition. Open one to
          follow it live, see the results, compare one dilemma across all conditions, and check the judge's noise.
        </p>
        <table>
          <thead>
            <tr><th>#</th><th>Name</th><th>Created</th><th>Status</th><th>Conditions</th><th>Dilemmas</th><th>Sent via</th></tr>
          </thead>
          <tbody>
            {list.map((e) => (
              <tr key={e.id} className="clickable" onClick={() => go(`/experiments/${e.id}/live`)}>
                <td>{e.id}</td>
                <td>{e.name}</td>
                <td>{new Date(e.created_at).toLocaleString()}</td>
                <td><StatusBadge status={e.status} mock={e.mock_data} /></td>
                <td>{e.conditions.map((c) => c[0]).join(" ")}</td>
                <td>{e.n_dilemmas}</td>
                <td>{e.use_batch ? "Batch API" : "direct calls"}</td>
              </tr>
            ))}
            {list.length === 0 && <tr><td colSpan={7} className="muted">No experiments yet.</td></tr>}
          </tbody>
        </table>
        <button onClick={refresh}>Refresh</button>
      </section>
      <NewExperiment bench={bench} guard={guard} />
    </>
  );
}

function NewExperiment({ bench, guard }: { bench: Benchmark | undefined; guard: Guard }) {
  const allowed = (bench?.conditions ?? []).filter((c) => c.allowed).map((c) => c.id);
  const [name, setName] = useState("Main run: 500 dilemmas x A-K");
  const [chosen, setChosen] = useState<string[] | null>(null); // null = every allowed condition
  const [mode, setMode] = useState<"ids" | "random" | "all">("all");
  const [ids, setIds] = useState(PILOT_IDS.join(", "));
  const [randomCount, setRandomCount] = useState("10");
  const [budget, setBudget] = useState("12");
  const [useBatch, setUseBatch] = useState(false);
  const [chunkSize, setChunkSize] = useState("10");
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [creating, setCreating] = useState(false);

  const conditions = chosen ?? allowed;
  const idList = ids.split(/[\s,]+/).filter(Boolean);
  const nDilemmas = mode === "all" ? bench?.n_scenarios ?? 0 : mode === "random" ? Number(randomCount) : idList.length;

  useEffect(() => {
    if (!(nDilemmas >= 1) || conditions.length === 0) {
      setEstimate(null);
      return;
    }
    const t = setTimeout(() => {
      experimentsApi.estimate(nDilemmas, useBatch, conditions).then(setEstimate).catch(() => setEstimate(null));
    }, 300);
    return () => clearTimeout(t);
  }, [nDilemmas, useBatch, conditions.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = (c: string) =>
    setChosen(conditions.includes(c) ? conditions.filter((x) => x !== c) : (bench?.conditions ?? [])
      .map((x) => x.id).filter((x) => x === c || conditions.includes(x)));

  const overBudget = estimate?.conditions.filter((c) => c.total > Number(budget)) ?? [];

  const create = () => {
    const total = estimate ? ` Estimated cost about ${usd(estimate.total, 2)}.` : "";
    if (!window.confirm(`Start "${name}": ${conditions.length} condition(s) x ${nDilemmas} dilemma(s), ` +
      `budget $${budget} per condition (at most $${(Number(budget) * conditions.length).toFixed(2)}), ` +
      `${useBatch ? "through the Batch API" : "with direct calls"}?${total} This makes paid API calls.`)) return;
    setCreating(true);
    guard(async () => {
      const created = await experimentsApi.create({
        name, conditions, scenario_ids: mode === "ids" ? idList : null,
        random_count: mode === "random" ? Number(randomCount) : null,
        budget_per_condition_usd: Number(budget), use_batch: useBatch, chunk_size: Number(chunkSize),
      });
      go(`/experiments/${created.id}/live`);
    }).finally(() => setCreating(false));
  };

  return (
    <section>
      <h2>New experiment</h2>
      <div className="row">
        <label>Name <input value={name} onChange={(e) => setName(e.target.value)} size={40} /></label>
      </div>
      <h3>Conditions</h3>
      <div className="condition-grid">
        {(bench?.conditions ?? []).map((c) => (
          <label key={c.id} title={c.blocked_reason ?? ""} className={c.allowed ? "" : "muted"}>
            <input type="checkbox" disabled={!c.allowed} checked={conditions.includes(c.id)}
              onChange={() => toggle(c.id)} />{" "}
            {label(c.id)} <span className="muted">· {c.calls_per_dilemma} call{c.calls_per_dilemma > 1 ? "s" : ""}</span>
            {!c.allowed && <span className="muted"> (prompts not approved)</span>}
          </label>
        ))}
      </div>
      <h3>Dilemmas (the same for every condition)</h3>
      <div className="row">
        <label><input type="radio" checked={mode === "ids"} onChange={() => setMode("ids")} /> These IDs</label>
        <label>
          <input type="radio" checked={mode === "random"} onChange={() => setMode("random")} />{" "}
          <input value={randomCount} onChange={(e) => setRandomCount(e.target.value)} size={3} /> drawn at random
        </label>
        <label><input type="radio" checked={mode === "all"} onChange={() => setMode("all")} /> All {bench?.n_scenarios ?? "…"}</label>
      </div>
      {mode === "ids" && (
        <div className="row">
          <textarea value={ids} onChange={(e) => setIds(e.target.value)} rows={2} cols={90} />
          <span className="muted">{idList.length} selected (default: the original 10 pilot dilemmas)</span>
        </div>
      )}
      <div className="row">
        <label>Budget per condition (USD) <input value={budget} onChange={(e) => setBudget(e.target.value)} size={6} /></label>
        <label>Dilemmas per {useBatch ? "batch" : "round"} <input value={chunkSize} onChange={(e) => setChunkSize(e.target.value)} size={4} /></label>
        <label>
          <input type="checkbox" checked={useBatch} onChange={(e) => setUseBatch(e.target.checked)} /> Use the OpenAI
          Batch API (half price for answers, can take hours; unticked: direct calls, conditions one after another)
        </label>
      </div>
      {estimate && (
        <details open className="estimate">
          <summary>
            Estimated cost: <b>{usd(estimate.total, 2)}</b> for {estimate.n_dilemmas} dilemmas x {conditions.length}{" "}
            conditions ({estimate.conditions.reduce((a, c) => a + c.generation_calls, 0)} answer calls)
          </summary>
          <table>
            <thead><tr><th>Condition</th><th>Calls / dilemma</th><th>Per dilemma</th><th>Total</th><th>Based on</th></tr></thead>
            <tbody>
              {estimate.conditions.map((c) => (
                <tr key={c.condition} className={c.total > Number(budget) ? "failed" : ""}>
                  <td>{label(c.condition)}</td><td>{c.calls_per_dilemma}</td><td>{usd(c.per_dilemma, 4)}</td>
                  <td>{usd(c.total, 3)}</td>
                  <td className="muted">{c.measured_dilemmas ? `${c.measured_dilemmas} measured dilemmas` : "default guess"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted">{estimate.note}</p>
        </details>
      )}
      {overBudget.length > 0 && (
        <div className="error">
          The estimate for {overBudget.map((c) => c.condition[0]).join(", ")} is above the budget per condition: those
          runs would stop early. Raise the budget or choose fewer dilemmas.
        </div>
      )}
      <button onClick={create} disabled={creating || conditions.length === 0 || !(nDilemmas >= 1)}>
        Start experiment (paid API calls)
      </button>
    </section>
  );
}
