// Groups of conditions across different columns, joined with AND or OR.
import { useEffect, useRef, useState } from "react";
import { ColType, complete, Group, OPS, Rule } from "./filters";

type Col = { i: number; name: string; type: ColType; presenceOnly: boolean };
type Props = { cols: Col[]; groups: Group[]; join: "and" | "or"; onApply: (groups: Group[], join: "and" | "or") => void; onClose: () => void };

const blank = (col: number): Rule => ({ col, op: "", a: "", b: "" });

function Join({ value, onChange, label }: { value: "and" | "or"; onChange: (v: "and" | "or") => void; label: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      <button type="button" className={value === "and" ? "on" : ""} aria-pressed={value === "and"} onClick={() => onChange("and")}>AND</button>
      <button type="button" className={value === "or" ? "on" : ""} aria-pressed={value === "or"} onClick={() => onChange("or")}>OR</button>
    </div>
  );
}

export default function FilterBuilder(p: Props) {
  const dlg = useRef<HTMLDialogElement>(null);
  const first = p.cols[0]?.i ?? 0;
  const [groups, setGroups] = useState<Group[]>(p.groups.length ? p.groups : [{ join: "and", rules: [blank(first)] }]);
  const [join, setJoin] = useState(p.join);
  useEffect(() => { dlg.current!.showModal(); }, []);
  const set = (g: number, change: Partial<Group>) => setGroups((all) => all.map((x, n) => (n === g ? { ...x, ...change } : x)));
  const rule = (g: number, r: number, change: Partial<Rule>) => set(g, { rules: groups[g].rules.map((x, n) => (n === r ? { ...x, ...change } : x)) });
  const col = (i: number) => p.cols.find((c) => c.i === i) ?? p.cols[0];
  const ops = (c: Col) => OPS[c.type].filter((o) => !c.presenceOnly || o.op === "empty" || o.op === "filled");
  const apply = () => {
    p.onApply(groups.map((g) => ({ ...g, rules: g.rules.filter((r) => complete(r, col(r.col).type)) })).filter((g) => g.rules.length), join);
    p.onClose();
  };
  return (
    <dialog ref={dlg} className="dlg" style={{ width: "min(680px, calc(100vw - 24px))" }} onClose={p.onClose}>
      <form onSubmit={(e) => { e.preventDefault(); apply(); }}>
        <h2 style={{ margin: 0 }}>Conditions across columns</h2>
        <div className="stack" style={{ gap: 10, maxHeight: "55vh", overflow: "auto" }}>
          {groups.map((g, gi) => (
            <div key={gi} className="stack" style={{ gap: 8 }}>
              {gi > 0 && <div className="row" style={{ gap: 8 }}><Join label="Between groups" value={join} onChange={setJoin} /><span className="small">between groups</span></div>}
              <fieldset className="card pad stack" style={{ gap: 8 }}>
                <div className="row between">
                  <div className="row" style={{ gap: 8 }}><strong>Group {gi + 1}</strong><Join label={`Within group ${gi + 1}`} value={g.join} onChange={(v) => set(gi, { join: v })} /></div>
                  <button type="button" className="btn sm" onClick={() => setGroups(groups.filter((_, n) => n !== gi))}>Remove group</button>
                </div>
                {g.rules.map((r, ri) => {
                  const c = col(r.col), o = OPS[c.type].find((x) => x.op === r.op);
                  return (
                    <div key={ri} className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                      <select aria-label="Column" value={r.col} onChange={(e) => rule(gi, ri, blank(Number(e.target.value)))}>
                        {p.cols.map((x) => <option key={x.i} value={x.i}>{x.name}</option>)}
                      </select>
                      <select aria-label="Condition" value={r.op} onChange={(e) => rule(gi, ri, { op: e.target.value })}>
                        <option value="">Choose…</option>
                        {ops(c).map((x) => <option key={x.op} value={x.op}>{x.label}</option>)}
                      </select>
                      {!!o?.boxes && <input aria-label="Value" style={{ width: 150 }} type={o.input} value={r.a} onChange={(e) => rule(gi, ri, { a: e.target.value })} />}
                      {o?.boxes === 2 && <input aria-label="Second value" style={{ width: 150 }} type={o.input} value={r.b} onChange={(e) => rule(gi, ri, { b: e.target.value })} />}
                      <button type="button" className="btn sm" aria-label="Remove condition" onClick={() => set(gi, { rules: g.rules.filter((_, n) => n !== ri) })}>×</button>
                    </div>
                  );
                })}
                <div><button type="button" className="btn sm" disabled={g.rules.length >= 10} onClick={() => set(gi, { rules: [...g.rules, blank(first)] })}>Add condition</button></div>
              </fieldset>
            </div>
          ))}
          <div><button type="button" className="btn sm" disabled={groups.length >= 8} onClick={() => setGroups([...groups, { join: "and", rules: [blank(first)] }])}>Add group</button></div>
        </div>
        <div className="row between">
          <button type="button" className="btn" onClick={() => { p.onApply([], "and"); p.onClose(); }}>Remove all conditions</button>
          <div className="row"><button type="button" className="btn" onClick={p.onClose}>Cancel</button><button type="submit" className="btn pri">Apply</button></div>
        </div>
      </form>
    </dialog>
  );
}
