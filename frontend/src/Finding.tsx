import { Link } from "react-router-dom";
import { api, day, Finding } from "./api";
import { useApp } from "./ctx";
import DuplicateSheet from "./DuplicateSheet";

const TITLE: Record<Finding["kind"], string> = {
  similar_content: "Very similar content",
  repeated_rows: "Rows repeated inside the file",
  row_overlap: "Rows already in another spreadsheet",
  row_conflict: "Same records with different values",
};

function summary(d: Finding): string {
  const other = d.other?.name ?? "";
  switch (d.kind) {
    case "similar_content": return `About ${d.count}% of the text is the same as in “${other}”.`;
    case "repeated_rows": return `${d.count} of ${d.total} rows repeat an earlier row in the same file.`;
    case "row_overlap": return `${d.count} of ${d.total} different rows are also in “${other}”.`;
    case "row_conflict": return `${d.count} ${d.count === 1 ? "record has" : "records have"} different values here than in “${other}”.`;
  }
}

function FileLine({ label, f }: { label: string; f: NonNullable<Finding["other"]> }) {
  return <div className="small">{label}: <Link to={`/files/${f.id}`}>{f.name}</Link> · {f.uploader} · {day(f.uploaded_at)}</div>;
}

/** One possible duplicate, with the choices a person can make. Nothing is removed without a click. */
export default function FindingCard({ d, onDone, showProject }: { d: Finding; onDone: () => void; showProject?: boolean }) {
  const { toast, confirm } = useApp();
  const sheet = d.can_decide && d.kind !== "similar_content"; // the rows themselves are shown right here
  const act = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); toast(ok); } catch (err: any) { toast(err.message); }
    onDone();
  };
  const trash = async (f: NonNullable<Finding["other"]>) =>
    (await confirm("It can be restored from the trash for 30 days.", { title: `Move “${f.name}” to the trash?`, action: "Move to trash", danger: true })) && act(() => api(`/files/${f.id}`, { method: "DELETE" }), `${f.name} moved to trash`);
  const keepButton = d.can_decide && <button className="btn sm" onClick={() => act(() => api(`/duplicates/${d.id}/keep`, { method: "POST" }), "Kept. This will not be flagged again.")}>{d.other ? "Keep both" : "Keep as it is"}</button>;
  const trashButtons = (
    <>
      {d.file.can_edit && <button className="btn sm danger" onClick={() => trash(d.file)}>Move {d.other ? "the newer file" : "the file"} to trash</button>}
      {d.other?.can_edit && <button className="btn sm danger" onClick={() => trash(d.other!)}>Move the earlier file to trash</button>}
    </>
  );
  return (
    <div className="finding">
      <div className="row between">
        <div><span className="pill warn">{TITLE[d.kind]}</span>{showProject && <span className="small"> · {d.project.name}</span>}</div>
        <span className="small num">Found {day(d.created_at)}</span>
      </div>
      <div>{summary(d)}</div>
      <div>
        <FileLine label={d.other ? "Newer file" : "File"} f={d.file} />
        {d.other && <FileLine label="Earlier file" f={d.other} />}
      </div>
      {sheet && <DuplicateSheet findingId={d.id} onDone={onDone} keepButton={keepButton} fallback={trashButtons} />}
      {!sheet && d.kind === "repeated_rows" && d.examples.length > 0 && (
        <div className="small">Examples: {d.examples.map((e, i) => <div key={i}>Row {e.row_this} repeats row {e.row_first}{e.sheet !== "Sheet" && ` (${e.sheet})`}: {e.values}</div>)}</div>
      )}
      {!sheet && d.kind === "row_conflict" && d.examples.length > 0 && (
        <div className="scroll"><table className="diff">
          <thead><tr><th>Record</th><th>Column</th><th>Newer file</th><th>Earlier file</th></tr></thead>
          <tbody>
            {d.examples.flatMap((e, i) => e.differences.map((x: any, j: number) => (
              <tr key={`${i}-${j}`}><td>{j === 0 ? `${e.record} (row ${e.row_this})` : ""}</td><td>{x.column}</td><td>{x.this || <span className="small">empty</span>}</td><td>{x.other || <span className="small">empty</span>}</td></tr>
            )))}
          </tbody>
        </table>{d.count > d.examples.length && <div className="small" style={{ marginTop: 6 }}>Showing {d.examples.length} of {d.count} records.</div>}</div>
      )}
      {!sheet && <div className="row">{keepButton}{trashButtons}{!d.can_decide && !d.other?.can_edit && <span className="lock">The uploader or a project manager decides.</span>}</div>}
    </div>
  );
}
