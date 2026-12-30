// A linked Google Sheet in a full spreadsheet grid (Univer, open source). Google stays the source of truth:
// every change the grid makes to a value is sent to the server with what was there before, and refused if
// someone else changed it meanwhile. Only values are saved; anything else is switched off for now.
import { useCallback, useEffect, useRef, useState } from "react";
import { createUniver, IUndoRedoService, LocaleType, mergeLocales } from "@univerjs/presets";
import { UniverSheetsCorePreset } from "@univerjs/preset-sheets-core";
import coreEn from "@univerjs/preset-sheets-core/locales/en-US";
import { UniverSheetsFindReplacePreset } from "@univerjs/preset-sheets-find-replace";
import findEn from "@univerjs/preset-sheets-find-replace/locales/en-US";
import "@univerjs/preset-sheets-core/lib/index.css";
import "@univerjs/preset-sheets-find-replace/lib/index.css";
import { api, when } from "./api";
import { useApp } from "./ctx";
import { copyInside, heldText, MARK } from "./guard";
import { shiftFormula } from "./formulaRefs";

type Tab = { title: string; rows: string[][]; formulas: [number, number, string?][]; errors?: [number, number, string][]; color?: string };
type Sheet = { title: string; url: string; rev: number; synced_at: string | null; error: string; tabs: Tab[]; can_edit: boolean; can_restructure: boolean };
type Change = { row: number; col: number; expected: string; value: string };

const REFRESH_MS = 10000;
const COPY_ROWS = 1000;
const LOCKED_NOTE = "This formula has not been read yet. Press Refresh now.";
const NOT_YET = "Not available in DataHub yet.";
// Commands that change something DataHub does not save yet (layout, formatting, tabs).
const UNSAVED = /^sheets?\.(command|operation)\.(insert|remove|delete|move-(rows|cols|range)|add-|merge|copy-sheet|hide|apply-format|set-range-(?!values)|set-worksheet-(hidden|show)|set-tab-color|set-border|set-style|set-(horizontal|vertical|text)-|paste-(format|col-width|besides)|text-to-number|split|reorder|sort|numfmt|clear-selection-format|.*protection|.*permission)|^sheet\.command\.(add-worksheet-merge|remove-worksheet-merge)/;
const HIDDEN = ["sheet.menu.copy-special", "sheet.menu.paste-special", "sheet.menu.cell-insert", "sheet.menu.delete", "sheet.contextMenu.permission", "sheet.contextMenu.text-to-number",
  "sheet.command.hide-row-confirm", "sheet.command.hide-col-confirm", "sheet.command.hide-sheet", "sheet.command.set-worksheet-show"];
// Rows, columns and tabs: hidden from people who may not change them.
const LAYOUT_MENUS = ["insert-multi-rows-above", "insert-multi-rows-after", "insert-multi-cols-before", "insert-multi-cols-right", "remove-row-confirm", "remove-col-confirm", "remove-sheet-confirm", "copy-sheet", "set-tab-color"].map((c) => `sheet.command.${c}`).concat("sheet.operation.rename-sheet");
const STYLES = { t: { n: { pattern: "@@@" } }, n: { n: { pattern: "@@@" }, ht: 3 } };   // text, and text that reads as a number
const isNumber = (v: string) => /^[-+(]?[$€£₹]?\d[\d,]*(\.\d+)?%?\)?$/.test(v.trim());
// Every cell is text, so what is typed is kept exactly ("0098" stays "0098", "13/02" never becomes a date).
// `v` is what the cell shows (for a formula, Google's result) and `f` its formula. The grid never calculates.
const cell = (v: string, f: string | null = null) => ({ v, t: 1, s: isNumber(v) ? "n" : "t", p: null, f, si: null });
const shownAt = (tab: Tab, r: number, c: number) => tab.rows[r]?.[c] ?? "";
const formulasOf = (tab: Tab) => new Map(tab.formulas.map(([r, c, f]) => [`${r}:${c}`, f ?? ""]));

function workbookOf(id: string, sheet: Sheet) {
  const sheets: Record<string, object> = {};
  sheet.tabs.forEach((tab, i) => {
    const width = Math.max(0, ...tab.rows.map((r) => r.length));
    const rowCount = Math.max(tab.rows.length + 100, 200), columnCount = Math.max(width + 5, 26);
    const cellData: Record<number, Record<number, object>> = {};
    const formulas = formulasOf(tab);
    for (let r = 0; r < rowCount; r++) {
      cellData[r] = {};
      for (let c = 0; c < columnCount; c++) cellData[r][c] = cell(shownAt(tab, r, c), formulas.get(`${r}:${c}`) || null);
    }
    const columnData = Object.fromEntries(Array.from({ length: width }, (_, c) => {
      const longest = Math.max(0, ...tab.rows.slice(0, 200).map((r) => (r[c] ?? "").length));
      return [c, { w: Math.round(Math.max(90, Math.min(280, longest * 7.4 + 26))) }];
    }));
    sheets[`s${i}`] = { id: `s${i}`, name: tab.title, tabColor: tab.color ?? "", rowCount, columnCount, cellData, columnData };
  });
  return { id, sheetOrder: sheet.tabs.map((_, i) => `s${i}`), styles: STYLES, sheets };
}
const columnName = (col: number) => { let s = "", n = col + 1; while (n) { s = String.fromCharCode(65 + ((n - 1) % 26)) + s; n = Math.floor((n - 1) / 26); } return s; };
const shape = (s: Sheet) => s.tabs.map((t) => `${t.title}\u0001${t.color ?? ""}`).join("\u0000");

export default function SheetGrid({ fileId }: { fileId: string }) {
  const { toast, confirm } = useApp();
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(0);
  const [build, setBuild] = useState(0);        // bumped when the grid has to be made again (tabs or size changed)
  const host = useRef<HTMLDivElement>(null);
  const latest = useRef<Sheet | null>(null);    // what the grid shows, including edits still on their way
  const grid = useRef<{ api: any; unit: string; clearUndo: () => void } | null>(null);
  const applying = useRef(false);               // the change under way is ours, not the person's
  const editing = useRef(false);
  const reshaping = useRef(false);             // a change to rows, columns or tabs is on its way
  const showTab = useRef("");                  // the tab to be on once the grid is made again
  const pending = useRef(0);                    // cells not saved yet
  const unsent = useRef(new Map<string, Map<string, Change>>());   // tab title -> cell -> change
  const sending = useRef(false);
  const ask = useRef({ toast, confirm });
  ask.current = { toast, confirm };

  /** Puts a value in the grid without it counting as an edit (and without an undo step). */
  const paint = useCallback((tab: number, cells: { row: number; col: number }[]) => {
    const g = grid.current;
    if (!g || !cells.length) return;
    const cellValue: Record<number, Record<number, object>> = {};
    const now = latest.current!.tabs[tab], formulas = formulasOf(now);
    for (const c of cells) (cellValue[c.row] ??= {})[c.col] = cell(shownAt(now, c.row, c.col), formulas.get(`${c.row}:${c.col}`) || null);
    applying.current = true;
    try { g.api.syncExecuteCommand("sheet.mutation.set-range-values", { unitId: g.unit, subUnitId: `s${tab}`, cellValue }); }
    finally { applying.current = false; }
  }, []);

  /** Brings the grid up to what the server says. */
  const take = useCallback((s: Sheet) => {
    const old = latest.current;
    if (old && s.rev < old.rev) return;
    latest.current = s;
    setSheet(s);
    setError("");
    const g = grid.current;
    if (!old || !g) return;
    const size = (t: Tab) => [t.rows.length, Math.max(0, ...t.rows.map((r) => r.length))];
    if (shape(old) !== shape(s) || old.can_edit !== s.can_edit || old.can_restructure !== s.can_restructure || s.tabs.some((t, i) => { const [r, c] = size(t), [or, oc] = size(old.tabs[i]); return r > or + 100 || c > oc + 5; })) {
      setBuild((n) => n + 1);
      return;
    }
    let others = false;
    s.tabs.forEach((tab, i) => {
      const was = old.tabs[i], changes: { row: number; col: number }[] = [];
      const before = formulasOf(was), after = formulasOf(tab);
      for (let r = 0; r < Math.max(tab.rows.length, was.rows.length); r++)
        for (let c = 0; c < Math.max(tab.rows[r]?.length ?? 0, was.rows[r]?.length ?? 0); c++) {
          const f0 = before.get(`${r}:${c}`), f1 = after.get(`${r}:${c}`);
          const shown = shownAt(tab, r, c) !== shownAt(was, r, c);
          if (!shown && f0 === f1) continue;
          changes.push({ row: r, col: c });
          // a formula's result moving on is not somebody's edit
          others ||= (f0 ?? "").toLowerCase() !== (f1 ?? "").toLowerCase() || (f1 === undefined && shown);
        }
      paint(i, changes);
    });
    if (others) g.clearUndo();   // undo must never take back what someone else did
  }, [paint]);

  const load = useCallback((fresh: boolean) => {
    if (pending.current || editing.current || reshaping.current) return Promise.resolve();
    return api<Sheet>(`/files/${fileId}/sheet${fresh ? "?fresh=true" : ""}`)
      .then((s) => { if (!pending.current && !editing.current && !reshaping.current) take(s); })
      .catch((e) => setError(e.message));
  }, [fileId, take]);

  useEffect(() => {
    load(true);
    const t = window.setInterval(() => { if (!document.hidden) load(true); }, REFRESH_MS);
    return () => window.clearInterval(t);
  }, [load]);

  const count = useCallback(() => {
    pending.current = [...unsent.current.values()].reduce((n, m) => n + m.size, 0);
    setSaving(pending.current);
  }, []);

  /** Sends what is waiting, one request at a time. Everything typed meanwhile goes together in the next one,
      which spares Google's limit on requests. When Google is busy, the changes are kept and sent again. */
  const flush = useCallback(async () => {
    if (sending.current) return;
    sending.current = true;
    while (unsent.current.size) {
      const [title, cells] = unsent.current.entries().next().value!;
      const batch = [...cells.entries()];
      const cellsSent = new Set(batch.map(([key]) => key));
      try {
        const s = await api<Sheet>(`/files/${fileId}/sheet/edit`, { method: "POST", json: { tab: title, cells: batch.map(([, c]) => c) } });
        setNotice("");
        for (const [key, sent] of batch) {
          const now = cells.get(key)!;
          if (now === sent) cells.delete(key);
          else cells.set(key, { ...now, expected: sent.value });   // changed again while this was on its way
        }
        if (!cells.size) unsent.current.delete(title);
        count();
        if (!pending.current) {
          take(s);
          const tab = s.tabs.find((t) => t.title === title);
          const wrong = tab?.errors?.find(([r, c]) => cellsSent.has(`${r}:${c}`));
          if (wrong) setNotice(`${columnName(wrong[1])}${wrong[0] + 1}: ${wrong[2] || "the formula has an error."}`);
        }
      } catch (e) {
        const message = (e as Error).message;
        if (/limiting requests/i.test(message)) {
          setNotice("Google is busy. Your changes are kept and will be saved in a moment. Keep this page open.");
          await new Promise((done) => setTimeout(done, 15000));
          continue;
        }
        unsent.current.clear();
        count();
        setNotice(message);
        const s = await api<Sheet>(`/files/${fileId}/sheet?fresh=true`).catch(() => null);
        if (s) { take(s); grid.current?.clearUndo(); }
      }
    }
    sending.current = false;
  }, [fileId, take, count]);

  /** What the person just changed in the grid: show it, then send it. */
  const send = useCallback((tab: number, changes: Change[]) => {
    const now = latest.current!, title = now.tabs[tab].title;
    const rows = now.tabs[tab].rows.map((r) => [...r]);
    const formulas = formulasOf(now.tabs[tab]);
    const cells = unsent.current.get(title) ?? new Map<string, Change>();
    for (const c of changes) {
      while (rows.length <= c.row) rows.push([]);
      while (rows[c.row].length <= c.col) rows[c.row].push("");
      const isFormula = c.value.startsWith("=");
      rows[c.row][c.col] = isFormula ? "…" : c.value;      // Google's result arrives with the save
      if (isFormula) formulas.set(`${c.row}:${c.col}`, c.value);
      else formulas.delete(`${c.row}:${c.col}`);
      const key = `${c.row}:${c.col}`, waiting = cells.get(key);
      cells.set(key, waiting ? { ...c, expected: waiting.expected } : c);
    }
    unsent.current.set(title, cells);
    const list = [...formulas].map(([key, f]) => [...key.split(":").map(Number), f] as [number, number, string]);
    latest.current = { ...now, tabs: now.tabs.map((t, i) => (i === tab ? { ...t, rows, formulas: list } : t)) };
    count();
    flush();
  }, [count, flush]);

  /** Rows, columns and tabs are changed in Google first; the grid is then made again from the result. */
  const reshape = useCallback(async (change: Record<string, unknown>, show?: string) => {
    if (pending.current || reshaping.current) { ask.current.toast("Still saving. Try again in a moment."); return; }
    reshaping.current = true;
    setNotice("Changing the sheet…");
    try {
      const s = await api<Sheet>(`/files/${fileId}/sheet/layout`, { method: "POST", json: { rev: latest.current!.rev, ...change } });
      showTab.current = show ?? String(change.tab ?? "");
      latest.current = s;
      setSheet(s);
      setNotice("");
      setBuild((n) => n + 1);
    } catch (e) {
      setNotice((e as Error).message);
      const s = await api<Sheet>(`/files/${fileId}/sheet?fresh=true`).catch(() => null);
      if (s) take(s);
    } finally {
      reshaping.current = false;
    }
  }, [fileId, take]);

  const ready = !!sheet && sheet.tabs.length > 0;
  useEffect(() => {
    if (!ready || !host.current) return;
    const box = document.createElement("div");
    box.style.height = "100%";
    host.current.appendChild(box);
    const { univer, univerAPI } = createUniver({
      locale: LocaleType.EN_US,
      locales: { [LocaleType.EN_US]: mergeLocales(coreEn, findEn) },
      presets: [
        UniverSheetsCorePreset({ container: box, toolbar: false, disableTextFormatAlert: true, disableTextFormatMark: true, menu: Object.fromEntries([...HIDDEN, ...(latest.current!.can_restructure ? [] : LAYOUT_MENUS)].map((id) => [id, { hidden: true }])), sheets: { disableForceStringAlert: true, disableForceStringMark: true } }),
        UniverSheetsFindReplacePreset(),
      ],
    });
    const fx = univerAPI as any;
    const unit = `file-${fileId}-${build}`;
    const start = latest.current!;
    // The grid's own calculator stays off: what formulas show is what Google worked out.
    const noCalc = fx.addEvent(fx.Event.BeforeCommandExecute, (e: any) => { if (e.id === "formula.mutation.set-formula-calculation-start") e.cancel = true; });
    applying.current = true;
    const book = fx.createWorkbook(workbookOf(unit, start));
    if (!start.can_edit) book.setEditable?.(false);
    const wanted = start.tabs.findIndex((t) => t.title === showTab.current);
    if (wanted > 0) book.setActiveSheet(`s${wanted}`);
    applying.current = false;
    const undo = (univer as any).__getInjector().get(IUndoRedoService);
    grid.current = { api: fx, unit, clearUndo: () => undo.clearUndoRedo(unit) };
    editing.current = false;

    const tabNo = (subUnit: string) => Number(subUnit.slice(1));
    const formulaAt = (tab: number, row: number, col: number) => latest.current!.tabs[tab].formulas.find(([r, c]) => r === row && c === col);
    /** What the cell holds: its formula if it has one, else the value. */
    const textAt = (tab: number, row: number, col: number) => formulaAt(tab, row, col)?.[2] || shownAt(latest.current!.tabs[tab], row, col);
    // what was last copied here, so a paste can bring formulas along with their references moved
    let memory: { text: string; row: number; col: number; holds: string[][]; cut: boolean } | null = null;

    const activeBlock = () => {
      const ws = fx.getActiveWorkbook()?.getActiveSheet();
      const r = ws?.getSelection()?.getActiveRange();
      return r ? { ws, tab: tabNo(ws.getSheetId()), row: r.getRow(), col: r.getColumn(), height: r.getHeight(), width: r.getWidth() } : null;
    };
    const copy = (cut: boolean) => {
      const b = activeBlock();
      if (!b) return;
      // a whole column is every row of the grid: only the rows that hold something are worth copying
      const filled = latest.current!.tabs[b.tab].rows.length;
      const height = Math.max(1, Math.min(b.height, filled - b.row));
      if (height > COPY_ROWS) { ask.current.toast(`Copy at most ${COPY_ROWS.toLocaleString()} rows at once.`); return; }
      const each = <T,>(of: (r: number, c: number) => T) => Array.from({ length: height }, (_, r) => Array.from({ length: b.width }, (_, c) => of(b.row + r, b.col + c)));
      const text = each((r, c) => shownAt(latest.current!.tabs[b.tab], r, c).replace(/[\t\n]+/g, " ")).map((line) => line.join("\t")).join("\n");
      memory = { text, row: b.row, col: b.col, holds: each((r, c) => textAt(b.tab, r, c)), cut };
      copyInside(text);
      if (cut && latest.current!.can_edit) b.ws.getRange(b.row, b.col, height, b.width).setValues(Array.from({ length: height }, () => Array.from({ length: b.width }, () => cell(""))));
    };
    const paste = async (text: string) => {
      const b = activeBlock();
      if (!b || !latest.current!.can_edit || !text) return;
      const own = memory?.text === text ? memory : null;
      let values = own ? own.holds.map((r) => [...r]) : text.replace(/\r/g, "").replace(/\n$/, "").split("\n").map((line) => line.split("\t"));
      const wide = Math.max(...values.map((r) => r.length));
      values = values.map((r) => [...r, ...Array(wide - r.length).fill("")]);
      // one value pasted over a selected block fills the block
      if (values.length === 1 && wide === 1) values = Array.from({ length: b.height }, () => Array(b.width).fill(values[0][0]));
      const over = values.reduce((n, r, i) => n + r.filter((_, j) => textAt(b.tab, b.row + i, b.col + j) !== "").length, 0);
      if (values.length * values[0].length > 10000) { ask.current.toast("That is too much to paste at once."); return; }
      if (over > 1 && !(await ask.current.confirm(`This replaces ${over} filled cells.`, { title: "Paste over existing data?", action: "Paste" }))) return;
      // copied formulas point the same number of cells away from where they land; cut ones keep pointing where they did
      const height = own?.holds.length ?? 0, width = own?.holds[0].length ?? 0;
      const moved = values.map((r, i) => r.map((v, j) => (own && !own.cut && v.startsWith("=") ? shiftFormula(v, b.row + i - (own.row + (i % height)), b.col + j - (own.col + (j % width))) : v)));
      try { b.ws.getRange(b.row, b.col, moved.length, moved[0].length).setValues(moved.map((r) => r.map((v) => (v.startsWith("=") ? cell("…", v) : cell(v))))); }
      catch { ask.current.toast("That does not fit in the sheet from this cell."); }
    };

    const newName = (base: string) => {
      const taken = latest.current!.tabs.map((t) => t.title.toLowerCase());
      let name = base;
      for (let n = 2; taken.includes(name.toLowerCase()); n++) name = `${base} ${n}`;
      return name;
    };
    /** True when the command was one for rows, columns or tabs, and has been dealt with. */
    const layout = (id: string, p: any): boolean => {
      const now = latest.current!;
      const b = activeBlock();
      const at = p?.subUnitId ? tabNo(p.subUnitId) : b?.tab ?? tabNo(fx.getActiveWorkbook().getActiveSheet().getSheetId());
      const tab = now.tabs[at]?.title;
      const name = id.replace(/^sheet\.(command|operation)\./, "");
      const insert = /^insert-multi-(rows|cols)-(above|after|before|right)$/.exec(name);
      const remove = /^remove-(row|col)-confirm$/.exec(name);
      if (!insert && !remove && !["move-rows", "move-cols", "insert-sheet", "remove-sheet-confirm", "copy-sheet", "set-worksheet-name", "set-worksheet-order", "set-tab-color"].includes(name)) return false;
      if (!now.can_restructure) { ask.current.toast("You can change values, but not rows, columns or tabs."); return true; }
      if (insert && b) {
        const rows = insert[1] === "rows", after = insert[2] === "after" || insert[2] === "right";
        const start = rows ? b.row : b.col, size = rows ? b.height : b.width;
        reshape({ op: rows ? "insert_rows" : "insert_cols", tab, index: after ? start + size : start, count: p?.value ?? 1 });
      } else if (remove && b) {
        const rows = remove[1] === "row", count = rows ? b.height : b.width, start = rows ? b.row : b.col;
        const what = `${count} ${rows ? "row" : "column"}${count > 1 ? "s" : ""}`;
        ask.current.confirm(`Delete ${what} from “${tab}”? This removes ${count > 1 ? "them" : "it"} from the Google Sheet, and Undo cannot bring ${count > 1 ? "them" : "it"} back.`, { title: `Delete ${what}?`, action: "Delete", danger: true })
          .then((ok) => { if (ok) reshape({ op: rows ? "delete_rows" : "delete_cols", tab, index: start, count }); });
      } else if (name === "move-rows" || name === "move-cols") {
        const rows = name === "move-rows", from = p.fromRange, to = p.toRange;
        const start = rows ? from.startRow : from.startColumn, count = (rows ? from.endRow : from.endColumn) - start + 1;
        reshape({ op: rows ? "move_rows" : "move_cols", tab, index: start, count, to: rows ? to.startRow : to.startColumn });
      } else if (name === "insert-sheet") {
        const fresh = newName("Sheet1");
        reshape({ op: "add_tab", name: fresh }, fresh);
      } else if (name === "copy-sheet") {
        const fresh = newName(`Copy of ${tab}`.slice(0, 95));
        reshape({ op: "copy_tab", tab, name: fresh }, fresh);
      } else if (name === "remove-sheet-confirm") {
        ask.current.confirm(`Delete the tab “${tab}” and everything in it from the Google Sheet? Undo cannot bring it back.`, { title: "Delete this tab?", action: "Delete tab", danger: true })
          .then((ok) => { if (ok) reshape({ op: "delete_tab", tab }, ""); });
      } else if (name === "set-worksheet-name") {
        if (p.name && p.name !== tab) reshape({ op: "rename_tab", tab, name: p.name }, p.name);
      } else if (name === "set-worksheet-order") reshape({ op: "move_tab", tab, index: p.order });
      else if (name === "set-tab-color") reshape({ op: "color_tab", tab, color: /^#[0-9a-f]{6}$/i.test(p.value ?? "") ? p.value : "" });
      return true;
    };

    const listeners = [
      fx.addEvent(fx.Event.BeforeCommandExecute, (e: any) => {
        if (applying.current) return;
        const clip = /^(sheet|sheets|univer|doc)\.command\.(copy|cut|paste)(?!-sheet)/.exec(e.id);   // "copy-sheet" duplicates a tab
        if (clip) {
          e.cancel = true;
          if (editing.current) return;
          if (clip[2] === "paste") navigator.clipboard.readText().catch(() => MARK).then((t) => paste(t === MARK ? heldText() : t));
          else copy(clip[2] === "cut");
        } else if (layout(e.id, e.params)) e.cancel = true;
        else if (UNSAVED.test(e.id)) { e.cancel = true; ask.current.toast(NOT_YET); }
      }),
      fx.addEvent(fx.Event.BeforeSheetEditStart, (e: any) => {
        if (!latest.current!.can_edit) e.cancel = true;
        else if (formulaAt(tabNo(e.worksheet.getSheetId()), e.row, e.column)?.[2] === undefined && formulaAt(tabNo(e.worksheet.getSheetId()), e.row, e.column)) { e.cancel = true; setNotice(LOCKED_NOTE); }
      }),
      fx.addEvent(fx.Event.SheetEditStarted, () => { editing.current = true; }),
      fx.addEvent(fx.Event.SheetEditEnded, () => { editing.current = false; }),
      // Every change of values ends here: typing, Delete, paste, fill, find and replace, undo and redo.
      fx.addEvent(fx.Event.CommandExecuted, (e: any) => {
        if (applying.current || e.id !== "sheet.mutation.set-range-values" || e.params.unitId !== unit) return;
        const tab = tabNo(e.params.subUnitId);
        const changes: Change[] = [], again: { row: number; col: number }[] = [];
        const ws = fx.getActiveWorkbook().getSheetBySheetId(e.params.subUnitId);
        for (const [r, line] of Object.entries<any>(e.params.cellValue ?? {}))
          for (const [c, data] of Object.entries<any>(line ?? {})) {
            const row = Number(r), col = Number(c);
            if (data && !("v" in data) && !data.p && !data.f && !data.si) continue;   // looks only
            // a filled-down formula is shared between cells: the grid knows what each one reads as
            const value = !data ? "" : data.f || data.si ? ws.getRange(row, col).getFormula()
              : String(data.v ?? data.p?.body?.dataStream?.replace(/[\r\n]+$/, "") ?? "");
            const expected = textAt(tab, row, col);
            again.push({ row, col });
            if (value === expected) continue;
            if (!latest.current!.can_edit) continue;
            changes.push({ row, col, expected, value });
          }
        // after the command has finished: put right what was not accepted, and keep every cell plain text
        queueMicrotask(() => paint(tab, again));
        if (changes.length) send(tab, changes);
      }),
    ];

    // Ctrl/⌘ C, X and V are dealt with before the grid sees them, so nothing reaches the computer's clipboard.
    const inGrid = (t: EventTarget | null) => t instanceof Element && (box.contains(t) || !!t.closest("[data-u-comp], [class*='univer-']"));
    const keys = (e: KeyboardEvent) => {
      const k = e.key.toLowerCase();
      if (!(e.ctrlKey || e.metaKey) || !["c", "x", "v"].includes(k) || !inGrid(e.target)) return;
      e.stopImmediatePropagation();
      if (k === "v") return;                  // the browser's paste event follows, handled below
      e.preventDefault();
      if (!editing.current) copy(k === "x");
    };
    const pasted = (e: ClipboardEvent) => {
      if (!inGrid(e.target)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      const outside = e.clipboardData?.getData("text/plain") ?? "";
      const text = outside === MARK ? heldText() : outside;
      if (!text) ask.current.toast("Nothing to paste. Copy it again.");
      else if (editing.current) document.execCommand("insertText", false, text.replace(/[\t\r\n]+/g, " "));
      else paste(text);
    };
    window.addEventListener("keydown", keys, true);
    window.addEventListener("paste", pasted, true);

    return () => {
      window.removeEventListener("keydown", keys, true);
      window.removeEventListener("paste", pasted, true);
      listeners.forEach((l: any) => l.dispose());
      noCalc.dispose();
      grid.current = null;
      // Univer draws with its own React root, which may not be taken down while ours is rendering
      setTimeout(() => { univer.dispose(); box.remove(); });
    };
  }, [ready, build, fileId, paint, send, reshape]);

  // leaving with a save still on its way would lose it
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (pending.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  const refresh = async () => {
    try { take(await api<Sheet>(`/files/${fileId}/sheet/refresh`, { method: "POST" })); toast("Copy refreshed from Google"); }
    catch (e: any) { toast(e.message); }
  };

  if (!sheet) return error ? <div className="error" role="alert">{error}</div> : <div className="card skel" role="status" aria-label="Loading"><i /><i /><i /><i /><i /></div>;
  if (!sheet.tabs.length) return <div className="card empty">This Google Sheet has no tabs.</div>;
  return (
    <div className="card">
      <div className="sheet-head pad">
        <div className="small" role="status">
          {saving ? `Saving ${saving} ${saving === 1 ? "change" : "changes"}…` : `The sheet lives in Google. This is DataHub's copy${sheet.synced_at ? `, last checked ${when(sheet.synced_at)}` : ""}.`}
          {!sheet.can_edit && " You can only view it."}
        </div>
        <div className="row">
          <button className="btn sm" onClick={refresh}>Refresh now</button>
          {sheet.url && <a className="btn sm" href={sheet.url} target="_blank" rel="noreferrer">Open in Google Sheets</a>}
        </div>
      </div>
      {sheet.error && <div className="pad" style={{ paddingTop: 0 }}><div className="error" role="alert">The copy could not be refreshed, so it may be out of date. {sheet.error}</div></div>}
      <div className="univer-wrap">
        {/* floats over the grid, so the cells do not move under the pointer when it appears */}
        {notice && <div className="banner univer-notice" role="alert"><span>{notice}</span><button type="button" className="btn sm" onClick={() => setNotice("")}>OK</button></div>}
        <div ref={host} className="univer-host" />
      </div>
    </div>
  );
}
