import { useState } from "react";
import { api } from "./api";
import { useLoad } from "./ctx";

type Block = { t: "h" | "p" | "li" | "table"; level?: number; text?: string; rows?: string[][] };
type Data =
  | { kind: "pdf"; url: string }
  | { kind: "audio"; url: string }
  | { kind: "document"; blocks: Block[]; more: boolean }
  | { kind: "slides"; slides: { n: number; title: string; lines: string[] }[]; more: boolean; total: number }
  | { kind: "table"; sheets: { name: string; headers: string[]; rows: string[][]; total_rows: number }[]; more_sheets: boolean }
  | { kind: "none"; reason: string };

/** Shows a file inside the page. Opening a preview is checked and logged like a download. */
export default function Preview({ fileId, name }: { fileId: string; name: string }) {
  const p = useLoad<Data>(() => api(`/files/${fileId}/preview`), [fileId]);
  const [tab, setTab] = useState(0);
  const d = p.data;
  let body;
  if (!d) body = <div className="empty">{p.error || "Opening preview…"}</div>;
  else if (d.kind === "none") body = <div className="empty">{d.reason}</div>;
  else if (d.kind === "pdf") body = <iframe title={`Preview of ${name}`} src={d.url} className="pdf" />;
  else if (d.kind === "audio") body = <div className="pad"><audio controls preload="metadata" src={d.url} style={{ width: "100%" }}>Your browser cannot play this file.</audio></div>;
  else if (d.kind === "document") body = (
    <div className="desk"><div className="paper">
      {d.blocks.length === 0 && <div className="small">This document has no text.</div>}
      {d.blocks.map((b, i) =>
        b.t === "h" ? (b.level === 1 ? <h2 key={i} style={{ fontSize: 20, margin: "14px 0 8px" }}>{b.text}</h2> : <h3 key={i} style={{ fontSize: 16, margin: "14px 0 6px" }}>{b.text}</h3>)
        : b.t === "li" ? <div key={i} style={{ paddingLeft: 18, textIndent: -12 }}>• {b.text}</div>
        : b.t === "table" ? <div key={i} className="scroll" style={{ margin: "10px 0" }}><table className="diff"><tbody>{b.rows!.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{c}</td>)}</tr>)}</tbody></table></div>
        : <p key={i} style={{ margin: "0 0 10px" }}>{b.text}</p>)}
      {d.more && <div className="small">The preview stops here. Download the file to read the rest.</div>}
    </div></div>
  );
  else if (d.kind === "slides") body = (
    <div className="desk" style={{ flexDirection: "column", alignItems: "center", gap: 14 }}>
      {d.slides.map((s) => (
        <div key={s.n} className="slide">
          <div className="small">Slide {s.n} of {d.total}</div>
          {s.title && <h3 style={{ fontSize: 18, margin: "4px 0 8px" }}>{s.title}</h3>}
          {s.lines.map((l, i) => <div key={i} style={{ marginBottom: 4 }}>{l}</div>)}
          {!s.title && s.lines.length === 0 && <div className="small">No text on this slide.</div>}
        </div>
      ))}
      {d.more && <div className="small">The preview stops here. Download the file to see every slide.</div>}
    </div>
  );
  else {
    const s = d.sheets[Math.min(tab, d.sheets.length - 1)];
    body = !s ? <div className="empty">This spreadsheet has no rows.</div> : (
      <>
        {d.sheets.length > 1 && <div className="pad row" role="group" aria-label="Sheet">{d.sheets.map((x, i) => <button key={x.name} className={"chip" + (i === tab ? " on" : "")} onClick={() => setTab(i)}>{x.name}</button>)}</div>}
        <div className="scroll" style={{ maxHeight: 460, overflowY: "auto" }}><table className="grid-table">
          <thead><tr><th className="num">#</th>{s.headers.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
          <tbody>{s.rows.map((r, i) => <tr key={i}><td className="num small">{i + 1}</td>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
        </table></div>
        {s.total_rows > s.rows.length && <div className="pad small">Showing the first {s.rows.length} of {s.total_rows} rows. Download the file to see all of them.</div>}
      </>
    );
  }
  return (
    <div className="card" style={{ overflow: "hidden" }}>
      <div className="pad" style={{ borderBottom: "1px solid var(--line)" }}>
        <h2>Preview</h2>
        {d && (d.kind === "document" || d.kind === "slides") && <div className="small">A plain rendering of the text. Layout, images and fonts are not shown.</div>}
      </div>
      {body}
    </div>
  );
}
