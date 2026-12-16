import { useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";

/** An admin sets a new temporary password for a user who doesn't know theirs (any user page): typed here, shown so it
 * can be given to them; they choose their own at their next login. Only admins see it. */
export default function ResetPasswordButton({ userId, userName, onReset }: { userId: string; userName: string; onReset?: () => void }) {
  const { token, user } = useAuth();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  if (user?.role !== "admin") return null;
  async function save() {
    if (!password.trim() || saving) return;
    setSaving(true); setError(""); setDone("");
    try {
      const response = await fetch(`${API_BASE}/api/users/${encodeURIComponent(userId)}/password`, {
        method: "PUT", headers: { "Content-Type": "application/json", ...authHeaders(token) }, body: JSON.stringify({ password }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "Could not reset the password.");
      setOpen(false); setPassword("");
      setDone(`Password reset. Give ${userName} the new password; they will choose their own at their next login.`);
      onReset?.();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not reset the password."); }
    finally { setSaving(false); }
  }
  return <div style={{ display: "grid", gap: 6, marginTop: 6 }}>
    <div><button className="slds-button" type="button" disabled={saving} onClick={() => { setOpen((value) => !value); setPassword(""); setError(""); setDone(""); }}
      style={{ ...button, border: "1px solid #c9c7c5", background: "#fff", color: "#0176d3" }}>Reset password</button></div>
    {open && <>
      <label style={{ fontSize: 12, fontWeight: 600 }}>
        New temporary password
        <input className="slds-input" type="text" name={`reset-password-${userId}`} autoComplete="new-password" value={password} disabled={saving}
          onChange={(event) => setPassword(event.target.value)} style={{ display: "block", marginTop: 4, width: "100%", minWidth: 180 }} />
      </label>
      <span style={{ fontSize: 11, color: "#64748b" }}>At least 10 characters, with uppercase, lowercase, and a number. They choose their own at their next login.</span>
      <div style={{ display: "flex", gap: 8 }}>
        <button className="slds-button" type="button" disabled={saving || !password.trim()} onClick={() => void save()}
          style={{ ...button, border: "1px solid #0176d3", background: "#0176d3", color: "#fff" }}>{saving ? "Saving..." : "Save password"}</button>
        <button className="slds-button" type="button" disabled={saving} onClick={() => { setOpen(false); setPassword(""); setError(""); }}
          style={{ ...button, border: "1px solid #c9c7c5", background: "#fff", color: "#3e3e3c" }}>Cancel</button>
      </div>
    </>}
    {error && <span role="alert" style={{ fontSize: 12, color: "#ba0517" }}>{error}</span>}
    {done && <span role="status" style={{ fontSize: 12, color: "#2e844a" }}>{done}</span>}
  </div>;
}

const button: React.CSSProperties = { borderRadius: 4, padding: "6px 10px", fontSize: 12, fontWeight: 600 };
