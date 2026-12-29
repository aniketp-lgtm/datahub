// Copying stays inside DataHub. What a person copies is held in memory here; the computer's clipboard only
// gets a note saying so. Screenshots and developer tools cannot be stopped: this is against casual copying.

/** What lands on the computer's clipboard instead of the data. Pasting it in DataHub pastes the real thing. */
export const MARK = "Copied inside DataHub. It can only be pasted in DataHub.";
const FREE = ".can-copy, .link, .share-step";   // things meant to be passed on: one-time links, the robot's address

let held = "";
let say: (message: string) => void = () => {};
export const onGuardMessage = (fn: (message: string) => void) => { say = fn; };
export const heldText = () => held;

export function hold(text: string) {
  held = text;
  say("Copied inside DataHub. Paste it into a linked sheet.");
}
/** For copies that do not come from a copy event (a button, or Ctrl+C on a grid). */
export function copyInside(text: string) {
  hold(text);
  navigator.clipboard?.writeText(MARK).catch(() => {});
}

const el = (t: EventTarget | null) => (t instanceof Element ? t : t instanceof Node ? t.parentElement : null);
const field = (t: EventTarget | null) => (t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement ? t : null);

export function installGuard() {
  const copy = (e: ClipboardEvent) => {
    if (e.defaultPrevented) return;                    // a grid has dealt with it
    const f = field(e.target);
    const selection = window.getSelection();
    if (el(e.target)?.closest(FREE) || el(selection?.anchorNode ?? null)?.closest(FREE)) return;
    const text = f ? f.value.slice(f.selectionStart ?? 0, f.selectionEnd ?? 0) : String(selection ?? "");
    e.preventDefault();
    if (!text) return;
    hold(text);
    e.clipboardData?.setData("text/plain", MARK);
    if (e.type === "cut" && f && !f.readOnly) document.execCommand("delete");
  };
  window.addEventListener("copy", copy);
  window.addEventListener("cut", copy);
  window.addEventListener("paste", (e) => {
    if (e.defaultPrevented || e.clipboardData?.getData("text/plain") !== MARK) return;  // ordinary text from outside
    e.preventDefault();
    const f = field(e.target);
    if (!f) say(held ? "Click a cell in a linked sheet to paste." : "Nothing to paste. Copy it again.");
    else if (held) document.execCommand("insertText", false, f instanceof HTMLTextAreaElement ? held : held.replace(/[\t\n]+/g, " "));
    else say("Nothing to paste. Copy it again.");
  });
  // the browser's own menu offers "search for this", "save image", "print" and the like
  window.addEventListener("contextmenu", (e) => {
    if (e.defaultPrevented) return;
    const t = el(e.target);
    if (t?.closest(`input, textarea, ${FREE}`) || (t?.closest("a[href]") && !String(window.getSelection() ?? ""))) return;
    e.preventDefault();
  });
  // no dragging text or pictures out to another program; DataHub's own drag and drop of files still works
  window.addEventListener("dragstart", (e) => { if (!el(e.target)?.closest('[draggable="true"]') || !(e.target instanceof Element)) e.preventDefault(); });
  window.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && ["p", "s"].includes(e.key.toLowerCase())) e.preventDefault(); });
}
