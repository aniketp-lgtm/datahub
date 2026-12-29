import { useEffect, useRef, useState } from "react";

type Item = { id: string; name: string; built: boolean; prospects: number };

/** The projects a master sheet is made from: tick one or several, or all of them. Nothing changes until "Show". */
export default function ProjectPicker({ items, chosen, onChoose }: { items: Item[]; chosen: string[]; onChoose: (ids: string[]) => void }) {
  const box = useRef<HTMLDetailsElement>(null);
  const all = useRef<HTMLInputElement>(null);
  const [ticked, setTicked] = useState<string[]>(chosen);
  useEffect(() => setTicked(chosen), [chosen.join()]); // eslint-disable-line react-hooks/exhaustive-deps
  const every = items.length > 0 && items.every((x) => ticked.includes(x.id));
  useEffect(() => { if (all.current) all.current.indeterminate = !every && ticked.length > 0; }, [every, ticked.length]);
  useEffect(() => {
    const away = (e: Event) => { if (box.current?.open && !box.current.contains(e.target as Node)) { box.current.open = false; setTicked(chosen); } };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [chosen.join()]); // eslint-disable-line react-hooks/exhaustive-deps
  const label = chosen.length === 1 ? items.find((x) => x.id === chosen[0])?.name ?? "Choose projects"
    : chosen.length === items.length ? `All projects (${items.length})` : `${chosen.length} projects`;
  const show = () => { box.current!.open = false; onChoose(items.filter((x) => ticked.includes(x.id)).map((x) => x.id)); };
  return (
    <details ref={box} className="picker">
      <summary className="btn" aria-label={`Projects: ${label}`}><span className="picker-label">{label}</span> <span aria-hidden>▾</span></summary>
      <div className="card picker-menu">
        <label className="cm-value"><input ref={all} type="checkbox" checked={every} onChange={(e) => setTicked(e.target.checked ? items.map((x) => x.id) : [])} /><span><strong>Select all projects</strong></span></label>
        <div className="picker-list">
          {items.map((x) => (
            <label key={x.id} className="cm-value">
              <input type="checkbox" checked={ticked.includes(x.id)} onChange={(e) => setTicked((t) => (e.target.checked ? [...t, x.id] : t.filter((id) => id !== x.id)))} />
              <span title={x.name}>{x.name}</span><span className="num small">{x.built ? x.prospects.toLocaleString() : "building…"}</span>
            </label>
          ))}
        </div>
        <div className="row between cm-actions">
          <span className="small">{ticked.length ? `${ticked.length} ticked` : "Tick at least one"}</span>
          <button type="button" className="btn sm pri" disabled={!ticked.length} onClick={show}>Show master sheet</button>
        </div>
      </div>
    </details>
  );
}
