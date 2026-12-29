import { KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, when } from "./api";
import { useApp } from "./ctx";
import { copyInside, heldText, MARK } from "./guard";

type Tab = { title: string; rows: string[][]; formulas: [number, number][] };
type Sheet = { title: string; url: string; rev: number; synced_at: string | null; error: string; tabs: Tab[]; can_edit: boolean };
type Edit = { row: number; col: number; seen: string; text: string };
type Pos = { row: number; col: number };

const REFRESH_MS = 10000;
const SHOWN_ROWS = 500;
const ROWNO_W = 48;
const FORMULA_NOTE = "This cell is calculated by a formula. Edit it in Google Sheets.";
const letters = (col: number) => { let s = "", n = col + 1; while (n) { const r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = Math.floor((n - 1) / 26); } return s; };
const isNumber = (v: string) => /^[-+(]?[$€£]?\d[\d,]*(\.\d+)?%?\)?$/.test(v.trim());
const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

/** A linked Google Sheet: DataHub's copy of it, laid out like a spreadsheet and kept up to date.
    Keyboard: arrows and Tab move, Enter or typing edits, Delete clears, Escape cancels.
    A save sends the value the person was looking at; the server refuses it if the cell has changed since. */
export default function SheetEditor({ fileId, onChanged }: { fileId: string; onChanged?: () => void }) {
  const { toast, confirm } = useApp();
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [error, setError] = useState("");
  const [tabName, setTabName] = useState("");
  const [sel, setSel] = useState<Pos>({ row: 0, col: 0 });
  const [anchor, setAnchor] = useState<Pos>({ row: 0, col: 0 });   // the other corner of the selected block
  const press = useRef({ edit: false });   // whether the click in progress should start editing
  const [editing, setEditing] = useState<Edit | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [newRow, setNewRow] = useState<string[] | null>(null);
  const [all, setAll] = useState(false);
  const rev = useRef(0);
  const busy = useRef(false);        // a save is in flight: a refresh must not put older data on screen
  const savingRef = useRef(false);   // the same, for handlers that may run before the next render
  const grid = useRef<HTMLDivElement>(null);
  const wasEditing = useRef(false);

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

  const tab = sheet?.tabs.find((t) => t.title === tabName) ?? sheet?.tabs[0];
  const width = tab ? Math.max(1, ...tab.rows.map((r) => r.length)) : 1;
  const formulas = useMemo(() => new Set((tab?.formulas ?? []).map(([r, c]) => `${r}:${c}`)), [tab]);
  // Column widths follow the longest value near the top, as a spreadsheet would show them.
  const widths = useMemo(() => Array.from({ length: width }, (_, c) => {
    let longest = 0;
    for (const r of (tab?.rows ?? []).slice(0, 200)) longest = Math.max(longest, (r[c] ?? "").length);
    return Math.round(clamp(longest * 7.4 + 26, 90, 280));
  }), [tab, width]);
  const shown = tab ? (all ? tab.rows.length : Math.min(SHOWN_ROWS, tab.rows.length)) : 0;

  // After an edit ends, the keyboard goes back to the grid so the arrow keys keep working.
  useEffect(() => {
    if (wasEditing.current && !editing) grid.current?.focus({ preventScroll: true });
    wasEditing.current = !!editing;
  }, [editing]);
  // The selected cell is kept in view.
  useEffect(() => {
    grid.current?.querySelector(`[data-r="${sel.row}"][data-c="${sel.col}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [sel]);

  if (!sheet) return error ? <div className="error" role="alert">{error}</div> : <div className="card skel" role="status" aria-label="Loading"><i /><i /><i /><i /><i /></div>;
  if (!tab) return <div className="card empty">This Google Sheet has no tabs.</div>;

  const rows = tab.rows;
  const valueAt = (r: number, c: number) => rows[r]?.[c] ?? "";
  const isFormula = (r: number, c: number) => formulas.has(`${r}:${c}`);
  const editable = (r: number, c: number) => sheet.can_edit && !isFormula(r, c) && r < rows.length && c < (rows[r]?.length ?? 0);
  const select = (row: number, col: number, extend = false) => {
    const to = { row: clamp(row, 0, Math.max(0, shown - 1)), col: clamp(col, 0, width - 1) };
    setSel(to);
    if (!extend) setAnchor(to);
  };
  const block = { top: Math.min(anchor.row, sel.row), bottom: Math.max(anchor.row, sel.row), left: Math.min(anchor.col, sel.col), right: Math.max(anchor.col, sel.col) };
  const several = block.top !== block.bottom || block.left !== block.right;
  const inBlock = (r: number, c: number) => r >= block.top && r <= block.bottom && c >= block.left && c <= block.right;
  const span = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => from + i);
  const copyBlock = () => copyInside(span(block.top, block.bottom).map((r) => span(block.left, block.right).map((c) => valueAt(r, c).replace(/[\t\n]+/g, " ")).join("\t")).join("\n"));

  /** Pastes a block at the top left of the selection; `text` is rows of tab-separated cells. */
  const paste = async (text: string) => {
    if (!sheet.can_edit || savingRef.current) return;
    let values = text.replace(/\r/g, "").replace(/\n$/, "").split("\n").map((line) => line.split("\t"));
    const wide = Math.max(...values.map((r) => r.length));
    values = values.map((r) => [...r, ...Array(wide - r.length).fill("")]);
    // one value pasted over a selected block fills the block
    if (values.length === 1 && wide === 1 && several) values = span(block.top, block.bottom).map(() => span(block.left, block.right).map(() => values[0][0]));
    const expected = values.map((r, i) => r.map((_, j) => valueAt(block.top + i, block.left + j)));
    const over = expected.flat().filter((v) => v !== "").length;
    if (over && !(await confirm(`This replaces ${over} filled ${over === 1 ? "cell" : "cells"}, starting at ${letters(block.left)}${block.top + 1}.`, { title: "Paste over existing data?", action: "Paste" }))) return;
    savingRef.current = true;
    busy.current = true;
    setSaving(true);
    try {
      const s = await api<Sheet>(`/files/${fileId}/sheet/paste`, { method: "POST", json: { tab: tab.title, row: block.top, col: block.left, values, expected } });
      busy.current = false;
      rev.current = 0;
      take(s);
      setNotice("");
      setAnchor({ row: block.top, col: block.left });
      setSel({ row: block.top + values.length - 1, col: block.left + values[0].length - 1 });
      onChanged?.();
    } catch (err) {
      busy.current = false;
      setNotice((err as ApiError).message);
      load(true);
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };
  const startEdit = (row: number, col: number, text?: string) => {
    if (isFormula(row, col)) { setNotice(FORMULA_NOTE); return; }
    if (!editable(row, col)) return;
    setNotice("");
    setEditing({ row, col, seen: valueAt(row, col), text: text ?? valueAt(row, col) });
  };

  const setCell = (row: number, col: number, value: string, newRev?: number) => {
    setSheet((s) => s && { ...s, rev: newRev ?? s.rev, tabs: s.tabs.map((t) => (t.title !== tab.title ? t : { ...t, rows: t.rows.map((r, i) => (i !== row ? r : r.map((v, j) => (j === col ? value : v)))) })) });
    if (newRev) rev.current = newRev;
  };

  /** Saves the cell being edited (or `e`), then moves the selection by `move`, as a spreadsheet does. */
  const save = async (move?: [number, number], e: Edit | null = editing) => {
    if (!e || savingRef.current) return;
    const after = () => { if (move) select(e.row + move[0], e.col + move[1]); };
    if (e.text === e.seen) { setEditing(null); after(); return; }
    savingRef.current = true;
    busy.current = true;
    setSaving(true);
    try {
      const r = await api<{ rev: number; value: string }>(`/files/${fileId}/sheet/cells`, { method: "POST", json: { tab: tab.title, row: e.row, col: e.col, expected: e.seen, value: e.text } });
      setCell(e.row, e.col, r.value, r.rev);
      setNotice("");
      setEditing(null);
      after();
      onChanged?.();
    } catch (err) {
      const x = err as ApiError;
      if (x.data?.kind === "changed") {
        // Not saved, and nothing lost: the cell shows what is there now, and the person's text stays in the box.
        setCell(e.row, e.col, x.data.current);
        select(e.row, e.col);
        setEditing({ ...e, seen: x.data.current });
        setNotice(`${letters(e.col)}${e.row + 1} was changed to “${x.data.current}” while you were typing. Your text is still in the box: save again to replace it, or press Escape to keep theirs.`);
        window.requestAnimationFrame(() => grid.current?.querySelector<HTMLInputElement>("td.editing input")?.focus());
      } else {
        setNotice(x.message);
        setEditing(null);
        if (x.data?.kind === "moved") { busy.current = false; load(true); }
      }
    } finally {
      busy.current = false;
      savingRef.current = false;
      setSaving(false);
    }
  };

  const cellKeys = (ev: KeyboardEvent) => {
    if (ev.key === "Enter") { ev.preventDefault(); save([ev.shiftKey ? -1 : 1, 0]); }
    else if (ev.key === "Tab") { ev.preventDefault(); save([0, ev.shiftKey ? -1 : 1]); }
    else if (ev.key === "Escape") { setEditing(null); setNotice(""); }
  };
  const gridKeys = (ev: KeyboardEvent<HTMLDivElement>) => {
    if (editing || newRow || (ev.target as HTMLElement).tagName === "INPUT") return;
    const { row, col } = sel;
    const go = (dr: number, dc: number) => { ev.preventDefault(); select(row + dr, col + dc, ev.shiftKey && ev.key !== "Tab"); };
    if (ev.ctrlKey || ev.metaKey) {
      const k = ev.key.toLowerCase();
      if (k === "c") { ev.preventDefault(); copyBlock(); return; }
      if (k === "a") { ev.preventDefault(); setAnchor({ row: shown - 1, col: width - 1 }); setSel({ row: 0, col: 0 }); return; }
    }
    switch (ev.key) {
      case "ArrowDown": return go(1, 0);
      case "ArrowUp": return go(-1, 0);
      case "ArrowRight": return go(0, 1);
      case "ArrowLeft": return go(0, -1);
      case "Tab": return go(0, ev.shiftKey ? -1 : 1);
      case "Home": return go(0, -col);
      case "End": return go(0, width - 1 - col);
      case "PageDown": return go(15, 0);
      case "PageUp": return go(-15, 0);
      case "Enter": case "F2": ev.preventDefault(); return startEdit(row, col);
      case "Backspace": if (editable(row, col)) { ev.preventDefault(); startEdit(row, col, ""); } return;
      case "Delete":
        if (editable(row, col)) { ev.preventDefault(); if (valueAt(row, col) !== "") save(undefined, { row, col, seen: valueAt(row, col), text: "" }); }
        return;
      default:
        if (ev.key.length === 1 && !ev.ctrlKey && !ev.metaKey && !ev.altKey) { ev.preventDefault(); startEdit(row, col, ev.key); }
    }
  };
  // A click selects a cell; a second click on the selected cell (or a double click) edits it.
  // Dragging or Shift+click selects a block.
  const pressCell = (ev: React.MouseEvent, row: number, col: number) => {
    if (ev.button !== 0) return;
    press.current.edit = !editing && !ev.shiftKey && !several && sel.row === row && sel.col === col;
    select(row, col, ev.shiftKey);
    if (editing) return;   // leaving a cell saves it (its field loses focus)
    ev.preventDefault();
    grid.current?.focus({ preventScroll: true });
  };
  const dragOver = (ev: React.MouseEvent, row: number, col: number) => {
    if (ev.buttons !== 1 || editing || (row === sel.row && col === sel.col)) return;
    press.current.edit = false;
    select(row, col, true);
  };
  const clickCell = (row: number, col: number) => { if (press.current.edit) startEdit(row, col); };
  const pickColumn = (ev: React.MouseEvent, col: number) => {
    setAnchor((a) => ({ row: shown - 1, col: ev.shiftKey ? a.col : col }));
    setSel({ row: 0, col });
    grid.current?.focus({ preventScroll: true });
  };
  const pickRow = (ev: React.MouseEvent, row: number) => {
    setAnchor((a) => ({ row: ev.shiftKey ? a.row : row, col: width - 1 }));
    setSel({ row, col: 0 });
    grid.current?.focus({ preventScroll: true });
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
  const switchTab = (title: string) => { setTabName(title); setEditing(null); setNewRow(null); setSel({ row: 0, col: 0 }); setAnchor({ row: 0, col: 0 }); setAll(false); };

  const here = editing ?? { ...sel, seen: "", text: "" };
  const barText = editing ? editing.text : isFormula(sel.row, sel.col) ? "Calculated by a formula. Edit it in Google Sheets." : valueAt(sel.row, sel.col);

  return (
    <div className="card">
      <div className="pad row between" style={{ borderBottom: "1px solid var(--line)" }}>
        <div>
          <h2>Linked Google Sheet</h2>
          <div className="small">
            The sheet lives in Google. This is DataHub's copy{sheet.synced_at ? `, last checked ${when(sheet.synced_at)}` : ""}.
            {sheet.can_edit ? " Changes you make here are written to the Google Sheet." : ""}
          </div>
        </div>
        <div className="row">
          <button className="btn sm" onClick={refresh}>Refresh now</button>
          {sheet.url && <a className="btn sm" href={sheet.url} target="_blank" rel="noreferrer">Open in Google Sheets</a>}
        </div>
      </div>
      {sheet.error && <div className="pad" style={{ paddingBottom: 0 }}><div className="error" role="alert">The copy could not be refreshed, so it may be out of date. {sheet.error}</div></div>}
      {notice && <div className="pad" style={{ paddingBottom: 0 }}><div className="banner" role="alert">{notice}</div></div>}

      <div className="fbar" style={{ marginTop: notice || sheet.error ? 14 : 0 }}>
        <div className="namebox" aria-live="polite" aria-label="Selected cell">{rows.length ? `${letters(here.col)}${here.row + 1}` : ""}</div>
        <div className="fx" aria-hidden="true">ƒx</div>
        <div className={"fval" + (!editing && isFormula(sel.row, sel.col) ? " muted" : "")} title={barText} onClick={() => !editing && startEdit(sel.row, sel.col)}>{barText}</div>
      </div>

      {rows.length === 0 ? <div className="empty">This tab is empty.</div> : (
        <div className="sheet-scroll" ref={grid} tabIndex={0} onKeyDown={gridKeys}
          onCopy={(e) => { if ((e.target as HTMLElement).tagName === "INPUT") return; e.preventDefault(); copyBlock(); e.clipboardData.setData("text/plain", MARK); }}
          onPaste={(e) => {
            if (editing || newRow || (e.target as HTMLElement).tagName === "INPUT") return;
            e.preventDefault();
            const outside = e.clipboardData.getData("text/plain");
            const text = outside === MARK ? heldText() : outside;
            if (text) paste(text); else toast("Nothing to paste. Copy it again.");
          }}
          aria-label={`Spreadsheet, tab ${tab.title}. Arrow keys move between cells. Enter or typing edits the selected cell, Escape cancels.`}>
          <table className="grid-table sheet" style={{ width: ROWNO_W + widths.reduce((a, b) => a + b, 0) }}>
            <colgroup><col style={{ width: ROWNO_W }} />{widths.map((w, c) => <col key={c} style={{ width: w }} />)}</colgroup>
            <thead>
              <tr>
                <th className="corner" aria-label="Row numbers" />
                {widths.map((_, c) => <th key={c} className={c >= block.left && c <= block.right ? "sel" : ""} onClick={(e) => pickColumn(e, c)}>{letters(c)}</th>)}
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, shown).map((r, i) => (
                <tr key={i}>
                  <th scope="row" className={"rowno" + (i >= block.top && i <= block.bottom ? " sel" : "")} onClick={(e) => pickRow(e, i)}>{i + 1}</th>
                  {widths.map((_, c) => {
                    const value = r[c] ?? "";
                    const on = !!editing && editing.row === i && editing.col === c;
                    if (on) return (
                      <td key={c} className="editing" data-r={i} data-c={c}>
                        <input autoFocus aria-label={`Cell ${letters(c)}${i + 1}`} value={editing!.text} readOnly={saving} onChange={(e) => setEditing({ ...editing!, text: e.target.value })} onKeyDown={cellKeys} onBlur={() => save()} />
                      </td>
                    );
                    const formula = isFormula(i, c);
                    const cls = [sel.row === i && sel.col === c ? "selc" : "", several && inBlock(i, c) ? "insel" : "", editable(i, c) ? "can" : "", formula ? "formula" : "", isNumber(value) ? "right" : ""].filter(Boolean).join(" ");
                    return <td key={c} data-r={i} data-c={c} className={cls} title={formula ? FORMULA_NOTE : value} onMouseDown={(e) => pressCell(e, i, c)} onMouseEnter={(e) => dragOver(e, i, c)} onClick={() => clickCell(i, c)} onDoubleClick={() => startEdit(i, c)}>{value}</td>;
                  })}
                </tr>
              ))}
              {newRow && (
                <tr>
                  <th scope="row" className="rowno">+</th>
                  {widths.map((_, c) => <td key={c} className="editing"><input aria-label={`New row, column ${letters(c)}`} autoFocus={c === 0} value={newRow[c] ?? ""} readOnly={saving} onChange={(e) => setNewRow(newRow.map((v, j) => (j === c ? e.target.value : v)))} onKeyDown={(e) => { if (e.key === "Enter") addRow(); if (e.key === "Escape") setNewRow(null); }} /></td>)}
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      <div className="sheet-foot">
        <div className="sheet-tabs" role="group" aria-label="Tabs of the sheet">
          {sheet.tabs.map((t) => <button key={t.title} className={"sheet-tab" + (t.title === tab.title ? " on" : "")} aria-pressed={t.title === tab.title} onClick={() => switchTab(t.title)}>{t.title}</button>)}
        </div>
        <div className="tools">
          <span className="small num">{rows.length} {rows.length === 1 ? "row" : "rows"}{!all && rows.length > SHOWN_ROWS && <> · showing the first {SHOWN_ROWS} <button className="linkish" onClick={() => setAll(true)}>Show all</button></>}</span>
          {sheet.can_edit && (
            newRow
              ? <><button className="btn sm pri" disabled={saving || !newRow.some((v) => v.trim())} onClick={addRow}>Save row</button><button className="btn sm" onClick={() => setNewRow(null)}>Cancel</button></>
              : <button className="btn sm" onClick={() => setNewRow(Array(width).fill(""))}>Add a row</button>
          )}
        </div>
      </div>
    </div>
  );
}
