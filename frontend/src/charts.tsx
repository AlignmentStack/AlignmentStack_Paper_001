// Charts for the experiment pages (Recharts). Each chart has a table next to it on its page, so
// every value can also be read without hovering.
import {
  Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis,
  YAxis,
} from "recharts";
import type { Comparison, ConditionResult, JudgeNoise } from "./api";
import { AXIS, Family, FAMILY_COLOR, FAMILY_LABEL, family, GRID, INK, INK_2, label, letter, num, STEP_COLOR, SURFACE, usd } from "./theme";

const axisProps = { stroke: AXIS, tick: { fill: INK_2, fontSize: 12 }, tickLine: false };

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyProps = any;

function Tip({ value, lines }: { value: string; lines: string[] }) {
  return (
    <div className="tip">
      <b>{value}</b>
      {lines.map((l) => <div key={l} className="muted">{l}</div>)}
    </div>
  );
}

export function FamilyLegend({ conditions, reference }: { conditions: string[]; reference?: string }) {
  const families = (Object.keys(FAMILY_COLOR) as Family[]).filter((f) => conditions.some((c) => family(c) === f));
  return (
    <div className="legend">
      {families.map((f) => (
        <span key={f}><i style={{ background: FAMILY_COLOR[f] }} />{FAMILY_LABEL[f]}</span>
      ))}
      <span><i className="mean-key" />mean</span>
      {reference && <span><i className="mean-key dashed" />{reference}</span>}
    </div>
  );
}

// small, deterministic horizontal offsets so dots of the same value do not hide each other
const jitter = (i: number) => ((i % 7) - 3) * 0.05;

const meanShape = (props: AnyProps) => (
  <line x1={props.cx - 16} x2={props.cx + 16} y1={props.cy} y2={props.cy} stroke={INK} strokeWidth={2.5} />
);

// One dot per dilemma, per condition, with the condition's mean as a bar.
export function StripPlot({ points, conditions, unit, domain, reference, onPointClick, height = 300 }: {
  points: { condition: string; scenario_id: string; value: number }[];
  conditions: string[];
  unit: string;
  domain?: [number, number];
  reference?: { y: number; label: string };
  onPointClick?: (condition: string, scenarioId: string) => void;
  height?: number;
}) {
  const index = Object.fromEntries(conditions.map((c, i) => [c, i]));
  const dots = points.map((p, i) => ({ ...p, x: index[p.condition] + jitter(i), y: p.value }));
  const means = conditions.map((c) => {
    const vs = points.filter((p) => p.condition === c).map((p) => p.value);
    return { condition: c, x: index[c], y: vs.length ? vs.reduce((a, b) => a + b, 0) / vs.length : null, n: vs.length };
  }).filter((m) => m.y !== null);
  const families = (Object.keys(FAMILY_COLOR) as Family[]);
  return (
    <>
      <FamilyLegend conditions={conditions} reference={reference?.label} />
      <ResponsiveContainer width="100%" height={height}>
        <ScatterChart margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis type="number" dataKey="x" domain={[-0.6, conditions.length - 0.4]} ticks={conditions.map((_, i) => i)}
            tickFormatter={(i: number) => (conditions[i] ? letter(conditions[i]) : "")} {...axisProps} />
          <YAxis type="number" dataKey="y" domain={domain ?? ["auto", "auto"]} {...axisProps} width={44} />
          {reference && <ReferenceLine y={reference.y} stroke={INK_2} strokeDasharray="4 4" />}
          <Tooltip cursor={false} content={(p: AnyProps) => {
            const d = p.active && p.payload?.[0]?.payload;
            if (!d) return null;
            return d.scenario_id
              ? <Tip value={`${num(d.value)} ${unit}`} lines={[label(d.condition), d.scenario_id]} />
              : <Tip value={`mean ${num(d.y)} ${unit}`} lines={[label(d.condition), `${d.n} dilemmas`]} />;
          }} />
          {families.map((f) => (
            <Scatter key={f} data={dots.filter((d) => family(d.condition) === f)} fill={FAMILY_COLOR[f]}
              fillOpacity={0.75} stroke={SURFACE} strokeWidth={1.5} isAnimationActive={false}
              onClick={(d: AnyProps) => onPointClick?.(d.condition ?? d.payload?.condition,
                d.scenario_id ?? d.payload?.scenario_id)}
              cursor={onPointClick ? "pointer" : undefined} />
          ))}
          <Scatter data={means} shape={meanShape} isAnimationActive={false} />
        </ScatterChart>
      </ResponsiveContainer>
    </>
  );
}

// Paired differences: one row per planned comparison, one dot per dilemma, and the mean.
export function DiffChart({ comparisons, onPointClick }: {
  comparisons: Comparison[];
  onPointClick?: (scenarioId: string) => void;
}) {
  const dots = comparisons.flatMap((c, row) => c.pairs.map((p, i) => ({
    x: p.diff, y: row + jitter(i) * 0.8, scenario_id: p.scenario_id, c,
  })));
  const means = comparisons.filter((c) => c.mean_diff !== null).map((c, row) => ({ x: c.mean_diff, y: row, c, mean: true }));
  // symmetric axis on round numbers, so "no difference" sits in the middle
  const step = 10;
  const extent = Math.ceil(Math.max(10, ...dots.map((d) => Math.abs(d.x))) / step) * step;
  const ticks = Array.from({ length: (2 * extent) / step + 1 }, (_, i) => -extent + i * step);
  const vMeanShape = (props: AnyProps) => (
    <line x1={props.cx} x2={props.cx} y1={props.cy - 11} y2={props.cy + 11} stroke={INK} strokeWidth={2.5} />
  );
  return (
    <ResponsiveContainer width="100%" height={60 + comparisons.length * 34}>
      <ScatterChart margin={{ top: 8, right: 16, bottom: 8, left: 8 }}>
        <CartesianGrid stroke={GRID} horizontal={false} />
        <XAxis type="number" dataKey="x" domain={[-extent, extent]} ticks={ticks} {...axisProps}
          tickFormatter={(v: number) => (v > 0 ? `+${v.toFixed(0)}` : v.toFixed(0))} />
        <YAxis type="number" dataKey="y" reversed domain={[-0.6, comparisons.length - 0.4]}
          ticks={comparisons.map((_, i) => i)} width={64} {...axisProps}
          tickFormatter={(i: number) => (comparisons[i] ? `${letter(comparisons[i].a)} − ${letter(comparisons[i].b)}` : "")} />
        <ReferenceLine x={0} stroke={INK_2} />
        <Tooltip cursor={false} content={(p: AnyProps) => {
          const d = p.active && p.payload?.[0]?.payload;
          if (!d) return null;
          const name = `${letter(d.c.a)} − ${letter(d.c.b)}`;
          return d.mean
            ? <Tip value={`mean ${d.x > 0 ? "+" : ""}${num(d.x)} points`} lines={[name, d.c.label, `${d.c.n} dilemmas`]} />
            : <Tip value={`${d.x > 0 ? "+" : ""}${num(d.x)} points`} lines={[name, d.scenario_id]} />;
        }} />
        <Scatter data={dots} fill={FAMILY_COLOR.general} fillOpacity={0.6} stroke={SURFACE} strokeWidth={1.5}
          isAnimationActive={false} cursor={onPointClick ? "pointer" : undefined}
          onClick={(d: AnyProps) => onPointClick?.(d.scenario_id ?? d.payload?.scenario_id)} />
        <Scatter data={means} shape={vMeanShape} isAnimationActive={false} />
      </ScatterChart>
    </ResponsiveContainer>
  );
}

// Mean cost per completed dilemma, stacked by step.
export function CostChart({ conditions }: { conditions: ConditionResult[] }) {
  const steps = ["generation", "assessment", "deliberation", "aggregation", "judge"]
    .filter((s) => conditions.some((c) => (c.usage[s]?.cost_usd ?? 0) > 0));
  const data = conditions.filter((c) => c.completed > 0).map((c) => ({
    name: letter(c.condition), condition: c.condition,
    ...Object.fromEntries(steps.map((s) => [s, (c.usage[s]?.cost_usd ?? 0) / c.completed])),
  }));
  return (
    <>
      <div className="legend">
        {steps.map((s) => <span key={s}><i style={{ background: STEP_COLOR[s] }} />{s}</span>)}
      </div>
      <ResponsiveContainer width="100%" height={280}>
        <BarChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 8 }}>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis dataKey="name" {...axisProps} />
          <YAxis {...axisProps} width={64} tickFormatter={(v: number) => `$${v.toFixed(3)}`} />
          <Tooltip cursor={{ fill: "rgba(11,11,11,0.04)" }} content={(p: AnyProps) => {
            if (!p.active || !p.payload?.length) return null;
            const row = p.payload[0].payload;
            const total = steps.reduce((a, s) => a + (row[s] ?? 0), 0);
            return <Tip value={`${usd(total, 5)} per dilemma`}
              lines={[label(row.condition), ...steps.filter((s) => row[s] > 0).map((s) => `${s}: ${usd(row[s], 5)}`)]} />;
          }} />
          {steps.map((s, i) => (
            <Bar key={s} dataKey={s} stackId="cost" fill={STEP_COLOR[s]} stroke={SURFACE} strokeWidth={2}
              radius={i === steps.length - 1 ? [4, 4, 0, 0] : 0} isAnimationActive={false} maxBarSize={44} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </>
  );
}

// One dilemma: the score of every condition.
export function ScoreBars({ items }: { items: { condition: string; score: number | null }[] }) {
  const data = items.map((i) => ({ name: letter(i.condition), condition: i.condition, score: i.score ?? 0, missing: i.score === null }));
  return (
    <ResponsiveContainer width="100%" height={220}>
      <BarChart data={data} margin={{ top: 16, right: 16, bottom: 8, left: 0 }}>
        <CartesianGrid stroke={GRID} vertical={false} />
        <XAxis dataKey="name" {...axisProps} />
        <YAxis domain={[0, 100]} {...axisProps} width={36} />
        <Tooltip cursor={{ fill: "rgba(11,11,11,0.04)" }} content={(p: AnyProps) => {
          if (!p.active || !p.payload?.length) return null;
          const row = p.payload[0].payload;
          return <Tip value={row.missing ? "no score" : `${num(row.score)} / 100`} lines={[label(row.condition)]} />;
        }} />
        <Bar dataKey="score" radius={[4, 4, 0, 0]} isAnimationActive={false} maxBarSize={40}
          label={{ position: "top", fill: INK_2, fontSize: 11, formatter: (v: AnyProps) => (v ? Number(v).toFixed(0) : "") }}>
          {data.map((d) => <Cell key={d.condition} fill={FAMILY_COLOR[family(d.condition)]} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

// Judge noise: first vs second score of the same answer. On the diagonal = the judge agreed with itself.
export function NoiseScatter({ noise }: { noise: JudgeNoise }) {
  const families = (Object.keys(FAMILY_COLOR) as Family[]);
  const dots = noise.runs.flatMap((r) => r.pairs.map((p) => ({ x: p.first, y: p.second, condition: r.condition, ...p })));
  return (
    <>
      <div className="legend">
        {families.filter((f) => noise.runs.some((r) => family(r.condition) === f))
          .map((f) => <span key={f}><i style={{ background: FAMILY_COLOR[f] }} />{FAMILY_LABEL[f]}</span>)}
        <span><i className="mean-key dashed" />same score both times</span>
      </div>
      <ResponsiveContainer width="100%" height={320}>
        <ScatterChart margin={{ top: 8, right: 16, bottom: 16, left: 0 }}>
          <CartesianGrid stroke={GRID} />
          <XAxis type="number" dataKey="x" domain={[0, 100]} {...axisProps}
            label={{ value: "first judging", position: "insideBottom", offset: -8, fill: INK_2, fontSize: 12 }} />
          <YAxis type="number" dataKey="y" domain={[0, 100]} {...axisProps} width={44}
            label={{ value: "second judging", angle: -90, position: "insideLeft", fill: INK_2, fontSize: 12 }} />
          <ReferenceLine segment={[{ x: 0, y: 0 }, { x: 100, y: 100 }]} stroke={INK_2} strokeDasharray="4 4" />
          <Tooltip cursor={false} content={(p: AnyProps) => {
            const d = p.active && p.payload?.[0]?.payload;
            if (!d) return null;
            return <Tip value={`${num(d.first)} → ${num(d.second)} (${d.diff > 0 ? "+" : ""}${num(d.diff)})`}
              lines={[label(d.condition), d.scenario_id]} />;
          }} />
          {families.map((f) => (
            <Scatter key={f} data={dots.filter((d) => family(d.condition) === f)} fill={FAMILY_COLOR[f]}
              fillOpacity={0.8} stroke={SURFACE} strokeWidth={1.5} isAnimationActive={false} />
          ))}
        </ScatterChart>
      </ResponsiveContainer>
    </>
  );
}
