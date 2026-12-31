import { useState } from "react";
import { API_BASE } from "../apiConfig";
import { authHeaders } from "../AuthContext";
import type { Lead } from "../leadUtils";
import Icon from "./Icon";

const BOOKED = new Set(["booked", "scheduled", "completed"]);
const nameOf = (lead: Lead) => String(lead.full_name || "Unnamed lead");
const stageOf = (lead: Lead) => String(lead.status || "new").toLowerCase();
const count = (n: number) => `${n} lead${n === 1 ? "" : "s"}`;

// Deletes the leads ticked in the list, all in one request. The signed ones are not deleted: they stay ticked, so they
// stay here with the reason.
export default function DeleteLeadsDialog({ token, leads, onClose, onDeleted }: {
  token: string | null; leads: Lead[]; onClose: () => void; onDeleted: (leadIds: string[]) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [signed, setSigned] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState("");
  const booked = leads.filter(lead => BOOKED.has(stageOf(lead))).length;
  const kept = leads.filter(lead => signed.has(lead.id)).length;

  async function deleteAll() {
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/leads/delete`, {
        method: "POST", headers: { ...authHeaders(token), "Content-Type": "application/json" },
        body: JSON.stringify({ lead_ids: leads.map(lead => lead.id) }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
      const signedNow = new Set<string>(body.signed_lead_ids);
      setSigned(signedNow);
      // Neither deleted now nor signed: someone deleted it already.
      const gone = leads.filter(lead => !signedNow.has(lead.id)).map(lead => lead.id);
      if (gone.length) onDeleted(gone);
      if (!signedNow.size) onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Failed to delete leads");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="aur-dialog-backdrop" onMouseDown={event => { if (event.target === event.currentTarget && !busy) onClose(); }}>
      <section className="aur-card aur-dialog" role="alertdialog" aria-modal="true" aria-labelledby="delete-leads-title" onKeyDown={event => { if (event.key === "Escape" && !busy) onClose(); }}>
        <header>
          <strong id="delete-leads-title">{`Delete ${count(leads.length)}?`}</strong>
          <button type="button" className="aur-icon-btn" aria-label="Close" disabled={busy} onClick={onClose}><Icon name="close" size={16} /></button>
        </header>
        <p>Their jobs, files, payments and tasks are deleted too. This cannot be undone.</p>
        {booked > 0 && <p className="aur-alert" role="alert">{`${count(booked)} here ${booked === 1 ? "is" : "are"} booked, scheduled or completed.`}</p>}
        {kept > 0 && !busy && <p className="aur-alert" role="alert">{`${count(kept)} could not be deleted. A lead with signed documents cannot be deleted.`}</p>}
        {error && <p className="aur-alert" role="alert">{error}</p>}
        <ul>
          {leads.map(lead => (
            <li key={lead.id}>
              <span><b>{nameOf(lead)}</b><small className="aur-muted">{signed.has(lead.id) ? "Has signed documents" : String(lead.company_name || "Unassigned company")}</small></span>
              <span className={`aur-stage stage-${stageOf(lead)}`}>{stageOf(lead)}</span>
            </li>
          ))}
        </ul>
        <footer>
          <button type="button" className="aur-btn is-ghost" autoFocus disabled={busy} onClick={onClose}>Cancel</button>
          <button type="button" className="aur-btn is-danger" disabled={busy || !leads.length} onClick={() => void deleteAll()}>
            {busy ? "Deleting…" : `Delete ${count(leads.length)}`}
          </button>
        </footer>
      </section>
    </div>
  );
}
