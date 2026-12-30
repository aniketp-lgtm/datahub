// What is in a column, and charts and summary tables, over the records the search and filters leave.
import { useEffect, useState } from "react";
import { api } from "./api";
import ViewResult, { AGG_NAMES, show, ViewSpec } from "./SheetCharts";

type Col = { i: number; name: string; hidden: boolean };    // hidden: contact details this person may not see
type Props = {
  url: (what: "summary" | "chart") => string; scope: string; cols: Col[];
  column: number; setColumn: (i: number) => void; onOnly: (col: number, value: string) => void; onClose: () => void;
};
type Summary = { filled: number; blank: number; unique?: number; top?: { v: string; n: number }[];
  number?: { sum: number; average: number; min: number; max: number }; date?: { earliest: string; latest: string } };

export default function Insights({ url, scope, cols, column, setColumn, onOnly, onClose }: Props) {
  const [tab, setTab] = useState<"summary" | "chart">("summary");
  const usable = cols.filter((c) => !c.hidden);
  const [kind, setKind] = useState<ViewSpec["kind"]>("bar");
  const [group, setGroup] = useState(usable.some((c) => c.i === column) ? column : usable[0]?.i ?? 0);
  const [agg, setAgg] = useState<ViewSpec["agg"]>("count");
  const [value, setValue] = useState(usable[0]?.i ?? 0);
  const [split, setSplit] = useState<number | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [rows, setRows] = useState<string[][] | null>(null);
  const [error, setError] = useState("");
  const name = (i: number) => cols.find((c) => c.i === i)?.name ?? "";
  const by = kind === "table" ? split : null;
  const wanted = [group, ...(agg === "count" ? [] : [value]), ...(by === null ? [] : [by])];

  useEffect(() => {
    let live = true;
    setError("");
    const fail = (e: Error) => live && setError(e.message);
    if (tab === "summary") { setSummary(null); api<Summary>(url("summary"), { method: "POST", json: { ...JSON.parse(scope), col: column } }).then((r) => live && setSummary(r)).catch(fail); }
    else { setRows(null); api<{ rows: string[][] }>(url("chart"), { method: "POST", json: { ...JSON.parse(scope), cols: wanted } }).then((r) => live && setRows(r.rows)).catch(fail); }
    return () => { live = false; };
  }, [tab, column, scope, wanted.join()]); // eslint-disable-line react-hooks/exhaustive-deps

  const spec: ViewSpec = { kind, group: 0, agg, value: agg === "count" ? wanted.length : 1, split: by === null ? null : wanted.length - 1 };
  const pick = (label: string, v: number, set: (i: number) => void, list: Col[]) => (
    <label>{label}<select value={v} onChange={(e) => set(Number(e.target.value))}>{list.map((c) => <option key={c.i} value={c.i}>{c.name}</option>)}</select></label>
  );
  const figure = (label: string, v: string) => <div key={label} className="card pad"><div className="small">{label}</div><strong className="num">{v}</strong></div>;
  return (
    <div className="insights">
      <div className="row between" style={{ flexWrap: "wrap", gap: 8 }}>
        <div className="seg" role="group" aria-label="What to show">
          <button type="button" className={tab === "summary" ? "on" : ""} onClick={() => setTab("summary")}>Column summary</button>
          <button type="button" className={tab === "chart" ? "on" : ""} onClick={() => setTab("chart")}>Charts and summary tables</button>
        </div>
        <button type="button" className="btn sm" onClick={onClose}>Close</button>
      </div>
      {error && <div className="error">{error}</div>}
      {tab === "summary" ? (
        <>
          <div className="row">{pick("Column", column, setColumn, cols)}</div>
          {!summary ? <div className="small">Working…</div> : <>
            <div className="figures">
              {figure("Filled", show(summary.filled))}{figure("Blank", show(summary.blank))}
              {summary.unique !== undefined && figure("Different values", show(summary.unique))}
              {summary.number && [figure("Sum", show(summary.number.sum)), figure("Average", show(summary.number.average)), figure("Smallest", show(summary.number.min)), figure("Largest", show(summary.number.max))]}
              {summary.date && [figure("Earliest", summary.date.earliest), figure("Latest", summary.date.latest)]}
            </div>
            {summary.top && summary.top.length > 0 && <table className="grid-table topvalues"><thead><tr><th>Most frequent</th><th className="num">Records</th></tr></thead>
              <tbody>{summary.top.map((t) => <tr key={t.v}><td><button type="button" className="linkish" title="Show only these" onClick={() => onOnly(column, t.v)}>{t.v}</button></td><td className="num">{show(t.n)}</td></tr>)}</tbody></table>}
            {summary.unique === undefined && <div className="small">This column holds contact details you cannot see in full, so only how much is filled is shown.</div>}
          </>}
        </>
      ) : (
        <>
          <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
            <label>Draw<select value={kind} onChange={(e) => setKind(e.target.value as ViewSpec["kind"])}>
              <option value="bar">Bars</option><option value="column">Columns</option><option value="line">Line</option><option value="table">Summary table</option></select></label>
            {pick("For each", group, setGroup, usable)}
            <label>Work out<select value={agg} onChange={(e) => setAgg(e.target.value as ViewSpec["agg"])}>{Object.entries(AGG_NAMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            {agg !== "count" && pick("Of", value, setValue, usable)}
            {kind === "table" && <label>Across<select value={split ?? ""} onChange={(e) => setSplit(e.target.value === "" ? null : Number(e.target.value))}>
              <option value="">(nothing)</option>{usable.map((c) => <option key={c.i} value={c.i}>{c.name}</option>)}</select></label>}
          </div>
          {!rows ? <div className="small">Working…</div> : <ViewResult rows={rows} spec={spec} groupName={name(group)} valueName={agg === "count" ? "records" : name(value)} />}
        </>
      )}
    </div>
  );
}
