import { FormEvent, useState } from "react";
import { api } from "../api";
import { AuthLayout } from "../ui";

export default function Verify() {
  const token = new URLSearchParams(window.location.search).get("token") ?? "";
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (password !== again) return setError("The two passwords do not match");
    try {
      await api("/auth/verify-email", { method: "POST", json: { token, password } });
      setDone(true);
    } catch (err: any) {
      setError(err.message);
    }
  };
  return (
    <AuthLayout>
      {done ? (
        <div className="login">
          <h1>Email confirmed</h1>
          <div>Your password is set. You can log in now.</div>
          <a className="btn pri" href="/">Go to log in</a>
        </div>
      ) : (
        <form className="login" onSubmit={submit}>
          <div>
            <h1>Set your password</h1>
            <div className="sub">This confirms your email address and activates your DataHub account.</div>
          </div>
          {error && <div className="error" role="alert">{error}</div>}
          <label className="field">New password (10 characters or more)<input type="password" required minLength={10} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
          <label className="field">Repeat password<input type="password" required autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></label>
          <button className="btn pri">Confirm and set password</button>
        </form>
      )}
    </AuthLayout>
  );
}
