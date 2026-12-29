import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "./api";
import { Cond, ColType, complete, Filter, OPS, SORT_LABELS, Sort, Value } from "./filters";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const PAGE = 300; // how many rows of the values list are drawn at once

type Props = {
  col: { i: number; name: string; type: ColType };
  anchor: DOMRect | null;                 // the heading it was opened from
  filter?: Filter; sorts: Sort[]; frozen: boolean; canValues: boolean;
  url: string; body: object;              // where the values list comes from, with the search and filters in force
  onApply: (f: Filter | null) => void; onSort: (dir: "asc" | "desc" | null, add: boolean) => void;
  onHide: () => void; onFreeze: () => void; onClose: () => void;
};

/** A tick box that can also show "some of these". */
function Tri({ on, some, onChange }: { on: boolean; some: boolean; onChange: (on: boolean) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { if (ref.current) ref.current.indeterminate = some; }, [some]);
  return <input ref={ref} type="checkbox" checked={on} onChange={(e) => onChange(e.target.checked)} />;
}

export default function ColumnMenu(p: Props) {
  const { col } = p;
  const dlg = useRef<HTMLDialogElement>(null);
  const start = p.filter;
  const [tab, setTab] = useState<"values" | "cond">(start?.op === "cond" || !p.canValues ? "cond" : "values");
  // values: "in" = the set holds what is ticked; "not_in" = the set holds what is unticked
  const [mode, setMode] = useState<"in" | "not_in">(start && start.op !== "cond" ? start.op : "not_in");
  const [set, setSet] = useState<Set<string>>(new Set(start && start.op !== "cond" ? start.values : []));
  const [touched, setTouched] = useState(false);
  const [find, setFind] = useState("");
  const [list, setList] = useState<{ values: Value[]; distinct: number } | null>(null);
  const [found, setFound] = useState("");         // the search text the list on screen answers
  const [error, setError] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [openDates, setOpenDates] = useState<Set<string>>(new Set());
  const blank: Cond = { op: "", a: "", b: "" };
  const [conds, setConds] = useState<Cond[]>(start?.op === "cond" ? [start.conds[0] ?? blank, start.conds[1] ?? blank] : [blank, blank]);
  const [join, setJoin] = useState<"and" | "or">(start?.op === "cond" ? start.join : "and");

  useLayoutEffect(() => {
    const el = dlg.current!;
    el.showModal();
    if (p.anchor && window.innerWidth > 700) {
      const left = Math.max(8, Math.min(p.anchor.left, window.innerWidth - el.offsetWidth - 8));
      const top = Math.max(8, Math.min(p.anchor.bottom + 4, window.innerHeight - 640));   // keep the whole menu on screen
      Object.assign(el.style, { margin: "0", left: `${left}px`, top: `${top}px`, bottom: "auto", maxHeight: `${window.innerHeight - top - 8}px` });
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!p.canValues) return;
    let live = true;
    const t = setTimeout(() => {
      api<{ values: Value[]; distinct: number }>(p.url, { method: "POST", json: { ...p.body, col: col.i, find } })
        .then((r) => { if (live) { setList(r); setFound(find); setLimit(PAGE); setError(""); } })
        .catch((e) => live && setError(e.message));
    }, find ? 250 : 0);
    return () => { live = false; clearTimeout(t); };
  }, [find]); // eslint-disable-line react-hooks/exhaustive-deps

  const key = (v: string) => v.trim().toLowerCase().replace(/\s+/g, " ");
  const keys = new Set([...set].map(key));
  const searching = find.trim() !== "";
  const isOn = (v: string) => (mode === "in" ? keys.has(key(v)) : !keys.has(key(v)));
  function tick(values: string[], on: boolean) {
    const next = new Set(set);
    const drop = new Set(values.map(key));
    [...next].forEach((x) => { if (drop.has(key(x))) next.delete(x); });
    if (on === (mode === "in")) values.forEach((v) => next.add(v));
    setSet(next);
    setTouched(true);
  }
  const all = (on: boolean) => {
    if (searching) return tick((list?.values ?? []).map((x) => x.v), on);
    setMode(on ? "not_in" : "in");
    setSet(new Set());
    setTouched(true);
  };

  const nothing = tab === "values" && mode === "in" && set.size === 0 && !searching;
  function ok() {
    if (tab === "cond") {
      const done = conds.filter((c) => complete(c, col.type));
      p.onApply(done.length ? { col: col.i, op: "cond", join, conds: done } : null);
    } else if (searching && !touched && found === find) {
      // searched and pressed OK without ticking: keep just what was found, as a spreadsheet does
      p.onApply(list?.values.length ? { col: col.i, op: "in", values: list.values.map((x) => x.v) } : null);
    } else {
      p.onApply(set.size === 0 ? null : { col: col.i, op: mode, values: [...set] });
    }
    p.onClose();
  }

  const row = (x: Value, label: string, indent = 0) => (
    <label key={label + x.v} className="cm-value" style={{ paddingLeft: indent * 18 }}>
      <input type="checkbox" checked={isOn(x.v)} onChange={(e) => tick([x.v], e.target.checked)} />
      <span title={x.v}>{label}</span><span className="num small">{x.n.toLocaleString()}</span>
    </label>
  );

  function group(label: string, id: string, items: Value[], indent: number, children: () => JSX.Element[]) {
    const on = items.filter((x) => isOn(x.v)).length;
    const open = openDates.has(id) || searching;
    return (
      <div key={id}>
        <div className="cm-value" style={{ paddingLeft: indent * 18 }}>
          <Tri on={on === items.length} some={on > 0 && on < items.length} onChange={(v) => tick(items.map((x) => x.v), v)} />
          <button type="button" className="linkish" aria-expanded={open} onClick={() => setOpenDates((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; })}>{open ? "▾" : "▸"} {label}</button>
          <span className="num small">{items.reduce((t, x) => t + x.n, 0).toLocaleString()}</span>
        </div>
        {open && children()}
      </div>
    );
  }

  function values() {
    if (error) return <div className="error">{error}</div>;
    if (!list) return <div className="small" role="status">Loading the values…</div>;
    if (!list.values.length) return <div className="small">No value matches.</div>;
    if (col.type === "date") {
      const dated = list.values.filter((x) => x.d);
      const years = [...new Set(dated.map((x) => x.d!.slice(0, 4)))].sort().reverse();
      return (
        <>
          {years.map((y) => {
            const inYear = dated.filter((x) => x.d!.startsWith(y));
            return group(y, y, inYear, 0, () => [...new Set(inYear.map((x) => x.d!.slice(5, 7)))].sort().map((m) => {
              const inMonth = inYear.filter((x) => x.d!.slice(5, 7) === m);
              return group(MONTHS[Number(m) - 1], `${y}-${m}`, inMonth, 1, () => inMonth.map((x) => row(x, x.v, 2)));
            }));
          })}
          {list.values.filter((x) => !x.d).map((x) => row(x, x.v || "(Blanks)"))}
        </>
      );
    }
    return (
      <>
        {list.values.slice(0, limit).map((x) => row(x, x.v || "(Blanks)"))}
        {list.values.length > limit && <button type="button" className="btn sm" onClick={() => setLimit(limit + PAGE * 3)}>Show more ({(list.values.length - limit).toLocaleString()} left)</button>}
      </>
    );
  }

  const sorted = p.sorts.find((s) => s.col === col.i);
  const condRow = (n: number) => {
    const c = conds[n];
    const o = OPS[col.type].find((x) => x.op === c.op);
    const put = (patch: Partial<Cond>) => setConds((all) => all.map((x, k) => (k === n ? { ...x, ...patch } : x)));
    const box = (value: string, which: "a" | "b", label: string) => (
      <input type={o!.input ?? "text"} aria-label={label} placeholder={label} value={value} onChange={(e) => put({ [which]: e.target.value })} />
    );
    return (
      <div className="stack" style={{ gap: 6 }}>
        <select aria-label={n ? "Second condition" : "Condition"} value={c.op} onChange={(e) => put({ op: e.target.value, a: "", b: "" })}>
          <option value="">{n ? "Add a second condition…" : "Choose a condition…"}</option>
          {OPS[col.type].map((x) => <option key={x.op} value={x.op}>{x.label}</option>)}
        </select>
        {o && o.boxes > 0 && <div className="row" style={{ gap: 6 }}>{box(c.a, "a", o.boxes === 2 ? "From" : "Value")}{o.boxes === 2 && box(c.b, "b", "To")}</div>}
      </div>
    );
  };

  return (
    <dialog ref={dlg} className="dlg cm" onClose={p.onClose} onClick={(e) => e.target === dlg.current && p.onClose()} aria-label={`Sort and filter ${col.name}`}>
      <form className="cm-body" onSubmit={(e) => { e.preventDefault(); if (!nothing) ok(); }}>
        <div className="row between"><strong>{col.name}</strong><button type="button" className="btn sm" onClick={p.onClose}>Close</button></div>
        <div className="cm-sorts">
          {(["asc", "desc"] as const).map((d, n) => (
            <button key={d} type="button" className={`btn sm${sorted?.dir === d ? " pri" : ""}`} aria-pressed={sorted?.dir === d} onClick={() => { p.onSort(sorted?.dir === d ? null : d, false); p.onClose(); }}>{SORT_LABELS[col.type][n]}</button>
          ))}
        </div>
        {p.sorts.some((s) => s.col !== col.i) && (
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            <span className="small">Keep the current sort, then by this:</span>
            <button type="button" className="btn sm" onClick={() => { p.onSort("asc", true); p.onClose(); }}>Then ↑</button>
            <button type="button" className="btn sm" onClick={() => { p.onSort("desc", true); p.onClose(); }}>Then ↓</button>
          </div>
        )}
        <div className="row" style={{ gap: 6 }}>
          <button type="button" className="btn sm" onClick={() => { p.onHide(); p.onClose(); }}>Hide column</button>
          <button type="button" className="btn sm" onClick={() => { p.onFreeze(); p.onClose(); }}>{p.frozen ? "Unfreeze column" : "Freeze column"}</button>
        </div>

        <div className="seg" role="tablist">
          {p.canValues && <button type="button" role="tab" aria-selected={tab === "values"} className={tab === "values" ? "on" : ""} onClick={() => setTab("values")}>Filter by values</button>}
          <button type="button" role="tab" aria-selected={tab === "cond"} className={tab === "cond" ? "on" : ""} onClick={() => setTab("cond")}>Filter by condition</button>
        </div>

        {tab === "values" ? (
          <>
            <input type="search" aria-label="Search the values" placeholder="Search the values…" value={find} onChange={(e) => { setFind(e.target.value); setTouched(false); }} />
            <div className="row" style={{ gap: 12 }}>
              <button type="button" className="linkish" onClick={() => all(true)}>Select all{searching ? " found" : ""}</button>
              <button type="button" className="linkish" onClick={() => all(false)}>Clear{searching ? " found" : ""}</button>
              {list && <span className="small" style={{ marginLeft: "auto" }}>{list.distinct.toLocaleString()} {list.distinct === 1 ? "value" : "values"}</span>}
            </div>
            <div className="cm-list">{values()}</div>
            {list && list.distinct > list.values.length && <div className="small">Only the first {list.values.length.toLocaleString()} are listed. Search to reach the rest.</div>}
          </>
        ) : (
          <div className="stack" style={{ gap: 8 }}>
            {condRow(0)}
            {conds[0].op && (
              <>
                <div className="row" style={{ gap: 14 }}>
                  {(["and", "or"] as const).map((j) => <label key={j} className="row" style={{ gap: 6 }}><input type="radio" name="join" checked={join === j} onChange={() => setJoin(j)} />{j.toUpperCase()}</label>)}
                </div>
                {condRow(1)}
              </>
            )}
          </div>
        )}

        <div className="row between cm-foot">
          <button type="button" className="btn sm" disabled={!p.filter} onClick={() => { p.onApply(null); p.onClose(); }}>Clear filter</button>
          <div className="row" style={{ gap: 8 }}>
            {nothing && <span className="small">Tick at least one</span>}
            <button type="button" className="btn sm" onClick={p.onClose}>Cancel</button>
            <button type="submit" className="btn sm pri" disabled={nothing}>OK</button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
