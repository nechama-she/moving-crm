import { useState } from "react";
import { API_BASE } from "../apiConfig";
import { authHeaders } from "../AuthContext";
import type { Lead } from "../leadUtils";
import Icon from "./Icon";

const BOOKED = new Set(["booked", "scheduled", "completed"]);
const nameOf = (lead: Lead) => String(lead.full_name || "Unnamed lead");
const stageOf = (lead: Lead) => String(lead.status || "new").toLowerCase();
const count = (n: number) => `${n} lead${n === 1 ? "" : "s"}`;

// Deletes the leads ticked in the list, one after another, as the lead page's own Delete does. The ones that could not
// be deleted stay ticked, so they stay here with the reason.
export default function DeleteLeadsDialog({ token, leads, onClose, onDeleted }: {
  token: string | null; leads: Lead[]; onClose: () => void; onDeleted: (leadIds: string[]) => void;
}) {
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [failures, setFailures] = useState<Record<string, string>>({});
  const busy = progress !== null;
  const booked = leads.filter(lead => BOOKED.has(stageOf(lead))).length;
  const failed = leads.filter(lead => failures[lead.id]).length;

  async function deleteAll() {
    const deleted: string[] = [];
    const failedNow: Record<string, string> = {};
    for (const [index, lead] of leads.entries()) {
      setProgress({ done: index, total: leads.length });
      try {
        const res = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(lead.id)}`, { method: "DELETE", headers: authHeaders(token) });
        // 404: someone deleted it already.
        if (!res.ok && res.status !== 404) {
          const body = await res.json().catch(() => ({}));
          throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
        }
        deleted.push(lead.id);
      } catch (reason) {
        failedNow[lead.id] = reason instanceof Error ? reason.message : "Failed to delete lead";
      }
    }
    setFailures(failedNow);
    setProgress(null);
    if (deleted.length) onDeleted(deleted);
    if (!Object.keys(failedNow).length) onClose();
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
        {failed > 0 && !busy && <p className="aur-alert" role="alert">{`${count(failed)} could not be deleted. A lead with signed documents cannot be deleted.`}</p>}
        <ul>
          {leads.map(lead => (
            <li key={lead.id}>
              <span><b>{nameOf(lead)}</b><small className="aur-muted">{failures[lead.id] || String(lead.company_name || "Unassigned company")}</small></span>
              <span className={`aur-stage stage-${stageOf(lead)}`}>{stageOf(lead)}</span>
            </li>
          ))}
        </ul>
        <footer>
          <button type="button" className="aur-btn is-ghost" autoFocus disabled={busy} onClick={onClose}>Cancel</button>
          <button type="button" className="aur-btn is-danger" disabled={busy || !leads.length} onClick={() => void deleteAll()}>
            {progress ? `Deleting ${progress.done + 1} of ${progress.total}…` : `Delete ${count(leads.length)}`}
          </button>
        </footer>
      </section>
    </div>
  );
}
