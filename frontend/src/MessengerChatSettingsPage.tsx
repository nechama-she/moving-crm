import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";
import ToggleSwitch from "./ToggleSwitch";

// The user's own switch (enabled); admins also get the system's and the one for leads with no rep.
type Switches = { enabled: boolean; system?: boolean; unassigned?: boolean };

const ROWS: { name: keyof Switches; title: string; hint: string }[] = [
  { name: "system", title: "All messages", hint: "Off: the chat answers no Messenger or Instagram message." },
  { name: "unassigned", title: "Leads with no rep", hint: "Off: the chat does not answer the Messenger and Instagram messages of leads that are not assigned to a rep." },
  { name: "enabled", title: "My leads", hint: "Off: the chat does not answer the Messenger and Instagram messages of the leads assigned to you." },
];

// Settings > Messenger & Instagram chat. The chat answers a Messenger or Instagram message only when every level is on: the system, the company
// (on the Companies page), the lead's rep (or, with no rep, the unassigned leads' switch) and the lead.
export default function MessengerChatSettingsPage() {
  const { token, user } = useAuth();
  const [switches, setSwitches] = useState<Switches | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const request = useCallback(async (init?: RequestInit) => {
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/messenger-chat`, { ...init, headers: { "Content-Type": "application/json", ...authHeaders(token) } });
      if (!res.ok) throw new Error(`Could not ${init ? "save" : "load"} the chat settings (HTTP ${res.status})`);
      setSwitches(await res.json() as Switches);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not reach the chat settings");
    }
  }, [token]);

  useEffect(() => { void request(); }, [request]);

  async function save(name: keyof Switches, value: boolean) {
    setSaving(true);
    await request({ method: "PUT", body: JSON.stringify({ [name]: value }) });
    setSaving(false);
  }

  return (
    <div style={{ padding: "20px 24px", maxWidth: 720, boxSizing: "border-box" }}>
      <h1 style={{ fontSize: 20, color: "#032d60", fontWeight: 700, margin: "0 0 4px" }}>Messenger &amp; Instagram chat</h1>
      <p style={{ margin: "0 0 16px", color: "#706e6b", fontSize: 13 }}>
        {user?.role === "admin"
          ? "The chat answers a Messenger or Instagram message only when every level is on: these switches, the company's (on the Companies page), the rep's and the lead's."
          : "Whether the chat answers your clients on Messenger and Instagram. You can change it at any time."}
      </p>
      {error ? <p role="alert" style={{ margin: "0 0 10px", fontSize: 13, color: "#ba0517" }}>{error}</p> : null}
      <section style={{ border: "1px solid #dddbda", borderRadius: 8, background: "#fff", overflow: "hidden" }}>
        {!switches ? <p style={{ margin: 0, padding: 14, fontSize: 13, color: "#706e6b" }}>{error ? "" : "Loading..."}</p>
          : ROWS.filter((row) => switches[row.name] !== undefined).map(({ name, title, hint }) => (
            <div key={name} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16, padding: "12px 14px", borderTop: "1px solid #f3f2f2", marginTop: -1 }}>
              <span>
                <strong style={{ display: "block", fontSize: 14, color: "#181818" }}>{title}</strong>
                <small style={{ display: "block", marginTop: 2, fontSize: 12, color: "#706e6b" }}>{hint}</small>
              </span>
              <ToggleSwitch checked={!!switches[name]} disabled={saving} label={switches[name] ? "On" : "Off"}
                onChange={(value) => void save(name, value)} />
            </div>
          ))}
      </section>
    </div>
  );
}
