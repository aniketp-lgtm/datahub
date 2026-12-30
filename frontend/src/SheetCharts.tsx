// Summary tables and simple charts over one tab of a linked sheet, worked out in the browser from DataHub's
// copy. They are kept by DataHub and do not appear in Google.
import { useState } from "react";

export type ViewSpec = { kind: "column" | "bar" | "line" | "table"; group: number; value: number; split: number | null; agg: "count" | "sum" | "average" | "min" | "max" };
const SHOWN = 24;                       // groups drawn; the rest are folded together
export const AGG_NAMES = { count: "Count", sum: "Sum", average: "Average", min: "Smallest", max: "Largest" } as const;

/** "₹1,20,000.50", "(45)", "12%" → numbers; anything else is null. */
export function toNumber(text: string): number | null {
  const t = text.trim().replace(/^[$€£₹]\s?|[,\s]/g, "").replace(/^\((.*)\)$/, "-$1").replace(/^-[$€£₹]/, "-");
  const percent = t.endsWith("%");
  const n = Number(percent ? t.slice(0, -1) : t);
  return t === "" || t === "%" || !Number.isFinite(n) ? null : percent ? n / 100 : n;
}

export const show = (n: number) => n.toLocaleString("en-IN", { maximumFractionDigits: 2 });

type Bucket = { n: number; sum: number; min: number; max: number };
const empty = (): Bucket => ({ n: 0, sum: 0, min: Infinity, max: -Infinity });
const add = (b: Bucket, x: number) => { b.n++; b.sum += x; b.min = Math.min(b.min, x); b.max = Math.max(b.max, x); };
const result = (b: Bucket | undefined, agg: ViewSpec["agg"]) => (!b || !b.n ? (agg === "count" || agg === "sum" ? 0 : null) : agg === "count" ? b.n : agg === "sum" ? b.sum : agg === "average" ? b.sum / b.n : agg === "min" ? b.min : b.max);

export function summarise(rows: string[][], spec: ViewSpec) {
  const groups = new Map<string, { all: Bucket; by: Map<string, Bucket> }>(), splits = new Set<string>();
  let skipped = 0;
  for (const row of rows) {
    if (!row.some((v) => v !== "" && v !== undefined)) continue;
    const raw = row[spec.value] ?? "";
    const x = spec.agg === "count" ? 1 : toNumber(raw);
    if (x === null) { if (raw.trim()) skipped++; continue; }
    const key = row[spec.group]?.trim() || "(empty)";
    let g = groups.get(key);
    if (!g) groups.set(key, (g = { all: empty(), by: new Map() }));
    add(g.all, x);
    if (spec.split !== null) {
      const s = row[spec.split]?.trim() || "(empty)";
      splits.add(s);
      if (!g.by.has(s)) g.by.set(s, empty());
      add(g.by.get(s)!, x);
    }
  }
  return { groups, splits: [...splits].sort().slice(0, 30), skipped };
}

export default function ViewResult({ rows, spec, groupName, valueName }: { rows: string[][]; spec: ViewSpec; groupName: string; valueName: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  const { groups, splits, skipped } = summarise(rows, spec);
  let data = [...groups].map(([label, g]) => ({ label, value: result(g.all, spec.agg) ?? 0, g }));
  if (spec.kind !== "line") data.sort((a, b) => b.value - a.value);       // a line keeps the sheet's order
  const measure = `${AGG_NAMES[spec.agg]} of ${valueName}`;
  if (!data.length) return <p className="muted">Nothing to show: {valueName} has no {spec.agg === "count" ? "rows" : "numbers"}.</p>;
  const note = skipped ? <p className="muted">{skipped} cells that are not numbers were left out.</p> : null;

  if (spec.kind === "table" || asTable) {
    const totals = empty();
    for (const d of data) { totals.n += d.g.all.n; totals.sum += d.g.all.sum; totals.min = Math.min(totals.min, d.g.all.min); totals.max = Math.max(totals.max, d.g.all.max); }
    const cell = (b: Bucket | undefined) => { const v = result(b, spec.agg); return v === null ? "" : show(v); };
    return (
      <>
        {spec.kind !== "table" && <button type="button" className="btn sm" onClick={() => setAsTable(false)}>Show chart</button>}
        <div className="view-table"><table className="table">
          <thead><tr><th>{groupName}</th>{spec.kind === "table" && splits.map((s) => <th key={s} className="num">{s}</th>)}<th className="num">{splits.length && spec.kind === "table" ? "All" : measure}</th></tr></thead>
          <tbody>
            {data.slice(0, 500).map((d) => <tr key={d.label}><td>{d.label}</td>{spec.kind === "table" && splits.map((s) => <td key={s} className="num">{cell(d.g.by.get(s))}</td>)}<td className="num">{cell(d.g.all)}</td></tr>)}
            <tr><th>Total</th>{spec.kind === "table" && splits.map((s) => <th key={s} />)}<th className="num">{cell(totals)}</th></tr>
          </tbody>
        </table></div>
        {data.length > 500 && <p className="muted">The first 500 of {data.length} groups.</p>}
        {note}
      </>
    );
  }

  const limit = SHOWN;
  if (data.length > limit) {
    const rest = data.slice(limit);
    data = data.slice(0, limit);
    // only counts and sums can honestly be added into an "Other"
    if (spec.agg === "count" || spec.agg === "sum") data.push({ label: `Other (${rest.length})`, value: rest.reduce((n, d) => n + d.value, 0), g: rest[0].g });
  }
  // the axis runs in round steps, whole ones for counts
  const high = Math.max(0, ...data.map((d) => d.value)), low = Math.min(0, ...data.map((d) => d.value));
  const rough = (high - low || 1) / 4, power = 10 ** Math.floor(Math.log10(rough));
  const unit = Math.max(spec.agg === "count" ? 1 : 0, ([1, 2, 5, 10].find((m) => m * power >= rough) ?? 10) * power);
  const bottom = Math.floor(low / unit) * unit, top = Math.ceil(high / unit) * unit || unit, span = top - bottom;
  const ticks = Array.from({ length: Math.round(span / unit) + 1 }, (_, i) => bottom + i * unit);
  const W = 640, across = spec.kind === "bar";
  const H = across ? data.length * 24 + 8 : 260, left = across ? 150 : 56, right = across ? 70 : 8, under = across ? 4 : 56;
  const plotW = W - left - right, plotH = H - under - 16;
  const x = (v: number) => left + ((v - bottom) / span) * plotW, y = (v: number) => 16 + ((top - v) / span) * plotH;
  const step = across ? plotH / data.length : plotW / data.length;
  const short = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  /** A bar rounded at its data end only. */
  const bar = (v: number, i: number) => {
    if (across) {
      const a = x(0), b = x(v), t = 16 + i * step + 2, h = Math.max(1, Math.min(18, step - 4)), r = Math.min(4, Math.abs(b - a), h / 2), d = v < 0 ? -1 : 1;
      return `M${a},${t}H${b - d * r}Q${b},${t} ${b},${t + r}V${t + h - r}Q${b},${t + h} ${b - d * r},${t + h}H${a}Z`;
    }
    const a = y(0), b = y(v), w = Math.max(1, Math.min(40, step - 2)), l = left + i * step + (step - w) / 2, r = Math.min(4, Math.abs(a - b), w / 2), d = v < 0 ? -1 : 1;
    return `M${l},${a}V${b + d * r}Q${l},${b} ${l + r},${b}H${l + w - r}Q${l + w},${b} ${l + w},${b + d * r}V${a}Z`;
  };
  const shown = hover !== null ? data[hover] : null;
  return (
    <figure className="sheet-chart">
      <figcaption><strong>{measure}</strong> by {groupName}<span className="chart-tip" aria-live="polite">{shown ? `${shown.label}: ${show(shown.value)}` : ""}</span>
        <button type="button" className="btn sm" onClick={() => setAsTable(true)}>Show table</button></figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${measure} by ${groupName}`} onMouseLeave={() => setHover(null)}>
        {!across && ticks.map((v) => { return <g key={v}><line x1={left} x2={W - right} y1={y(v)} y2={y(v)} className="grid-line" /><text x={left - 6} y={y(v) + 4} textAnchor="end">{show(v)}</text></g>; })}
        {spec.kind === "line" && <polyline className="chart-line" points={data.map((d, i) => `${left + i * step + step / 2},${y(d.value)}`).join(" ")} />}
        {data.map((d, i) => (
          <g key={i} onMouseEnter={() => setHover(i)}>
            {/* the whole slot answers the pointer, not only the mark */}
            <rect x={across ? 0 : left + i * step} y={across ? 16 + i * step : 0} width={across ? W : step} height={across ? step : H} fill="transparent" />
            {spec.kind === "line" ? <circle className="chart-mark" cx={left + i * step + step / 2} cy={y(d.value)} r={hover === i ? 5 : 4} /> : <path className={`chart-mark${hover === i ? " on" : ""}`} d={bar(d.value, i)} />}
            {across && <><text x={left - 8} y={16 + i * step + 15} textAnchor="end">{short(d.label, 22)}</text><text x={x(Math.max(d.value, 0)) + 6} y={16 + i * step + 15}>{show(d.value)}</text></>}
            {!across && (data.length <= 12 || i % Math.ceil(data.length / 12) === 0) && <text transform={`translate(${left + i * step + step / 2},${H - under + 14}) rotate(-35)`} textAnchor="end">{short(d.label, 14)}</text>}
          </g>
        ))}
      </svg>
      {data.length >= limit && groups.size > limit && <p className="muted">The first {limit} of {groups.size} groups are drawn; the table has them all.</p>}
      {note}
    </figure>
  );
}
