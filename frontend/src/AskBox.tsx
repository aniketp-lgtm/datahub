import { useEffect, useState } from "react";
import { api, ApiError } from "./api";
import type { MasterView } from "./pages/Records";

export type Asked = { view: MasterView; state: { q: string; filters: any[]; groups: any[] } };
type Answer = { answered: boolean; message: string; left: number; breakdown?: { column: string; top: { v: string; n: number }[]; values: number; blank: number } } & Partial<Asked>;

/** A question in ordinary words. The answer's filters are put on the table below, where they can be seen and changed. */
export default function AskBox({ projects, onAnswer }: { projects: string[]; onAnswer: (a: Asked) => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const key = projects.join();
  useEffect(() => { setAnswer(null); setError(""); }, [key]);

  async function ask(e: React.FormEvent) {
    e.preventDefault();
    if (busy || text.trim().length < 3) return;
    setBusy(true); setError(""); setAnswer(null);
    try {
      const a = await api<Answer>("/master/ask", { method: "POST", json: { question: text.trim(), projects } });
      setAnswer(a);
      if (a.answered) onAnswer({ view: a.view!, state: a.state! });
    } catch (err) { setError(err instanceof ApiError ? err.message : "Could not ask. Try again."); }
    finally { setBusy(false); }
  }

  return (
    <div className="card pad stack" style={{ gap: 8 }}>
      <form className="row" style={{ gap: 8 }} onSubmit={ask}>
        <input type="text" style={{ flex: 1, minWidth: 0 }} value={text} maxLength={300} onChange={(e) => setText(e.target.value)} aria-label="Ask about this data" placeholder="Ask about this data, e.g. how many directors are in Pune?" />
        <button className="btn" disabled={busy || text.trim().length < 3}>{busy ? "Asking…" : "Ask"}</button>
      </form>
      <div aria-live="polite" className="stack" style={{ gap: 6 }}>
        {error && <div className="error">{error}</div>}
        {answer && !answer.answered && <div>Cannot answer that: {answer.message}</div>}
        {answer?.answered && <div><strong>{answer.message}</strong> <span className="small">Check the filters below: they are what was counted.</span></div>}
        {answer?.breakdown && (
          <div>
            <div className="small">Most common in {answer.breakdown.column}{answer.breakdown.values > answer.breakdown.top.length && ` (top ${answer.breakdown.top.length} of ${answer.breakdown.values.toLocaleString()})`}{answer.breakdown.blank > 0 && ` · ${answer.breakdown.blank.toLocaleString()} blank`}</div>
            <table style={{ width: "auto" }}><tbody>{answer.breakdown.top.map((x) => <tr key={x.v}><td>{x.v}</td><td style={{ textAlign: "right" }}>{x.n.toLocaleString()}</td></tr>)}</tbody></table>
          </div>
        )}
      </div>
      <div className="small">Your question, the column names and common values such as cities are sent to an AI service. Records are not, and it cannot change anything.{answer && ` ${answer.left} questions left today.`}</div>
    </div>
  );
}
