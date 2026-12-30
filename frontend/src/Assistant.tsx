import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";

type Msg = { role: "user" | "assistant"; text: string; looked?: string[]; error?: boolean };
type Pos = { x: number; y: number };   // of the box's bottom right corner, measured from the window's bottom right

const Recognition: any = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
const EXAMPLES = ["What projects can I see?", "How many directors are in Pune?", "What needs my attention?"];
const stored = (key: string): Pos => { try { const p = JSON.parse(localStorage.getItem(key) || ""); if (isFinite(p.x) && isFinite(p.y)) return p; } catch { /* none yet */ } return { x: 20, y: 20 }; };

/** Lets something be dragged by the pointer. A press that does not move stays an ordinary click. */
function useDrag(key: string) {
  const box = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<Pos>(() => stored(key));
  const moved = useRef(false);
  const keep = (p: Pos) => {
    const w = box.current?.offsetWidth ?? 60, h = box.current?.offsetHeight ?? 60;
    return { x: Math.min(Math.max(8, p.x), Math.max(8, window.innerWidth - w - 8)), y: Math.min(Math.max(8, p.y), Math.max(8, window.innerHeight - h - 8)) };
  };
  useEffect(() => {
    // the same object when nothing moves: a new one on every render would redraw for ever and stop other parts of the page loading
    const fit = () => setPos((p) => { const next = keep(p); return next.x === p.x && next.y === p.y ? p : next; }); fit(); window.addEventListener("resize", fit); return () => window.removeEventListener("resize", fit);
  });  // eslint-disable-line react-hooks/exhaustive-deps
  const down = (e: React.PointerEvent) => {
    if (e.button !== 0) return;
    const from = { px: e.clientX, py: e.clientY, ...pos };
    moved.current = false;
    const move = (m: PointerEvent) => {
      if (!moved.current && Math.hypot(m.clientX - from.px, m.clientY - from.py) < 5) return;
      moved.current = true;
      const next = keep({ x: from.x - (m.clientX - from.px), y: from.y - (m.clientY - from.py) });
      setPos(next);
      try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* private window */ }
    };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  };
  return { box, pos: { right: pos.x, bottom: pos.y }, down, dragged: () => moved.current };
}

/** The assistant: a button on every page that opens a chat. It answers from what the signed-in person may see. */
export default function Assistant() {
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [voice, setVoice] = useState(false);       // talk and be answered aloud, turn after turn
  const [note, setNote] = useState("");
  const button = useDrag("dh-assistant-button");
  const panel = useDrag("dh-assistant-panel");
  const end = useRef<HTMLDivElement>(null);
  const rec = useRef<any>(null);
  const live = useRef({ voice: false, open: false, msgs: [] as Msg[], busy: false });
  live.current = { voice, open, msgs, busy };

  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [msgs, busy, open]);
  const hush = () => { rec.current?.abort(); rec.current = null; window.speechSynthesis?.cancel(); setListening(false); };
  useEffect(() => hush, []);   // logging out stops the microphone and the voice

  async function send(question: string) {
    const q = question.trim();
    if (!q || live.current.busy) return;
    const history = [...live.current.msgs.filter((m) => !m.error), { role: "user" as const, text: q }];
    setMsgs((m) => [...m, { role: "user", text: q }]);
    setText(""); setBusy(true); live.current.busy = true;
    let reply: Msg;
    try {
      const a = await api<{ reply: string; looked_up: string[] }>("/assistant/chat", { method: "POST", json: { messages: history.slice(-12).map((m) => ({ role: m.role, text: m.text.slice(0, 4000) })) } });
      reply = { role: "assistant", text: a.reply, looked: a.looked_up };
    } catch (e) { reply = { role: "assistant", text: e instanceof ApiError ? e.message : "Could not answer. Try again.", error: true }; }
    setMsgs((m) => [...m, reply]); setBusy(false); live.current.busy = false;
    if (live.current.voice && live.current.open) say(reply.text);
  }

  function say(words: string) {
    const synth = window.speechSynthesis;
    if (!synth) return listen();
    synth.cancel();
    const u = new SpeechSynthesisUtterance(words.slice(0, 1500));
    u.lang = "en-IN";
    u.onend = () => { if (live.current.voice && live.current.open) listen(); };
    synth.speak(u);
  }

  function listen() {
    if (!Recognition || rec.current || live.current.busy) return;
    window.speechSynthesis?.cancel();
    const r = new Recognition();
    r.lang = "en-IN"; r.interimResults = true; r.continuous = false;
    let heard = "";
    r.onresult = (e: any) => { heard = Array.from(e.results as any[]).map((x: any) => x[0].transcript).join(""); setText(heard); };
    r.onerror = (e: any) => {
      if (e.error === "aborted") return;
      setVoice(false);
      setNote(e.error === "not-allowed" ? "Allow the microphone for this site to use your voice." : e.error === "no-speech" ? "I did not hear anything." : "Voice did not work. You can type instead.");
    };
    r.onend = () => { if (rec.current !== r) return; rec.current = null; setListening(false); if (heard.trim()) send(heard); else setVoice(false); };
    rec.current = r; setNote(""); setListening(true);
    r.start();
  }

  const close = () => { hush(); setVoice(false); setOpen(false); };

  if (!open) return (
    <div ref={button.box} className="as-fab-wrap" style={button.pos}>
      <button type="button" className="as-fab" aria-label="Open the assistant (drag to move)" title="Assistant: drag to move"
        onPointerDown={button.down} onClick={() => { if (!button.dragged()) setOpen(true); }}>Ask</button>
    </div>
  );
  return (
    <div ref={panel.box} className="as-panel card" style={panel.pos} role="dialog" aria-label="Assistant" onKeyDown={(e) => e.key === "Escape" && close()}>
      <div className="as-head" onPointerDown={(e) => { if (!(e.target as Element).closest("button")) panel.down(e); }}>
        <strong>Assistant</strong>
        <span className="spacer" />
        {msgs.length > 0 && <button type="button" className="linkish" onClick={() => { hush(); setVoice(false); setMsgs([]); }}>New chat</button>}
        <button type="button" className="iconbtn" aria-label="Close the assistant" onClick={close}>×</button>
      </div>
      <div className="as-log" aria-live="polite">
        {msgs.length === 0 && (
          <div className="stack" style={{ gap: 8 }}>
            <div className="small">Ask about your projects, files and contacts. I see only what you are allowed to see, and I cannot change anything.</div>
            {EXAMPLES.map((x) => <button key={x} type="button" className="chip" style={{ alignSelf: "flex-start" }} onClick={() => send(x)}>{x}</button>)}
          </div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={`as-msg ${m.role}${m.error ? " err" : ""}`}>
            {m.text}
            {!!m.looked?.length && <div className="small">{m.looked.join(" · ")}</div>}
          </div>
        ))}
        {busy && <div className="as-msg assistant small">Looking…</div>}
        <div ref={end} />
      </div>
      <form className="as-input" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input type="text" autoFocus value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} aria-label="Your question" placeholder={listening ? "Listening…" : "Ask anything about your data"} />
        {Recognition && <button type="button" className={`btn sm${listening ? " pri" : ""}`} aria-pressed={listening} onClick={() => (listening ? rec.current?.stop() : listen())}>{listening ? "Stop" : "Speak"}</button>}
        <button className="btn sm pri" disabled={busy || !text.trim()}>Send</button>
      </form>
      <div className="as-foot small">
        {Recognition ? (
          <label className="row" style={{ gap: 6 }}>
            <input type="checkbox" checked={voice} onChange={(e) => { const on = e.target.checked; setVoice(on); live.current.voice = on; if (on) listen(); else hush(); }} />
            Voice mode: talk, and hear the answer
          </label>
        ) : <div>Voice is not available in this browser.</div>}
        {note && <div className="error">{note}</div>}
        <div>Questions, and the data needed to answer them, go to an AI service. Emails and phone numbers are hidden from it.{Recognition && " Your browser may send your voice to its maker to turn it into text."}</div>
      </div>
    </div>
  );
}
