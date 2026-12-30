// Colour cells or rows that meet a condition. The rules are each person's own and can travel inside a saved view.
import { useEffect, useRef, useState } from "react";
import { ColType, complete, Highlight, OPS } from "./filters";

type Col = { i: number; name: string; type: ColType; presenceOnly: boolean };
export const COLOURS = ["yellow", "green", "red", "blue", "purple"] as const;
type Props = { cols: Col[]; rules: Highlight[]; onApply: (rules: Highlight[]) => void; onClose: () => void };

export default function HighlightRules(p: Props) {
  const dlg = useRef<HTMLDialogElement>(null);
  const blank = (col: number): Highlight => ({ col, op: "", a: "", b: "", colour: "yellow", target: "cell" });
  const first = p.cols[0]?.i ?? 0;
  const [rules, setRules] = useState<Highlight[]>(p.rules.length ? p.rules : [blank(first)]);
  useEffect(() => { dlg.current!.showModal(); }, []);
  const set = (n: number, c: Partial<Highlight>) => setRules((all) => all.map((x, k) => (k === n ? { ...x, ...c } : x)));
  const col = (i: number) => p.cols.find((c) => c.i === i) ?? p.cols[0];
  return (
    <dialog ref={dlg} className="dlg" style={{ width: "min(780px, calc(100vw - 24px))" }} onClose={p.onClose}>
      <form onSubmit={(e) => { e.preventDefault(); p.onApply(rules.filter((r) => complete(r, col(r.col).type))); p.onClose(); }}>
        <h2 style={{ margin: 0 }}>Highlight rules</h2>
        <div className="small">The first rule that fits a cell or row decides its colour.</div>
        <div className="stack" style={{ gap: 8, maxHeight: "55vh", overflow: "auto" }}>
          {rules.map((r, n) => {
            const c = col(r.col), o = OPS[c.type].find((x) => x.op === r.op);
            return (
              <div key={n} className="row card pad" style={{ gap: 6, flexWrap: "wrap" }}>
                <select aria-label="Column" value={r.col} onChange={(e) => set(n, { col: Number(e.target.value), op: "", a: "", b: "" })}>
                  {p.cols.map((x) => <option key={x.i} value={x.i}>{x.name}</option>)}
                </select>
                <select aria-label="Condition" value={r.op} onChange={(e) => set(n, { op: e.target.value })}>
                  <option value="">Choose…</option>
                  {OPS[c.type].filter((x) => !c.presenceOnly || x.op === "empty" || x.op === "filled").map((x) => <option key={x.op} value={x.op}>{x.label}</option>)}
                </select>
                {!!o?.boxes && <input aria-label="Value" style={{ width: 130 }} type={o.input} value={r.a} onChange={(e) => set(n, { a: e.target.value })} />}
                {o?.boxes === 2 && <input aria-label="Second value" style={{ width: 130 }} type={o.input} value={r.b} onChange={(e) => set(n, { b: e.target.value })} />}
                <select aria-label="Colour" value={r.colour} onChange={(e) => set(n, { colour: e.target.value as Highlight["colour"] })}>
                  {COLOURS.map((x) => <option key={x} value={x}>{x[0].toUpperCase() + x.slice(1)}</option>)}
                </select>
                <span className={`swatch hl-${r.colour}`} aria-hidden />
                <select aria-label="What to colour" value={r.target} onChange={(e) => set(n, { target: e.target.value as "cell" | "row" })}>
                  <option value="cell">the cell</option><option value="row">the whole row</option>
                </select>
                <button type="button" className="btn sm" aria-label="Remove rule" onClick={() => setRules(rules.filter((_, k) => k !== n))}>×</button>
              </div>
            );
          })}
          <div><button type="button" className="btn sm" disabled={rules.length >= 10} onClick={() => setRules([...rules, blank(first)])}>Add rule</button></div>
        </div>
        <div className="row between">
          <button type="button" className="btn" onClick={() => { p.onApply([]); p.onClose(); }}>Remove all rules</button>
          <div className="row"><button type="button" className="btn" onClick={p.onClose}>Cancel</button><button type="submit" className="btn pri">Apply</button></div>
        </div>
      </form>
    </dialog>
  );
}
