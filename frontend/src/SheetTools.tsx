// The toolbar over a linked sheet. Everything except the filter changes the Google Sheet itself.
import { useApp } from "./ctx";
import type { Block } from "./SheetGrid";

type Props = { canChange: boolean; block: () => Block | null; filter: () => void; apply: (change: Record<string, unknown>) => void };

const columnName = (col: number): string => (col >= 26 ? columnName(Math.floor(col / 26) - 1) : "") + String.fromCharCode(65 + (col % 26));

export default function SheetTools({ canChange, block, filter, apply }: Props) {
  const { toast, confirm, ask } = useApp();
  /** Runs on the selected block. */
  const on = (make: (b: Block) => Record<string, unknown> | null | Promise<Record<string, unknown> | null>) => async () => {
    const b = block();
    if (!b) { toast("Select some cells first."); return; }
    const change = await make(b);
    // a whole row or column selected means as far as the data goes
    if (change) apply({ tab: b.tab, index: b.row, count: Math.max(1, Math.min(b.height, Math.max(b.rows - b.row, 1), 1000)), col: b.col, width: b.width, ...change });
  };
  const format = (change: Record<string, unknown>) => on(() => ({ op: "format", ...change }));
  const toggle = (key: string, short: "b" | "i" | "u" | "s") => on((b) => ({ op: "format", [key]: !b.style?.[short] }));
  const sort = (name: "asc" | "desc") => on(async (b) => {
    const header = b.look?.frozen?.[0] || 1;
    if (b.rows - header < 2) { toast("There is nothing to sort."); return null; }
    const ok = await confirm(`Sort every row below row ${header} by column ${columnName(b.col)}? This reorders the Google Sheet for everyone, and Undo cannot put it back.`, { title: "Sort the sheet?", action: "Sort" });
    return ok ? { op: "sort", name, by: b.col, index: header, count: b.rows - header, col: 0, width: b.used } : null;
  });
  const pick = (run: (value: string) => void) => (e: React.ChangeEvent<HTMLSelectElement>) => { const v = e.target.value; e.target.value = ""; if (v) run(v); };
  const colour = (label: string, key: "color" | "background", start: string) => (
    <label className="tool-colour" title={label}>{key === "color" ? <span aria-hidden>A</span> : <span aria-hidden>▇</span>}
      {/* React's onChange fires while dragging; the element's own fires once, on choosing */}
      <input type="color" aria-label={label} defaultValue={start} ref={(el) => { if (el) el.onchange = () => format({ [key]: el.value })(); }} />
    </label>
  );
  const button = (label: string, title: string, run: () => void, className = "") => (
    <button type="button" className={`btn sm ${className}`} title={title} aria-label={title} onMouseDown={(e) => e.preventDefault()} onClick={run}>{label}</button>
  );
  return (
    <div className="sheet-tools" role="toolbar" aria-label="Sheet tools">
      {button("Filter", "Filter rows (only you see this)", filter)}
      {canChange && <>
        {button("B", "Bold", toggle("bold", "b"), "tool-b")}
        {button("I", "Italic", toggle("italic", "i"), "tool-i")}
        {button("U", "Underline", toggle("underline", "u"), "tool-u")}
        {button("S", "Strikethrough", toggle("strikethrough", "s"), "tool-s")}
        <select aria-label="Font" defaultValue="" onChange={pick((v) => format({ font: v })())}><option value="">Font</option>{["Arial", "Times New Roman", "Courier New", "Verdana", "Georgia"].map((f) => <option key={f}>{f}</option>)}</select>
        <select aria-label="Font size" defaultValue="" onChange={pick((v) => format({ size: Number(v) })())}><option value="">Size</option>{[8, 9, 10, 11, 12, 14, 18, 24, 36].map((n) => <option key={n}>{n}</option>)}</select>
        {colour("Text colour", "color", "#000000")}
        {colour("Fill colour", "background", "#ffffff")}
        <select aria-label="Align" defaultValue="" onChange={pick((v) => { const [key, value] = v.split(":"); format({ [key]: key === "wrap" ? value === "1" : value })(); })}>
          <option value="">Align</option><option value="align:LEFT">Left</option><option value="align:CENTER">Centre</option><option value="align:RIGHT">Right</option>
          <option value="valign:TOP">Top</option><option value="valign:MIDDLE">Middle</option><option value="valign:BOTTOM">Bottom</option><option value="wrap:1">Wrap text</option><option value="wrap:0">Don't wrap</option>
        </select>
        <select aria-label="Number format" defaultValue="" onChange={pick((v) => format({ number: v })())}>
          <option value="">Format</option><option value="plain">Automatic</option><option value="number">Number</option><option value="percent">Percent</option><option value="currency">Rupees</option><option value="date">Date</option><option value="text">Plain text</option>
        </select>
        <select aria-label="Borders and merge" defaultValue="" onChange={pick((v) => on(() => (v === "merge" || v === "unmerge" || v === "clear_format" ? { op: v } : { op: "borders", name: v }))())}>
          <option value="">Cells</option><option value="all">All borders</option><option value="outer">Outside border</option><option value="none">No borders</option><option value="merge">Merge</option><option value="unmerge">Unmerge</option><option value="clear_format">Clear formatting</option>
        </select>
        <select aria-label="Data" defaultValue="" onChange={pick((v) => {
          if (v === "asc" || v === "desc") sort(v)();
          else if (v === "dropdown") on(async () => { const list = await ask("Dropdown choices, separated by commas", "Yes, No", { action: "Add dropdown" }); return list ? { op: "dropdown", values: list.split(",") } : null; })();
          else if (v === "dedupe") on(async (b) => (await confirm("Remove repeated rows within the selection from the Google Sheet?", { title: "Remove duplicates?", action: "Remove", danger: true }) ? { op: "dedupe", col: b.col, width: b.width } : null))();
          else if (v === "freeze") on((b) => ({ op: "freeze", index: b.row, col: b.col }))();
          else if (v === "unfreeze") on(() => ({ op: "freeze", index: 0, col: 0 }))();
          else on(() => ({ op: v }))();
        })}>
          <option value="">Data</option><option value="asc">Sort A → Z</option><option value="desc">Sort Z → A</option><option value="dropdown">Add dropdown…</option><option value="checkbox">Add checkboxes</option><option value="no_validation">Remove dropdown or checkbox</option>
          <option value="freeze">Freeze above and left of here</option><option value="unfreeze">Unfreeze</option><option value="split">Split text into columns</option><option value="dedupe">Remove duplicates…</option>
        </select>
        <select aria-label="Highlight" defaultValue="" onChange={pick((v) => on(async () => {
          if (v === "clear") return { op: "clear_highlights" };
          const value = v === "empty" ? "" : await ask({ greater: "Highlight numbers greater than", less: "Highlight numbers less than", contains: "Highlight cells containing", equals: "Highlight cells equal to" }[v]!, "", { action: "Highlight" });
          return value === null ? null : { op: "highlight", name: v, values: [value], background: "#fde68a" };
        })())}>
          <option value="">Highlight</option><option value="greater">Greater than…</option><option value="less">Less than…</option><option value="contains">Text contains…</option><option value="equals">Equals…</option><option value="empty">Empty cells</option><option value="clear">Remove all rules</option>
        </select>
      </>}
    </div>
  );
}
