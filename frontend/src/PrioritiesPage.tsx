import { useEffect, useState, type FormEvent } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";

type LeadPriority = { number: number; label: string };

// Settings > Priorities: the priorities a lead can have; add, edit a description, delete.
export default function PrioritiesPage() {
  const { token } = useAuth();
  const [priorities, setPriorities] = useState<LeadPriority[]>([]);
  const [loading, setLoading] = useState(true);
  const [number, setNumber] = useState("");
  const [label, setLabel] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [editLabel, setEditLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    fetch(`${API_BASE}/api/lead-priorities`, { headers: authHeaders(token) })
      .then((res) => {
        if (!res.ok) throw new Error(`Could not load priorities (HTTP ${res.status})`);
        return res.json() as Promise<LeadPriority[]>;
      })
      .then(setPriorities)
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Could not load priorities"))
      .finally(() => setLoading(false));
  }, [token]);

  // The number field suggests the next free number.
  let nextNumber = 0;
  while (priorities.some((priority) => priority.number === nextNumber)) nextNumber++;

  // Sends one change; on success, puts its result in the list (no reload).
  async function send(method: string, path: string, body: object | null, apply: (data: LeadPriority) => void) {
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/lead-priorities${path}`, {
        method,
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Use a number from 0 to 99 and a description.");
      apply(data);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save");
    } finally {
      setBusy(false);
    }
  }

  function add(event: FormEvent) {
    event.preventDefault();
    void send("POST", "", { number: Number(number || nextNumber), label: label.trim() }, (added) => {
      setPriorities((list) => [...list, added].sort((left, right) => left.number - right.number));
      setNumber("");
      setLabel("");
    });
  }

  function saveEdit(event: FormEvent, priority: LeadPriority) {
    event.preventDefault();
    void send("PUT", `/${priority.number}`, { label: editLabel.trim() }, (saved) => {
      setPriorities((list) => list.map((item) => item.number === saved.number ? saved : item));
      setEditing(null);
    });
  }

  function remove(priority: LeadPriority) {
    if (!window.confirm(`Delete priority ${priority.number} - ${priority.label}? Leads that have it keep the number.`)) return;
    void send("DELETE", `/${priority.number}`, null, () => {
      setPriorities((list) => list.filter((item) => item.number !== priority.number));
    });
  }

  return (
    <div style={{ padding: "20px 24px", maxWidth: 760, boxSizing: "border-box" }}>
      <h1 style={{ fontSize: 20, color: "#032d60", fontWeight: 700, margin: "0 0 4px" }}>Priorities</h1>
      <p style={{ margin: "0 0 16px", color: "#706e6b", fontSize: 13 }}>The priorities a lead can have.</p>
      {error ? <p role="alert" style={{ margin: "0 0 10px", fontSize: 13, color: "#ba0517" }}>{error}</p> : null}
      <section style={{ border: "1px solid #dddbda", borderRadius: 8, background: "#fff", overflow: "hidden" }}>
        {loading ? <p style={{ margin: 0, padding: 14, fontSize: 13, color: "#706e6b" }}>Loading...</p> : null}
        {priorities.map((priority) => (
          <div key={priority.number} style={rowStyle}>
            <strong style={{ color: "#032d60" }}>{priority.number}</strong>
            {editing === priority.number ? (
              <form onSubmit={(event) => saveEdit(event, priority)} style={{ display: "flex", gap: 8, minWidth: 0 }}>
                <input required maxLength={255} value={editLabel} onChange={(e) => setEditLabel(e.target.value)} aria-label="Description" autoFocus style={inputStyle} />
                <button className="slds-button" type="submit" disabled={busy || !editLabel.trim()} style={primaryStyle}>Save</button>
                <button className="slds-button" type="button" onClick={() => setEditing(null)} disabled={busy} style={buttonStyle}>Cancel</button>
              </form>
            ) : (
              <>
                <span style={{ overflowWrap: "anywhere", minWidth: 0 }}>{priority.label}</span>
                <span style={{ display: "flex", gap: 6 }}>
                  <button className="slds-button" type="button" disabled={busy} onClick={() => { setEditing(priority.number); setEditLabel(priority.label); }} style={buttonStyle}>Edit</button>
                  <button className="slds-button" type="button" disabled={busy} onClick={() => remove(priority)} style={{ ...buttonStyle, color: "#ba0517", borderColor: "#f3c5c6" }}>Delete</button>
                </span>
              </>
            )}
          </div>
        ))}
        <form onSubmit={add} style={{ display: "grid", gridTemplateColumns: "80px minmax(0, 1fr) auto", gap: 8, alignItems: "end", padding: 14, background: "#fafaf9" }}>
          <label style={labelStyle}>
            Number
            <input type="number" min={0} max={99} value={number} placeholder={String(nextNumber)} onChange={(e) => setNumber(e.target.value)} style={inputStyle} />
          </label>
          <label style={labelStyle}>
            Description
            <input required maxLength={255} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Waiting on customer" style={inputStyle} />
          </label>
          <button className="slds-button" type="submit" disabled={busy || loading || !label.trim()} style={primaryStyle}>Add priority</button>
        </form>
      </section>
    </div>
  );
}

const rowStyle: React.CSSProperties = { display: "grid", gridTemplateColumns: "48px minmax(0, 1fr) auto", alignItems: "center", gap: 12, padding: "8px 14px", borderBottom: "1px solid #f3f2f2", fontSize: 13 };
const labelStyle: React.CSSProperties = { display: "grid", gap: 4, minWidth: 0, fontSize: 11, fontWeight: 600, color: "#706e6b" };
const inputStyle: React.CSSProperties = { boxSizing: "border-box", width: "100%", minWidth: 0, height: 34, padding: "0 8px", fontSize: 13, border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff" };
const buttonStyle: React.CSSProperties = { height: 32, padding: "0 12px", fontSize: 12, fontWeight: 600, border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff", color: "#3e3e3c", cursor: "pointer", whiteSpace: "nowrap" };
const primaryStyle: React.CSSProperties = { ...buttonStyle, height: 34, borderColor: "#0176d3", background: "#0176d3", color: "#fff" };
