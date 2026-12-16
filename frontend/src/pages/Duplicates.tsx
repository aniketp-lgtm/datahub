import { api, Finding } from "../api";
import { Status, useLoad } from "../ctx";
import FindingCard from "../Finding";

export default function Duplicates() {
  const list = useLoad<Finding[]>(() => api("/duplicates"), []);
  return (
    <>
      <div>
        <h1>Possible duplicates</h1>
        <div className="sub">DataHub flags these for a person to decide. Nothing is removed automatically, and every decision is logged.</div>
      </div>
      <Status error={list.error} loading={list.loading && !list.data} />
      {list.data && (
        <div className="card">
          {list.data.length === 0 ? <div className="empty">Nothing to review.</div> : list.data.map((d) => <FindingCard key={d.id} d={d} onDone={list.reload} showProject />)}
        </div>
      )}
    </>
  );
}
