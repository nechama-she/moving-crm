import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { API_BASE } from "./apiConfig";
import { authHeaders } from "./AuthContext";

type EmailRow = { company_id: string; thread_id: string; email_id: string; lead_id: string; client: string; from: string; subject: string; message: string; company: string; rep: string; occurred_at: string };

// The Sales Work Queue's Unanswered Emails, as Unanswered Messages: each email thread whose last email is the
// customer's, until someone replies or ends it.
// marked: the email a notice opened the page on; its row is marked and scrolled to.
export default function UnansweredEmails({ token, revision, marked, onCountChange }: { token: string; revision: number; marked: string; onCountChange: (count: number) => void }) {
  const [tab, setTab] = useState<"unanswered" | "ended">("unanswered");
  const [rows, setRows] = useState<EmailRow[]>([]);
  const [counts, setCounts] = useState({ unanswered: 0, ended: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/unanswered-messages/emails?ended=${tab === "ended"}`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`Could not load emails (HTTP ${res.status})`);
      const data = await res.json() as { items: EmailRow[]; counts: { unanswered: number; ended: number } };
      setRows(data.items);
      setCounts(data.counts);
      onCountChange(data.counts.unanswered);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load emails");
    } finally {
      setLoading(false);
    }
  }, [tab, token, onCountChange]);

  // revision: a live update said the emails changed.
  useEffect(() => { void load(); }, [load, revision]);
  useEffect(() => {
    if (marked) document.querySelector(`[data-email-row="${CSS.escape(marked)}"]`)?.scrollIntoView({ block: "center" });
  }, [marked, rows]);

  async function setEnded(row: EmailRow, ended: boolean) {
    const res = await fetch(`${API_BASE}/api/unanswered-messages/emails/end`, {
      method: "PATCH", headers: { "Content-Type": "application/json", ...authHeaders(token) },
      body: JSON.stringify({ company_id: row.company_id, thread_id: row.thread_id, ended }),
    });
    if (!res.ok) setError("Could not update the email. Try again.");
    await load();
  }

  const cell = { padding: "10px 12px", borderTop: "1px solid #e5e7eb", fontSize: 13, verticalAlign: "top" as const };
  return (
    <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
      <div style={{ padding: "16px 18px 12px", display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Unanswered Emails ({counts.unanswered})</h2>
        <div style={{ display: "flex", gap: 6 }}>
          {(["unanswered", "ended"] as const).map((key) => (
            <button key={key} className="slds-button" type="button" aria-pressed={tab === key} onClick={() => setTab(key)}
              style={{ padding: "5px 12px", borderRadius: 999, border: "1px solid #cbd5e1", background: tab === key ? "#0176d3" : "#fff", color: tab === key ? "#fff" : "#334155", fontSize: 12, fontWeight: 700 }}>
              {key === "unanswered" ? `Unanswered (${counts.unanswered})` : `Ended (${counts.ended})`}
            </button>
          ))}
        </div>
      </div>
      {error ? <p role="alert" style={{ margin: "0 18px 12px", color: "#ba0517", fontSize: 13 }}>{error}</p> : null}
      {loading ? <p style={{ margin: "0 18px 16px", color: "#706e6b", fontSize: 13 }}>Loading...</p> : null}
      {!loading && !rows.length ? <p style={{ margin: "0 18px 16px", color: "#706e6b", fontSize: 13 }}>{tab === "unanswered" ? "No emails waiting for a reply." : "No ended emails in the last day."}</p> : null}
      {rows.length ? (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead><tr>{["Client", "Email", "Company", "Rep", "Received", ""].map((title) => <th key={title} style={{ ...cell, borderTop: 0, textAlign: "left", fontSize: 11, color: "#64748b", textTransform: "uppercase" }}>{title}</th>)}</tr></thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${row.company_id}:${row.thread_id}`} data-email-row={row.email_id} className={row.email_id === marked ? "queue-activity-marked" : undefined}>
                  <td style={cell}>{row.lead_id ? <Link to={`/leads/${encodeURIComponent(row.lead_id)}`}>{row.client}</Link> : row.client}<div style={{ color: "#64748b", fontSize: 12 }}>{row.from}</div></td>
                  <td style={{ ...cell, maxWidth: 420 }}><strong>{row.subject || "(no subject)"}</strong><div style={{ color: "#334155", whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 60, overflow: "hidden" }}>{row.message}</div></td>
                  <td style={cell}>{row.company}</td>
                  <td style={cell}>{row.rep}</td>
                  <td style={{ ...cell, whiteSpace: "nowrap" }}>{new Date(row.occurred_at).toLocaleString()}</td>
                  <td style={cell}>
                    <button className="slds-button" type="button" onClick={() => void setEnded(row, tab === "unanswered")}
                      style={{ padding: "5px 10px", border: "1px solid #cbd5e1", borderRadius: 4, background: "#fff", fontSize: 12, whiteSpace: "nowrap" }}>
                      {tab === "unanswered" ? "End conversation" : "Reopen"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
