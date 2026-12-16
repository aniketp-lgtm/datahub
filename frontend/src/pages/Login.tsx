import { FormEvent, useState } from "react";
import { api } from "../api";

export default function Login({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("/auth/login", { method: "POST", json: { email, password } });
      onDone();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="center">
      <form className="card pad login" onSubmit={submit}>
        <div>
          <h1>DataHub</h1>
          <div className="sub">Log in to see your projects.</div>
        </div>
        {error && <div className="error" role="alert">{error}</div>}
        <label className="field">Email<input type="email" required autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label className="field">Password<input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <button className="btn pri" disabled={busy}>{busy ? "Logging in…" : "Log in"}</button>
        <div className="small">Accounts are created by an administrator. Forgot your password? Ask an administrator for a new link.</div>
      </form>
    </div>
  );
}
