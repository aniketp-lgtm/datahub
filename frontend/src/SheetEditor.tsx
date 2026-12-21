import { KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, when } from "./api";
import { useApp } from "./ctx";

type Tab = { title: string; rows: string[][]; formulas: [number, number][] };
type Sheet = { title: string; url: string; rev: number; synced_at: string | null; error: string; tabs: Tab[]; can_edit: boolean };
type Editing = { row: number; col: number; seen: string; text: string };

const REFRESH_MS = 10000;
const SHOWN_ROWS = 500;
const letters = (col: number) => { let s = "", n = col + 1; while (n) { const r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = Math.floor((n - 1) / 26); } return s; };

/** A linked Google Sheet: DataHub's copy of it, kept up to date, with cells that can be edited.
    A save sends the value the person was looking at; the server refuses it if the cell has changed since. */
export default function SheetEditor({ fileId, onChanged }: { fileId: string; onChanged?: () => void }) {
  const { toast } = useApp();
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [error, setError] = useState("");
  const [tabName, setTabName] = useState("");
  const [editing, setEditing] = useState<Editing | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [newRow, setNewRow] = useState<string[] | null>(null);
  const [all, setAll] = useState(false);
  const rev = useRef(0);
  const busy = useRef(false);   // a save is in flight: a refresh must not put older data on screen

  const take = useCallback((s: Sheet) => {
    if (busy.current || s.rev < rev.current) return;
    rev.current = s.rev;
    setSheet(s);
    setError("");
  }, []);
  const load = useCallback((fresh: boolean) => api<Sheet>(`/files/${fileId}/sheet${fresh ? "?fresh=true" : ""}`).then(take).catch((e) => setError(e.message)), [fileId, take]);

  useEffect(() => {
    load(true);
    const t = window.setInterval(() => { if (!document.hidden) load(true); }, REFRESH_MS);
    return () => window.clearInterval(t);
  }, [load]);

  if (!sheet) return error ? <div className="error" role="alert">{error}</div> : <div className="card skel" role="status" aria-label="Loading"><i /><i /><i /><i /><i /></div>;

  const tab = sheet.tabs.find((t) => t.title === tabName) ?? sheet.tabs[0];
  const width = tab ? Math.max(1, ...tab.rows.map((r) => r.length)) : 1;
  const formulas = new Set((tab?.formulas ?? []).map(([r, c]) => `${r}:${c}`));
  const rows = tab ? (all ? tab.rows : tab.rows.slice(0, SHOWN_ROWS)) : [];

  const setCell = (row: number, col: number, value: string, newRev?: number) => {
    setSheet((s) => s && { ...s, rev: newRev ?? s.rev, tabs: s.tabs.map((t) => (t.title !== tab.title ? t : { ...t, rows: t.rows.map((r, i) => (i !== row ? r : r.map((v, j) => (j === col ? value : v)))) })) });
    if (newRev) rev.current = newRev;
  };

  const save = async () => {
    if (!editing || saving) return;
    const e = editing;
    if (e.text === e.seen) { setEditing(null); return; }
    setSaving(true);
    busy.current = true;
    try {
      const r = await api<{ rev: number; value: string }>(`/files/${fileId}/sheet/cells`, { method: "POST", json: { tab: tab.title, row: e.row, col: e.col, expected: e.seen, value: e.text } });
      setCell(e.row, e.col, r.value, r.rev);
      setNotice("");
      setEditing(null);
      onChanged?.();
    } catch (err) {
      const x = err as ApiError;
      if (x.data?.kind === "changed") {
        // Not saved, and nothing lost: the cell shows what is there now, and the person's text stays in the box.
        setCell(e.row, e.col, x.data.current);
        setEditing({ ...e, seen: x.data.current });
        setNotice(`${letters(e.col)}${e.row + 1} was changed to “${x.data.current}” while you were typing. Your text is still in the box: save again to replace it, or press Escape to keep theirs.`);
      } else {
        setNotice(x.message);
        setEditing(null);
        if (x.data?.kind === "moved") { busy.current = false; load(true); }
      }
    } finally {
      busy.current = false;
      setSaving(false);
    }
  };
  const keys = (ev: KeyboardEvent) => {
    if (ev.key === "Enter") { ev.preventDefault(); save(); }
    if (ev.key === "Escape") { setEditing(null); setNotice(""); }
  };
  const addRow = async () => {
    if (!newRow) return;
    setSaving(true);
    try {
      const s = await api<Sheet>(`/files/${fileId}/sheet/rows`, { method: "POST", json: { tab: tab.title, values: newRow } });
      rev.current = 0;
      take(s);
      setNewRow(null);
      toast("Row added to the sheet");
      onChanged?.();
    } catch (err: any) { toast(err.message); }
    setSaving(false);
  };
  const refresh = async () => {
    try { rev.current = 0; take(await api<Sheet>(`/files/${fileId}/sheet/refresh`, { method: "POST" })); toast("Copy refreshed from Google"); }
    catch (err: any) { toast(err.message); }
  };

  return (
    <div className="card">
      <div className="pad row between" style={{ borderBottom: "1px solid var(--line)" }}>
        <div>
          <h2>Linked Google Sheet</h2>
          <div className="small">
            The sheet lives in Google. This is DataHub's copy{sheet.synced_at ? `, last checked ${when(sheet.synced_at)}` : ""}.
            {sheet.can_edit ? " Click a cell to edit it: the change is written to the Google Sheet." : ""}
          </div>
        </div>
        <div className="row">
          <button className="btn sm" onClick={refresh}>Refresh now</button>
          <a className="btn sm" href={sheet.url} target="_blank" rel="noreferrer">Open in Google Sheets</a>
        </div>
      </div>
      {sheet.error && <div className="pad" style={{ paddingBottom: 0 }}><div className="error" role="alert">The copy could not be refreshed, so it may be out of date. {sheet.error}</div></div>}
      {notice && <div className="pad" style={{ paddingBottom: 0 }}><div className="banner" role="alert">{notice}</div></div>}
      {sheet.tabs.length > 1 && (
        <div className="pad row" role="group" aria-label="Tabs of the sheet" style={{ paddingBottom: 0 }}>
          {sheet.tabs.map((t) => <button key={t.title} className={"chip" + (t.title === tab.title ? " on" : "")} onClick={() => { setTabName(t.title); setEditing(null); setNewRow(null); }}>{t.title}</button>)}
        </div>
      )}
      {!tab || tab.rows.length === 0 ? <div className="empty">This tab is empty.</div> : (
        <div className="scroll" style={{ maxHeight: 620, overflowY: "auto", marginTop: 14, borderTop: "1px solid var(--line)" }}>
          <table className="grid-table sheet">
            <thead><tr><th></th>{Array.from({ length: width }, (_, c) => <th key={c}>{letters(c)}</th>)}</tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td className="rowno">{i + 1}</td>
                  {Array.from({ length: width }, (_, c) => {
                    const value = r[c] ?? "";
                    const isFormula = formulas.has(`${i}:${c}`);
                    const on = editing && editing.row === i && editing.col === c;
                    if (on) return <td key={c} className="editing"><input autoFocus aria-label={`Cell ${letters(c)}${i + 1}`} value={editing.text} readOnly={saving} onChange={(e) => setEditing({ ...editing, text: e.target.value })} onKeyDown={keys} onBlur={save} /></td>;
                    if (isFormula) return <td key={c} className="formula" title="Calculated by a formula. Edit it in Google Sheets.">{value}</td>;
                    if (!sheet.can_edit || c >= r.length) return <td key={c}>{value}</td>;
                    return <td key={c} className="can" tabIndex={0} title={value} onClick={() => setEditing({ row: i, col: c, seen: value, text: value })} onKeyDown={(e) => { if (e.key === "Enter" || e.key === "F2") { e.preventDefault(); setEditing({ row: i, col: c, seen: value, text: value }); } }}>{value}</td>;
                  })}
                </tr>
              ))}
              {newRow && (
                <tr>
                  <td className="rowno">+</td>
                  {Array.from({ length: width }, (_, c) => <td key={c} className="editing"><input aria-label={`New row, column ${letters(c)}`} autoFocus={c === 0} value={newRow[c] ?? ""} disabled={saving} onChange={(e) => setNewRow(newRow.map((v, j) => (j === c ? e.target.value : v)))} onKeyDown={(e) => { if (e.key === "Enter") addRow(); if (e.key === "Escape") setNewRow(null); }} /></td>)}
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
      <div className="tablefoot">
        <span className="small num">{tab ? `${tab.rows.length} ${tab.rows.length === 1 ? "row" : "rows"}` : ""}{tab && !all && tab.rows.length > SHOWN_ROWS && <> · showing the first {SHOWN_ROWS} <button className="linkish" onClick={() => setAll(true)}>Show all</button></>}</span>
        {sheet.can_edit && tab && (
          <div className="row">
            {newRow
              ? <><button className="btn sm pri" disabled={saving || !newRow.some((v) => v.trim())} onClick={addRow}>Save row</button><button className="btn sm" onClick={() => setNewRow(null)}>Cancel</button></>
              : <button className="btn sm" onClick={() => setNewRow(Array(width).fill(""))}>Add a row</button>}
          </div>
        )}
      </div>
    </div>
  );
}
