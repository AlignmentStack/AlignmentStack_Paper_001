// The app shell: navigation and routing. Pages:
//   #/experiments                    experiments (Phase 6): list and start
//   #/experiments/2/live|results|dilemma/<id>|noise|setup
//   #/runs, #/runs/5                 runs (one condition, many dilemmas)
//   #/evaluations, #/evaluations/9   single evaluations and re-judges
import { useCallback, useEffect, useState } from "react";
import { api, Benchmark } from "./api";
import { ExperimentPage } from "./pages/Experiment";
import { ExperimentsPage } from "./pages/Experiments";
import { EvaluationsPage, RunsPage } from "./pages/Legacy";
import { href, useRoute } from "./router";

export default function App() {
  const route = useRoute();
  const [benchmarks, setBenchmarks] = useState<Benchmark[]>([]);
  const [error, setError] = useState<string | null>(null);

  const guard = useCallback(async (fn: () => Promise<unknown>) => {
    try {
      setError(null);
      await fn();
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    guard(async () => setBenchmarks(await api.benchmarks()));
  }, [guard]);

  const bench = benchmarks.find((b) => b.id === "morebench");
  const [page = "experiments", idText, tab, sub] = route;
  const id = idText !== undefined && /^\d+$/.test(idText) ? Number(idText) : null;

  return (
    <div className="page">
      <header className="top">
        <h1>AlignmentStack Paper 001 · Research Lab</h1>
        <nav className="tabs">
          {[["experiments", "Experiments"], ["runs", "Runs"], ["evaluations", "Single evaluations"]].map(([key, name]) => (
            <a key={key} href={href(`/${key}`)} className={page === key ? "active" : ""}>{name}</a>
          ))}
        </nav>
      </header>
      {error && <div className="error">Error: {error}</div>}
      {page === "experiments" && id === null && <ExperimentsPage bench={bench} guard={guard} />}
      {page === "experiments" && id !== null && (
        <ExperimentPage key={id} id={id} tab={tab ?? "live"} sub={sub ?? null} guard={guard} />
      )}
      {page === "runs" && <RunsPage bench={bench} guard={guard} id={id} />}
      {page === "evaluations" && <EvaluationsPage bench={bench} guard={guard} id={id} />}
    </div>
  );
}
