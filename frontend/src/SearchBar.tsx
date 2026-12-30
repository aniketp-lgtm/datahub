// The search box of the searchable table: suggestions while typing, recent searches and the search options.
import { useEffect, useState } from "react";
import { api } from "./api";

export type Match = "all" | "any" | "phrase";
export type Search = { q: string; match: Match; exclude: string; inCols: number[]; messages: boolean };
type Col = { i: number; name: string };

export const plainName = (n: string) => n.toLowerCase().replace(/[^a-z0-9]/g, "");
const ALIASES: Record<string, string> = { city: "location", title: "jobtitle", designation: "jobtitle", role: "jobtitle", project: "fromproject", status: "lateststatus" };
export function columnNamed<T extends Col>(cols: T[], prefix: string): T | undefined {
  const want = plainName(prefix);
  for (const name of [want, ALIASES[want]]) {
    if (!name) continue;
    const found = cols.find((c) => plainName(c.name) === name) ?? cols.find((c) => plainName(c.name).startsWith(name));
    if (found) return found;
  }
}

/** What the search looks for, for marking it on screen: words for any column, and words tied to one column. */
export function searched(s: Search, cols: Col[]): { any: string[]; by: Map<number, string[]> } {
  const out = { any: [] as string[], by: new Map<number, string[]>() };
  if (s.match === "phrase") { if (s.q.trim()) out.any.push(s.q.trim()); return out; }
  for (const m of s.q.matchAll(/(-)?(?:([A-Za-z_][\w-]*):)?(?:"([^"]*)"?|(\S+))/g)) {
    const [, minus, prefix, quoted, word] = m;
    let value = quoted || word || "";
    const col = prefix && !value.startsWith("//") ? columnNamed(cols, prefix) : undefined;
    if (prefix && !col) value = `${prefix}:${value}`;
    if (!value || minus) continue;
    if (col) out.by.set(col.i, [...(out.by.get(col.i) ?? []), value]); else out.any.push(value);
  }
  return out;
}

const recentKey = (user: string) => `dh-recent:${user}`;
const recent = (user: string): string[] => { try { return JSON.parse(localStorage.getItem(recentKey(user)) || "[]"); } catch { return []; } };
function remember(user: string, q: string) {
  if (!q.trim()) return;
  try { localStorage.setItem(recentKey(user), JSON.stringify([q.trim(), ...recent(user).filter((x) => x !== q.trim())].slice(0, 8))); } catch { /* private mode */ }
}

type Suggestion = { label: string; q: string; note: string };
type Props = {
  user: string; search: Search; change: (c: Partial<Search>) => void;
  cols: Col[];                        // the columns this person may search
  hasMessages: boolean;
  valuesUrl: string; fileId: string | null;
};

export default function SearchBar({ user, search, change, cols, hasMessages, valuesUrl, fileId }: Props) {
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(-1);
  const [values, setValues] = useState<Suggestion[]>([]);
  const q = search.q;
  // the word being typed: [-][column:]["]text
  const token = q.match(/(^|\s)(-?)(?:([A-Za-z_][\w-]*):)?("?)([^"\s]*|(?<=")[^"]*)$/);
  const [before, minus, prefix, partial] = token ? [q.slice(0, token.index! + token[1].length), token[2], token[3], token[5]] : [q, "", undefined, ""];
  const column = prefix && search.match !== "phrase" ? columnNamed(cols, prefix) : undefined;

  useEffect(() => {
    if (!open || !column) { setValues([]); return; }
    let live = true;
    const t = setTimeout(() => {
      api<{ values: { v: string; n: number }[] }>(valuesUrl, { method: "POST", json: { file_id: fileId, col: column.i, find: partial } })
        .then((r) => live && setValues(r.values.filter((x) => x.v).slice(0, 8).map((x) => ({
          label: x.v, note: x.n.toLocaleString(), q: `${before}${minus}${prefix}:${/\s/.test(x.v) ? `"${x.v}"` : x.v} ` }))))
        .catch(() => {});
    }, 200);
    return () => { live = false; clearTimeout(t); };
  }, [open, column?.i, partial, valuesUrl]); // eslint-disable-line react-hooks/exhaustive-deps

  const list: Suggestion[] = !q ? recent(user).map((r) => ({ label: r, q: r, note: "recent" }))
    : column ? values
    : partial.length >= 2 && !prefix && search.match !== "phrase"
      ? cols.filter((c) => plainName(c.name).startsWith(plainName(partial)) && columnNamed(cols, plainName(c.name)) === c).slice(0, 5)
        .map((c) => ({ label: `${plainName(c.name)}:`, note: `search only ${c.name}`, q: `${before}${minus}${plainName(c.name)}:` }))
      : [];
  const pick = (s: Suggestion) => { change({ q: s.q }); setAt(-1); };
  const options = (search.match !== "all" ? 1 : 0) + (search.exclude ? 1 : 0) + (search.inCols.length ? 1 : 0);

  return (
    <div className="row" style={{ flex: "1 1 320px", gap: 8, flexWrap: "wrap" }}>
      <div className="sbox">
        <input type="search" role="combobox" aria-expanded={open && list.length > 0} aria-label="Search all columns" value={q}
          placeholder='Search… try asha "new delhi" -test company:acme'
          onChange={(e) => { change({ q: e.target.value }); setAt(-1); setOpen(true); }}
          onFocus={() => setOpen(true)}
          onBlur={() => { setOpen(false); remember(user, q); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown" && list.length) { e.preventDefault(); setOpen(true); setAt((at + 1) % list.length); }
            else if (e.key === "ArrowUp" && list.length) { e.preventDefault(); setAt((at <= 0 ? list.length : at) - 1); }
            else if (e.key === "Enter") { if (open && list[at]) pick(list[at]); else { remember(user, q); setOpen(false); } }
            else if (e.key === "Escape") setOpen(false);
          }} />
        {open && list.length > 0 && (
          <div className="card ssug" role="listbox">
            {list.map((s, n) => (
              <button key={s.q} type="button" role="option" aria-selected={n === at} onMouseDown={(e) => { e.preventDefault(); pick(s); }}>
                <span>{s.label}</span><span className="small">{s.note}</span>
              </button>
            ))}
          </div>
        )}
      </div>
      <details style={{ position: "relative" }}>
        <summary className="btn">Search options{options ? ` (${options})` : ""}</summary>
        <div className="card pad stack spop">
          <label>Match
            <select value={search.match} onChange={(e) => change({ match: e.target.value as Match })}>
              <option value="all">All the words</option><option value="any">Any of the words</option><option value="phrase">The exact phrase</option>
            </select>
          </label>
          <label>Leave out records with these words
            <input value={search.exclude} maxLength={200} onChange={(e) => change({ exclude: e.target.value })} />
          </label>
          {hasMessages && <label className="row" style={{ gap: 8 }}><input type="checkbox" checked={search.messages} onChange={(e) => change({ messages: e.target.checked })} />Also search message and reply text</label>}
          <div className="small">Search in {search.inCols.length ? `${search.inCols.length} chosen columns` : "all columns"}
            {search.inCols.length > 0 && <> · <button type="button" className="linkish" onClick={() => change({ inCols: [] })}>use all</button></>}</div>
          <div className="stack" style={{ gap: 2, maxHeight: 180, overflow: "auto" }}>
            {cols.map((c) => (
              <label key={c.i} className="row" style={{ gap: 8 }}>
                <input type="checkbox" checked={search.inCols.includes(c.i)} onChange={(e) => change({ inCols: e.target.checked ? [...search.inCols, c.i] : search.inCols.filter((x) => x !== c.i) })} />{c.name}
              </label>
            ))}
          </div>
          <div className="small">In the box: <code>"two words"</code> keeps them together, <code>-word</code> leaves it out, <code>company:acme</code> looks in one column.</div>
        </div>
      </details>
    </div>
  );
}
