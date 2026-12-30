// Find in the table (Ctrl or ⌘ + F): steps through the cells that hold a word, without hiding any row.
import { useEffect, useRef, useState } from "react";
import { api } from "./api";

type Props = {
  url: string; query: string; cols: number[];
  go: (row: number, col: number) => void; onText: (text: string) => void; onClose: () => void;
};

export default function FindBar({ url, query, cols, go, onText, onClose }: Props) {
  const [text, setText] = useState("");
  const [found, setFound] = useState<{ total: number; hits: [number, number][] } | null>(null);
  const [at, setAt] = useState(0);
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => { box.current?.focus(); }, []);
  const columns = cols.join();
  useEffect(() => {
    setFound(null);
    if (!text.trim() || !query) { onText(""); return; }
    let live = true;
    const t = setTimeout(() => {
      api<{ total: number; hits: [number, number][] }>(url, { method: "POST", json: { ...JSON.parse(query), find: text, cols } })
        .then((r) => { if (!live) return; setFound(r); setAt(0); onText(text.trim()); if (r.hits.length) go(r.hits[0][0], r.hits[0][1]); })
        .catch(() => {});
    }, 300);
    return () => { live = false; clearTimeout(t); };
  }, [text, query, url, columns]); // eslint-disable-line react-hooks/exhaustive-deps
  const step = (by: number) => {
    if (!found?.hits.length) return;
    const next = (at + by + found.hits.length) % found.hits.length;
    setAt(next);
    go(found.hits[next][0], found.hits[next][1]);
  };
  return (
    <div className="row vbar" role="search">
      <input ref={box} type="text" aria-label="Find in table" placeholder="Find in table…" value={text} maxLength={200} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); step(e.shiftKey ? -1 : 1); } else if (e.key === "Escape") { e.stopPropagation(); onClose(); } }} />
      <span className="small" role="status">{!text.trim() ? "" : !found ? "Looking…" : !found.total ? "Not found" : `${(at + 1).toLocaleString()} of ${found.total.toLocaleString()}${found.total > found.hits.length ? ` (first ${found.hits.length.toLocaleString()} can be stepped through)` : ""}`}</span>
      <button type="button" className="btn sm" disabled={!found?.hits.length} onClick={() => step(-1)}>‹ Previous</button>
      <button type="button" className="btn sm" disabled={!found?.hits.length} onClick={() => step(1)}>Next ›</button>
      <button type="button" className="btn sm" onClick={onClose}>Close</button>
    </div>
  );
}
