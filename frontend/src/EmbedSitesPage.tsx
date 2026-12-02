import { useEffect, useState, type FormEvent } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";

// Settings > Customer page embedding: the websites allowed to show the customer page in a frame (dev). A change applies
// from the next time the page opens, with no build.
export default function EmbedSitesPage() {
  const { token } = useAuth();
  const [sites, setSites] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [origin, setOrigin] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    fetch(`${API_BASE}/api/embed-sites`, { headers: authHeaders(token) })
      .then((res) => {
        if (!res.ok) throw new Error(`Could not load the websites (HTTP ${res.status})`);
        return res.json() as Promise<string[]>;
      })
      .then(setSites)
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Could not load the websites"))
      .finally(() => setLoading(false));
  }, [token]);

  async function add(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/embed-sites`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ origin: origin.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Enter a website address like https://site.com");
      setSites((list) => [...list, data.origin as string].sort());
      setOrigin("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not add the website");
    } finally {
      setBusy(false);
    }
  }

  async function remove(site: string) {
    if (!window.confirm(`Stop allowing ${site} to show the customer page?`)) return;
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/embed-sites?origin=${encodeURIComponent(site)}`, { method: "DELETE", headers: authHeaders(token) });
      if (!res.ok) throw new Error(`Could not remove the website (HTTP ${res.status})`);
      setSites((list) => list.filter((item) => item !== site));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not remove the website");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ padding: "20px 24px", maxWidth: 720, boxSizing: "border-box" }}>
      <h1 style={{ fontSize: 20, color: "#032d60", fontWeight: 700, margin: "0 0 4px" }}>Customer page embedding</h1>
      <p style={{ margin: "0 0 16px", color: "#706e6b", fontSize: 13 }}>Websites allowed to show the customer page inside them. A change applies the next time the page opens.</p>
      {error ? <p role="alert" style={{ margin: "0 0 10px", fontSize: 13, color: "#ba0517" }}>{error}</p> : null}
      <section style={{ border: "1px solid #dddbda", borderRadius: 8, background: "#fff", overflow: "hidden" }}>
        {loading ? <p style={{ margin: 0, padding: 14, fontSize: 13, color: "#706e6b" }}>Loading...</p> : null}
        {!loading && !sites.length ? <p style={{ margin: 0, padding: 14, fontSize: 13, color: "#706e6b" }}>No websites yet: the customer page opens only on its own.</p> : null}
        {sites.map((site) => (
          <div key={site} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, padding: "8px 14px", borderBottom: "1px solid #f3f2f2", fontSize: 13 }}>
            <span style={{ overflowWrap: "anywhere", minWidth: 0 }}>{site}</span>
            <button className="slds-button" type="button" disabled={busy} onClick={() => void remove(site)} style={{ ...buttonStyle, color: "#ba0517", borderColor: "#f3c5c6" }}>Remove</button>
          </div>
        ))}
        <form onSubmit={add} style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "end", padding: 14, background: "#fafaf9" }}>
          <label style={{ display: "grid", gap: 4, flex: "1 1 260px", minWidth: 0, fontSize: 11, fontWeight: 600, color: "#706e6b" }}>
            Website address
            <input required value={origin} onChange={(e) => setOrigin(e.target.value)} placeholder="https://site.com" maxLength={255}
              style={{ boxSizing: "border-box", width: "100%", height: 34, padding: "0 8px", fontSize: 13, border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff" }} />
          </label>
          <button className="slds-button" type="submit" disabled={busy || loading || !origin.trim()} style={{ ...buttonStyle, height: 34, borderColor: "#0176d3", background: "#0176d3", color: "#fff" }}>Add website</button>
        </form>
      </section>
    </div>
  );
}

const buttonStyle: React.CSSProperties = { height: 32, padding: "0 12px", fontSize: 12, fontWeight: 600, border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff", color: "#3e3e3c", cursor: "pointer", whiteSpace: "nowrap" };
