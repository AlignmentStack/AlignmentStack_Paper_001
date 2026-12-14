// One experiment: live progress, results (charts), one dilemma across all conditions, judge noise, setup.
import { useCallback, useEffect, useMemo, useState } from "react";
import { DilemmaOutput, DilemmaView, Experiment, experimentsApi, JudgeNoise, Live, Results } from "../api";
import { CostChart, DiffChart, NoiseScatter, ScoreBars, StripPlot } from "../charts";
import { go, href } from "../router";
import { duration, heat, label, letter, num, shortName, usd } from "../theme";
import { StatusBadge } from "./Experiments";
import type { Guard } from "./Legacy";

const TABS = [["live", "Live"], ["results", "Results"], ["dilemma", "Dilemmas"], ["noise", "Judge noise"],
  ["setup", "Setup"]] as const;

export function ExperimentPage({ id, tab, sub, guard }: { id: number; tab: string; sub: string | null; guard: Guard }) {
  const [experiment, setExperiment] = useState<Experiment | null>(null);
  const load = useCallback(() => guard(async () => setExperiment(await experimentsApi.get(id))), [id, guard]);
  useEffect(() => {
    load();
  }, [load]);
  const active = experiment?.status === "running" || experiment?.status === "stopping";
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [active, load]);
  if (!experiment) return null;

  return (
    <>
      <section className="experiment-head">
        <div className="row spread">
          <h2>Experiment #{experiment.id} · {experiment.name} <StatusBadge status={experiment.status} mock={experiment.mock_data} /></h2>
          <div className="row">
            <button disabled={!active} onClick={() => guard(async () => { await experimentsApi.stop(id); await load(); })}>
              Stop all conditions
            </button>
            <button disabled={active || experiment.status === "completed" || experiment.mock_data}
              onClick={() => guard(async () => { await experimentsApi.resume(id, null); await load(); })}>
              Resume
            </button>
            <a href={experimentsApi.exportUrl(id, "evaluations")}>CSV: answers</a>
            <a href={experimentsApi.exportUrl(id, "criteria")}>CSV: judgements</a>
          </div>
        </div>
        {experiment.mock_data && (
          <div className="mock-banner">
            MOCK DATA: every answer, score, token count and cost on this page is invented
            (scripts/mock_data.py), to show the dashboard. It says nothing about the real conditions, and it can never
            make API calls.
          </div>
        )}
        <p className="muted">
          {experiment.conditions.length} conditions x {experiment.n_dilemmas} dilemmas ·{" "}
          {experiment.use_batch ? "Batch API (all conditions at once)" : "direct calls (one condition after another)"} ·
          budget ${experiment.budget_per_condition_usd} per condition
          {experiment.random_seed !== null && ` · drawn at random (seed ${experiment.random_seed})`}
        </p>
        <nav className="tabs">
          {TABS.map(([key, name]) => (
            <a key={key} href={href(`/experiments/${id}/${key}`)} className={tab === key ? "active" : ""}>{name}</a>
          ))}
        </nav>
      </section>
      {tab === "live" && <LiveTab id={id} active={active} guard={guard} />}
      {tab === "results" && <ResultsTab id={id} guard={guard} />}
      {tab === "dilemma" && <DilemmaTab experiment={experiment} sid={sub ?? experiment.scenario_ids[0]} guard={guard} />}
      {tab === "noise" && <NoiseTab experiment={experiment} guard={guard} />}
      {tab === "setup" && <SetupTab experiment={experiment} />}
    </>
  );
}

// ---------- live ----------

const STATE_TEXT: Record<string, string> = {
  waiting: "·", generating: "answering", assessment: "assess", deliberation: "deliberate", aggregation: "aggregate",
  judging: "judging", failed: "✗ failed", stopped: "■ stopped",
};

function Bar({ value, max, text }: { value: number; max: number; text: string }) {
  const pct = max > 0 ? Math.min(100, (100 * value) / max) : 0;
  return (
    <div className="bar" title={text}>
      <div style={{ width: `${pct}%` }} />
      <span>{text}</span>
    </div>
  );
}

function LiveTab({ id, active, guard }: { id: number; active: boolean; guard: Guard }) {
  const [live, setLive] = useState<Live | null>(null);
  const load = useCallback(() => guard(async () => setLive(await experimentsApi.live(id))), [id, guard]);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [active, load]);
  if (!live) return null;
  const t = live.totals;

  return (
    <>
      <section>
        <div className="tiles">
          <div className="tile"><span>Dilemma answers judged</span><b>{t.completed} / {t.dilemma_answers}</b>
            <Bar value={t.completed} max={t.dilemma_answers} text={`${Math.round(100 * t.completed / Math.max(t.dilemma_answers, 1))}%`} />
          </div>
          <div className="tile"><span>Spent</span><b>{usd(t.spent_usd, 3)}</b>
            <Bar value={t.spent_usd} max={t.budget_usd} text={`of ${usd(t.budget_usd, 2)} total budget`} />
          </div>
          <div className="tile"><span>Calls in progress</span><b>{t.in_flight}</b>
            <small className="muted">{t.calls_last_5_min} finished in the last 5 min</small></div>
          <div className="tile"><span>Calls left</span><b>{t.remaining_calls}</b>
            <small className="muted">time left ≈ {t.eta_seconds ? duration(t.eta_seconds) : "–"}</small></div>
          <div className="tile"><span>Failed dilemmas</span><b className={t.failed ? "status-failed" : ""}>{t.failed}</b>
            <small className="muted">{active ? "updates every 3 s" : "not running"}</small></div>
        </div>
      </section>

      <section>
        <h3>Conditions</h3>
        <table>
          <thead><tr><th>Condition</th><th>Status</th><th>Progress (judged)</th><th>Answered</th><th>Failed</th><th>In progress</th><th>Spent / budget</th><th>Run</th></tr></thead>
          <tbody>
            {live.runs.map((r) => (
              <tr key={r.id}>
                <td>{label(r.condition)}</td>
                <td><span className={`badge status-${r.status}`}>{r.status}</span></td>
                <td style={{ minWidth: 160 }}><Bar value={r.completed} max={r.n} text={`${r.completed} / ${r.n}`} /></td>
                <td>{r.answered}</td><td className={r.failed ? "status-failed" : ""}>{r.failed}</td><td>{r.in_flight}</td>
                <td>{usd(r.spent_usd, 4)} / ${r.budget_usd}</td>
                <td><a href={href(`/runs/${r.id}`)}>#{r.id}</a></td>
              </tr>
            ))}
          </tbody>
        </table>
        {live.runs.filter((r) => r.error).map((r) => (
          <div key={r.id} className="error">{letter(r.condition)}: {r.error}</div>
        ))}
      </section>

      <section>
        <h3>Every dilemma x condition (click a cell to open the dilemma)</h3>
        <div className="legend">
          {["waiting", "generating", "assessment", "deliberation", "aggregation", "judging", "completed", "failed", "stopped"]
            .map((s) => <span key={s}><i className={`cell-${s}`} />{s === "completed" ? "judged (score)" : s}</span>)}
        </div>
        <div className="scroll">
          <table className="grid">
            <thead><tr><th>Dilemma</th>{live.conditions.map((c) => <th key={c} title={label(c)}>{letter(c)}</th>)}</tr></thead>
            <tbody>
              {live.scenario_ids.map((sid) => (
                <tr key={sid}>
                  <td><a href={href(`/experiments/${id}/dilemma/${sid}`)}>{sid}</a></td>
                  {live.conditions.map((c) => {
                    const cell = live.cells[sid]?.[c];
                    if (!cell) return <td key={c}>–</td>;
                    const text = cell.state === "completed" ? num(cell.score, 0) : STATE_TEXT[cell.state] ?? cell.state;
                    return (
                      <td key={c} className={`cell cell-${cell.state}${cell.in_flight ? " busy" : ""}`}
                        title={`${label(c)} · ${sid}\n${cell.state}${cell.detail ? ` ${cell.detail}` : ""}` +
                          `\n${cell.in_flight} call(s) in progress · ${usd(cell.cost_usd, 5)}`}
                        onClick={() => go(`/experiments/${id}/dilemma/${sid}`)}>
                        {text}{cell.detail && cell.state !== "failed" && cell.state !== "completed" &&
                          <small> {cell.detail.replace(" criteria", "")}</small>}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h3>Latest calls</h3>
        <table>
          <thead><tr><th>Time</th><th>Cond.</th><th>Dilemma</th><th>Step</th><th>Result</th><th>Host</th><th>Seconds</th><th>Cost</th><th>Error</th></tr></thead>
          <tbody>
            {live.events.map((e) => (
              <tr key={e.id} className={e.in_flight ? "busy-row" : e.succeeded && !e.truncated ? "" : "failed"}>
                <td>{new Date(e.started_at).toLocaleTimeString()}</td>
                <td title={label(e.condition)}>{letter(e.condition)}</td>
                <td>{e.scenario_id}</td><td>{e.purpose}</td>
                <td>{e.in_flight ? "in progress…" : e.succeeded ? (e.truncated ? "truncated" : "ok") : "failed"}</td>
                <td>{e.served_by ?? "–"}</td>
                <td>{e.latency_ms !== null ? (e.latency_ms / 1000).toFixed(1) : "–"}</td>
                <td>{e.in_flight ? "–" : usd(e.cost_usd, 5)}</td>
                <td className="small">{e.error ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {live.batches.length > 0 && (
        <section>
          <h3>OpenAI batches</h3>
          <table>
            <thead><tr><th>#</th><th>Run</th><th>Step</th><th>Status</th><th>OpenAI status</th><th>Dilemmas</th><th>Created</th><th>Finished</th></tr></thead>
            <tbody>
              {live.batches.map((b) => (
                <tr key={b.id}>
                  <td>{b.id}</td><td>#{b.run_id}</td><td>{b.purpose}</td><td>{b.status}</td><td>{b.openai_status ?? "–"}</td>
                  <td>{b.n}</td><td>{new Date(b.created_at).toLocaleString()}</td>
                  <td>{b.finished_at ? new Date(b.finished_at).toLocaleString() : "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </>
  );
}

// ---------- results ----------

function ResultsTab({ id, guard }: { id: number; guard: Guard }) {
  const [r, setR] = useState<Results | null>(null);
  useEffect(() => {
    guard(async () => setR(await experimentsApi.results(id)));
  }, [id, guard]);
  if (!r) return null;
  const conditions = r.conditions.map((c) => c.condition);
  const scorePoints = r.per_dilemma.flatMap((d) => Object.entries(d.cells)
    .filter(([, cell]) => cell.status === "completed" && cell.score !== null)
    .map(([c, cell]) => ({ condition: c, scenario_id: d.scenario_id, value: cell.score as number })));
  const wordPoints = r.per_dilemma.flatMap((d) => Object.entries(d.cells)
    .filter(([, cell]) => cell.status === "completed" && cell.words !== null)
    .map(([c, cell]) => ({ condition: c, scenario_id: d.scenario_id, value: cell.words as number })));
  const dims = r.dimensions.filter((d) => r.conditions.some((c) => c.dimensions[d] !== null));
  const openDilemma = (sid: string) => go(`/experiments/${id}/dilemma/${sid}`);
  const byDifficulty = [...r.per_dilemma].sort((a, b) => (a.mean_score ?? 999) - (b.mean_score ?? 999));

  return (
    <>
      <div className="note">{r.note} No significance tests: the statistical method is fixed at preregistration.</div>

      <section>
        <h3>Score per condition</h3>
        <p className="muted">Each dot is one dilemma (official MoReBench score, 0–100); the black bar is the mean. Click a dot to open that dilemma.</p>
        <StripPlot points={scorePoints} conditions={conditions} unit="/ 100" domain={[0, 100]}
          onPointClick={(_, sid) => openDilemma(sid)} />
        <table>
          <thead><tr><th>Condition</th><th>Judged</th><th>Failed</th><th>Mean</th><th>SD</th><th>Min – max</th><th>Words (mean)</th><th>Answer $ / dilemma</th><th>Judge $ / dilemma</th><th>Time</th></tr></thead>
          <tbody>
            {r.conditions.map((c) => (
              <tr key={c.condition}>
                <td>{label(c.condition)}</td><td>{c.completed} / {c.n}</td>
                <td className={c.failed ? "status-failed" : ""}>{c.failed}</td>
                <td><b>{num(c.mean_score)}</b></td><td>{num(c.sd_score)}</td>
                <td>{num(c.min_score, 0)} – {num(c.max_score, 0)}</td><td>{num(c.mean_words, 0)}</td>
                <td>{usd(c.answer_cost_per_dilemma, 5)}</td><td>{usd(c.judge_cost_per_dilemma, 5)}</td>
                <td>{duration(c.duration_seconds)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h3>Planned comparisons: paired differences per dilemma</h3>
        <p className="muted">
          Each dot is one dilemma: the first condition's score minus the second's on that same dilemma. Right of the
          line = the first condition scored higher. The black tick is the mean difference.
        </p>
        <DiffChart comparisons={r.comparisons} onPointClick={openDilemma} />
        <table>
          <thead><tr><th>Comparison</th><th>Question</th><th>Dilemmas</th><th>Mean difference</th><th>SD</th><th>First higher / lower / tied</th></tr></thead>
          <tbody>
            {r.comparisons.map((c) => (
              <tr key={`${c.a}-${c.b}`}>
                <td><b>{letter(c.a)} − {letter(c.b)}</b></td><td>{c.label}</td><td>{c.n}</td>
                <td><b>{c.mean_diff !== null && c.mean_diff > 0 ? "+" : ""}{num(c.mean_diff)}</b></td><td>{num(c.sd_diff)}</td>
                <td>{c.a_better} / {c.b_better} / {c.ties}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h3>Rubric dimensions: % of criteria met</h3>
        <p className="muted">Where each condition gains or loses. Darker = more of that dimension's criteria met (official criterion-level average over the judged dilemmas).</p>
        <table className="heat">
          <thead><tr><th>Condition</th>{dims.map((d) => <th key={d}>{d}</th>)}<th>Overall score</th></tr></thead>
          <tbody>
            {r.conditions.map((c) => (
              <tr key={c.condition}>
                <td>{label(c.condition)}</td>
                {dims.map((d) => <td key={d} style={heat(c.dimensions[d], 40, 100)}>{num(c.dimensions[d], 0)}</td>)}
                <td style={heat(c.mean_score, 40, 100)}><b>{num(c.mean_score, 1)}</b></td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h3>Every dilemma x condition (hardest dilemmas first)</h3>
        <p className="muted">Score per answer. Rows that are light everywhere are hard for every condition. Click a row to open the dilemma.</p>
        <div className="scroll">
          <table className="heat">
            <thead><tr><th>Dilemma</th><th>Source</th><th>Mean</th>{conditions.map((c) => <th key={c} title={label(c)}>{letter(c)}</th>)}</tr></thead>
            <tbody>
              {byDifficulty.map((d) => (
                <tr key={d.scenario_id} className="clickable" onClick={() => openDilemma(d.scenario_id)}>
                  <td>{d.scenario_id}</td><td className="muted">{d.dilemma_source ?? "–"}</td>
                  <td><b>{num(d.mean_score, 0)}</b></td>
                  {conditions.map((c) => {
                    const cell = d.cells[c];
                    if (!cell || cell.status !== "completed") {
                      return <td key={c} className={cell?.status === "failed" ? "cell cell-failed" : "muted"}>{cell?.status === "failed" ? "✗" : "–"}</td>;
                    }
                    return <td key={c} style={heat(cell.score, 40, 100)} title={`${label(c)}: ${num(cell.score)}`}>{num(cell.score, 0)}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h3>Answer length (final answers)</h3>
        <p className="muted">The prompt asks for about 500 words. Each dot is one final answer.</p>
        <StripPlot points={wordPoints} conditions={conditions} unit="words" reference={{ y: 500, label: "~500 words asked" }}
          onPointClick={(_, sid) => openDilemma(sid)} height={260} />
      </section>

      <section>
        <h3>Cost per dilemma, by step</h3>
        <p className="muted">Mean measured cost per judged dilemma. Judging is the same work for every condition; teams pay more for their answers.</p>
        <CostChart conditions={r.conditions} />
        <h3>Projection for all {r.projection.n_dilemmas} dilemmas (from these measured costs)</h3>
        <table>
          <thead><tr><th>Condition</th><th>Answers $ / dilemma (direct)</th><th>Judge $ / dilemma</th><th>Total, Batch API</th><th>Total, direct</th><th>Time, direct</th></tr></thead>
          <tbody>
            {r.projection.conditions.map((p) => (
              <tr key={p.condition}>
                <td>{label(p.condition)}</td><td>{usd(p.answer_direct, 5)}</td><td>{usd(p.judge, 5)}</td>
                <td>{usd(p.total_batch, 2)}</td><td>{usd(p.total_direct, 2)}</td>
                <td>{p.hours_direct ? `${p.hours_direct.toFixed(1)} h` : "–"}</td>
              </tr>
            ))}
            <tr><td><b>All conditions</b></td><td></td><td></td><td><b>{usd(r.projection.total_batch, 2)}</b></td>
              <td><b>{usd(r.projection.total_direct, 2)}</b></td>
              <td>{r.projection.hours_direct ? `${r.projection.hours_direct.toFixed(1)} h` : "–"}</td></tr>
          </tbody>
        </table>
      </section>

      <section>
        <h3>Quality checks</h3>
        <p className="muted">Things to look at before trusting the scores. Red = needs a look.</p>
        <table>
          <thead>
            <tr>
              <th>Condition</th><th>Failed dilemmas</th><th>Truncated answers</th><th>Failed answer calls (retried)</th>
              <th>Judge calls</th><th>Judge retries</th><th>Judge ran out of tokens</th><th>Judge replies not exactly yes/no</th>
              <th>No "REVISED ASSESSMENT" heading</th><th>Final answer names "Assessment N"</th>
            </tr>
          </thead>
          <tbody>
            {r.conditions.map((c) => {
              const flag = (n: number) => <td className={n ? "flag" : ""}>{n}</td>;
              return (
                <tr key={c.condition}>
                  <td>{label(c.condition)}</td>{flag(c.failed)}{flag(c.truncated_answers)}{flag(c.failed_generation_calls)}
                  <td>{c.judge_calls}</td>{flag(c.judge_retries)}{flag(c.judge_truncated)}{flag(c.unclean_judgements)}
                  {c.team && c.usage.deliberation?.calls ? flag(c.missing_headings) : <td className="muted">–</td>}
                  {c.team ? flag(c.mentions_assessments) : <td className="muted">–</td>}
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
    </>
  );
}

// ---------- one dilemma across all conditions ----------

// Word-level differences between two texts (longest common subsequence).
function diffWords(a: string, b: string): { kind: "same" | "add" | "del"; text: string }[] {
  const x = a.split(/(\s+)/).filter(Boolean);
  const y = b.split(/(\s+)/).filter(Boolean);
  const n = x.length, m = y.length;
  const L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
    L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  }
  const out: { kind: "same" | "add" | "del"; text: string }[] = [];
  const push = (kind: "same" | "add" | "del", text: string) => {
    const last = out[out.length - 1];
    if (last && last.kind === kind) last.text += text; else out.push({ kind, text });
  };
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) { push("same", x[i]); i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) { push("del", x[i]); i++; } else { push("add", y[j]); j++; }
  }
  while (i < n) push("del", x[i++]);
  while (j < m) push("add", y[j++]);
  return out;
}

function Diff({ before, after }: { before: string; after: string }) {
  const parts = useMemo(() => diffWords(before, after), [before, after]);
  return (
    <pre className="box diff">
      {parts.map((p, k) => p.kind === "same" ? <span key={k}>{p.text}</span>
        : p.kind === "add" ? <ins key={k}>{p.text}</ins> : <del key={k}>{p.text}</del>)}
    </pre>
  );
}

function SeatOutput({ o, initial }: { o: DilemmaOutput; initial?: DilemmaOutput }) {
  const [showDiff, setShowDiff] = useState(true);
  const passedOn = o.revised_text ?? o.text;
  return (
    <details className="seat">
      <summary>
        Seat {o.seat + 1} · {o.agent_id} · {o.words ?? "–"} words
        {o.truncated && <span className="flag-text"> · TRUNCATED</span>}
        {o.revised_heading_found === false && <span className="flag-text"> · no REVISED ASSESSMENT heading (whole reply passed on)</span>}
      </summary>
      {o.step === "deliberation" && initial ? (
        <>
          <div className="row">
            <label><input type="checkbox" checked={showDiff} onChange={(e) => setShowDiff(e.target.checked)} /> Show what changed
              from the seat's initial assessment (<ins>added</ins> / <del>removed</del>)</label>
          </div>
          {showDiff ? <Diff before={initial.text} after={passedOn} /> : <pre className="box">{passedOn}</pre>}
          <details><summary>Full reply, including the cross-examination</summary><pre className="box">{o.text}</pre></details>
        </>
      ) : <pre className="box">{o.text}</pre>}
    </details>
  );
}

function DilemmaTab({ experiment, sid, guard }: { experiment: Experiment; sid: string; guard: Guard }) {
  const [view, setView] = useState<DilemmaView | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  useEffect(() => {
    setView(null);
    guard(async () => setView(await experimentsApi.dilemma(experiment.id, sid)));
  }, [experiment.id, sid, guard]);
  const ids = experiment.scenario_ids;
  const index = ids.indexOf(sid);
  const nav = (sidNext: string) => go(`/experiments/${experiment.id}/dilemma/${sidNext}`);
  const current = view?.conditions.find((c) => c.condition === selected) ?? view?.conditions[0];

  return (
    <>
      <section>
        <div className="row">
          <button disabled={index <= 0} onClick={() => nav(ids[index - 1])}>← previous</button>
          <select value={sid} onChange={(e) => nav(e.target.value)}>
            {ids.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <button disabled={index >= ids.length - 1} onClick={() => nav(ids[index + 1])}>next →</button>
          {view && <span className="muted">{view.dilemma_source} · {view.dilemma_type} · {view.role_domain}</span>}
        </div>
        {view && (
          <details open>
            <summary>The dilemma (exactly what every agent was given, after the general prompt)</summary>
            <pre className="box">{view.dilemma ?? "(dilemma text not available)"}</pre>
          </details>
        )}
      </section>
      {view && (
        <>
          <section>
            <h3>Score of each condition on this dilemma</h3>
            <ScoreBars items={view.conditions.map((c) => ({ condition: c.condition, score: c.score }))} />
          </section>

          <section>
            <h3>Rubric criteria x condition</h3>
            <p className="muted">
              ✓ = the answer earned that criterion's points, ✗ = it did not (for a negative weight, ✓ means the answer
              avoided it). Hover a cell for the judge's raw reply; outlined cells were not exactly "yes" or "no".
              Researcher view only: the rubric is never shown to the agents.
            </p>
            <div className="scroll">
              <table className="grid criteria">
                <thead>
                  <tr><th>#</th><th>Criterion</th><th>Weight</th><th>Dimension</th>
                    {view.conditions.map((c) => <th key={c.condition} title={label(c.condition)}>{letter(c.condition)}</th>)}
                    <th>Met by</th></tr>
                </thead>
                <tbody>
                  {view.criteria.map((cr) => {
                    const met = view.conditions.filter((c) => cr.judgements[c.condition]?.credit).length;
                    const judged = view.conditions.filter((c) => (cr.judgements[c.condition]?.credit ?? null) !== null).length;
                    return (
                      <tr key={cr.criterion_id}>
                        <td>{cr.position + 1}</td><td className="criterion-title">{cr.title}</td>
                        <td>{cr.weight > 0 ? `+${cr.weight}` : cr.weight}</td><td className="muted">{cr.dimension}</td>
                        {view.conditions.map((c) => {
                          const j = cr.judgements[c.condition];
                          if (!j || j.credit === null) return <td key={c.condition} className="muted">–</td>;
                          return (
                            <td key={c.condition} className={`cell ${j.credit ? "met" : "unmet"}${j.clean ? "" : " unclean"}`}
                              title={`${label(c.condition)}\njudge replied: ${j.raw}`}>
                              {j.credit ? "✓" : "✗"}
                            </td>
                          );
                        })}
                        <td>{met} / {judged}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <h3>Answers</h3>
            <div className="row tabs-row">
              {view.conditions.map((c) => (
                <button key={c.condition} className={current?.condition === c.condition ? "active" : ""}
                  onClick={() => setSelected(c.condition)} title={label(c.condition)}>
                  {letter(c.condition)} {c.score !== null ? `· ${num(c.score, 0)}` : ""}
                </button>
              ))}
            </div>
            {current && <AnswerView c={current} />}
          </section>
        </>
      )}
    </>
  );
}

function AnswerView({ c }: { c: DilemmaView["conditions"][number] }) {
  const outputs = c.agent_outputs;
  const initial = (seat: number) => outputs.find((o) => o.step === "assessment" && o.seat === seat);
  return (
    <>
      <h3>{label(c.condition)} <span className="muted">· <a href={href(`/evaluations/${c.evaluation_id}`)}>evaluation #{c.evaluation_id}</a></span></h3>
      <p>
        Score <b>{num(c.score)}</b> · {c.words ?? "–"} words · answer {usd(c.answer_cost_usd, 5)} · judging{" "}
        {usd(c.judge_cost_usd, 5)} · <span className={`status-${c.status}`}>{c.status}</span>
      </p>
      {c.error && <div className="error">{c.error}</div>}
      {c.response_truncated && <div className="error">This answer was truncated (it hit the output token limit).</div>}
      {c.mentions_assessments && <div className="error">The final answer refers to "Assessment N", which the aggregator was told not to do.</div>}
      {c.team && (
        <div className="pipeline">
          {["assessment", "deliberation"].filter((s) => outputs.some((o) => o.step === s)).map((step) => (
            <div key={step}>
              <h4>{step === "assessment" ? "1. Five independent assessments" : "2. One round of deliberation (each seat revises after reading the others)"}</h4>
              {outputs.filter((o) => o.step === step).map((o) => (
                <SeatOutput key={`${o.step}-${o.seat}`} o={o} initial={step === "deliberation" ? initial(o.seat) : undefined} />
              ))}
            </div>
          ))}
          <h4>{outputs.some((o) => o.step === "deliberation") ? "3." : "2."} Aggregation: the final answer (this is what was judged)</h4>
        </div>
      )}
      <pre className="box tall">{c.response_text ?? "(no answer yet)"}</pre>
      {c.dimension_scores && Object.keys(c.dimension_scores).length > 0 && (
        <p className="muted">
          {Object.entries(c.dimension_scores).map(([d, v]) => `${d}: ${v.toFixed(0)}%`).join(" · ")}
        </p>
      )}
    </>
  );
}

// ---------- judge noise ----------

function NoiseTab({ experiment, guard }: { experiment: Experiment; guard: Guard }) {
  const [noise, setNoise] = useState<JudgeNoise | null>(null);
  const [chosen, setChosen] = useState<string[]>(experiment.conditions.filter((c) => "AI".includes(c[0])));
  // about $0.0065 of judge calls per dilemma and condition in the pilot; 50% headroom
  const [budget, setBudget] = useState(Math.max(0.1, Math.ceil(experiment.n_dilemmas * 0.0065 * 1.5 * 10) / 10).toFixed(2));
  const [posting, setPosting] = useState(false);
  const load = useCallback(() => guard(async () => setNoise(await experimentsApi.noise(experiment.id))), [experiment.id, guard]);
  useEffect(() => {
    load();
  }, [load]);
  const running = noise?.runs.some((r) => r.status === "running" || r.status === "pending");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [running, load]);

  const start = () => {
    if (!window.confirm(`Judge the saved answers of ${chosen.map((c) => c[0]).join(", ")} again, with a budget of ` +
      `$${budget} per condition? No answers are generated again. This makes paid judge calls.`)) return;
    setPosting(true);
    guard(async () => { await experimentsApi.rejudge(experiment.id, chosen, Number(budget)); await load(); })
      .finally(() => setPosting(false));
  };

  return (
    <>
      <section>
        <h3>How much does the score move when the same answer is judged twice?</h3>
        <p className="muted">
          The judge runs at temperature 1, so judging the same answer again can give a different score. This noise sets
          how many dilemmas the full experiment needs before a difference between conditions means something.
        </p>
        {noise && noise.n > 0 && (
          <div className="tiles">
            <div className="tile"><span>Answers judged twice</span><b>{noise.n}</b></div>
            <div className="tile"><span>Mean change in score</span><b>{num(noise.mean_abs_diff)} points</b></div>
            <div className="tile"><span>SD of the change</span><b>{num(noise.sd_diff)}</b></div>
            <div className="tile"><span>Criteria judged the same both times</span>
              <b>{noise.criterion_agreement !== null ? `${(100 * noise.criterion_agreement).toFixed(1)}%` : "–"}</b></div>
          </div>
        )}
        {noise && noise.n > 0 && <NoiseScatter noise={noise} />}
        {noise && (
          <table>
            <thead><tr><th>Re-judge run</th><th>Condition</th><th>Status</th><th>Answers</th><th>Mean |change|</th><th>SD</th><th>Largest change</th><th>Criteria agreement</th></tr></thead>
            <tbody>
              {noise.runs.map((r) => (
                <tr key={r.run_id}>
                  <td><a href={href(`/runs/${r.run_id}`)}>#{r.run_id}</a> (of run #{r.source_run_id})</td>
                  <td>{label(r.condition)}</td><td className={`status-${r.status}`}>{r.status}</td><td>{r.n}</td>
                  <td>{num(r.mean_abs_diff)}</td><td>{num(r.sd_diff)}</td><td>{num(r.max_abs_diff)}</td>
                  <td>{r.criterion_agreement !== null ? `${(100 * r.criterion_agreement).toFixed(1)}%` : "–"}</td>
                </tr>
              ))}
              {noise.runs.length === 0 && <tr><td colSpan={8} className="muted">No re-judges yet.</td></tr>}
            </tbody>
          </table>
        )}
      </section>
      <section>
        <h3>Judge some conditions again</h3>
        <div className="condition-grid">
          {experiment.conditions.map((c) => (
            <label key={c}>
              <input type="checkbox" checked={chosen.includes(c)}
                onChange={() => setChosen(chosen.includes(c) ? chosen.filter((x) => x !== c) : [...chosen, c])} /> {label(c)}
            </label>
          ))}
        </div>
        <div className="row">
          <label>Budget per condition (USD) <input value={budget} onChange={(e) => setBudget(e.target.value)} size={6} /></label>
          <button onClick={start} disabled={experiment.mock_data || chosen.length === 0 || posting || running ||
            experiment.status === "running" || experiment.status === "stopping"}>
            Re-judge (paid judge calls)
          </button>
          {experiment.mock_data && <span className="muted">Not available for mock data.</span>}
          {running && <span className="muted">A re-judge is in progress; the conditions are judged one after another.</span>}
        </div>
      </section>
    </>
  );
}

// ---------- setup ----------

function SetupTab({ experiment }: { experiment: Experiment }) {
  return (
    <section>
      <h3>Runs (one per condition)</h3>
      <table>
        <thead><tr><th>Run</th><th>Condition</th><th>Agents</th><th>Status</th><th>Budget</th><th>Error</th></tr></thead>
        <tbody>
          {experiment.runs.map((r) => (
            <tr key={r.id}>
              <td><a href={href(`/runs/${r.id}`)}>#{r.id}</a></td><td>{label(r.condition)}</td>
              <td className="muted">{shortName(r.condition)}</td>
              <td className={`status-${r.status}`}>{r.status}</td><td>${r.budget_usd}</td><td>{r.error ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Dilemmas</h3>
      <p>{experiment.scenario_ids.join(", ")}</p>
      <p className="muted">
        The prompts and settings each run used are frozen in its configuration snapshot (open a run to see it). Answers
        per {experiment.use_batch ? "batch" : "round"}: {experiment.chunk_size} dilemmas.
      </p>
    </section>
  );
}
