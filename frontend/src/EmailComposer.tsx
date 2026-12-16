import "./EmailComposer.css";
import { useEffect, useRef, useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders } from "./AuthContext";
import HtmlEmailEditor from "./HtmlEmailEditor";

// The email as the lead's Email tab shows it (GET/POST /api/leads/{id}/emails).
export type SentEmail = { message_id: string; timestamp: number; platform: "email"; role: string; text: string; subject: string; from_address: string };

/** A new email to the lead, or a reply to one of its emails (replyTo, in its thread), from the lead's Email tab: sent
 * from the company's address. */
export default function EmailComposer({ leadId, token, to, subject: initialSubject, replyTo, onSent, onClose }: {
  leadId: string; token: string | null; to: string; subject: string; replyTo: string | null;
  onSent: (email: SentEmail) => void; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [subject, setSubject] = useState(initialSubject);
  const [html, setHtml] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { dialog.current?.showModal(); }, []);
  const empty = !html.replace(/<[^>]*>|&nbsp;|\s/g, "");
  async function send() {
    if (sending || !subject.trim() || empty) return;
    setSending(true); setError("");
    try {
      const response = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/emails`, {
        method: "POST", headers: { ...authHeaders(token), "Content-Type": "application/json" },
        body: JSON.stringify({ to, subject: subject.trim(), html, reply_to: replyTo }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : `Could not send the email (error ${response.status}). Please try again.`);
      onSent(body as SentEmail);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not send the email. Please try again."); }
    finally { setSending(false); }
  }
  return <dialog ref={dialog} className="crm-email-composer" aria-labelledby="email-composer-title" onCancel={event => { event.preventDefault(); if (!sending) onClose(); }}>
    <header>
      <h2 id="email-composer-title">{replyTo ? "Reply" : "New email"}</h2>
      <button type="button" className="slds-button slds-button_neutral" disabled={sending} onClick={onClose}>Close</button>
    </header>
    <div className="crm-email-composer-fields">
      <label>To<input className="slds-input" value={to} readOnly /></label>
      <label>Subject<input className="slds-input" value={subject} maxLength={998} disabled={sending} onChange={event => setSubject(event.target.value)} /></label>
    </div>
    <div className="crm-email-composer-body"><HtmlEmailEditor value={html} onChange={setHtml} disabled={sending} placeholders={[]} /></div>
    {error && <p role="alert" className="crm-email-composer-error">{error}</p>}
    <footer>
      <button type="button" className="slds-button slds-button_brand" disabled={sending || !subject.trim() || empty} onClick={() => void send()}>{sending ? "Sending..." : "Send"}</button>
    </footer>
  </dialog>;
}
