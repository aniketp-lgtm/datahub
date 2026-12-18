import { FormEvent, useState } from "react";
import { api } from "../api";
import { AuthLayout } from "../ui";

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
    <AuthLayout>
      <form className="login" onSubmit={submit}>
        <div className="only-small"><img src="/logo.png" alt="" />DataHub</div>
        <div>
          <h1>Log in</h1>
          <div className="sub">Use your work email to see your projects.</div>
        </div>
        {error && <div className="error" role="alert">{error}</div>}
        <label className="field">Email<input type="email" required autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label className="field">Password<input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <button className="btn pri" disabled={busy}>{busy ? "Logging in…" : "Log in"}</button>
        <div className="small">Forgot your password? Ask an administrator for a new link.</div>
      </form>
    </AuthLayout>
  );
}
