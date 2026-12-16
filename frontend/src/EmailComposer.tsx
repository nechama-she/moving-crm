import "./EmailComposer.css";
import { useEffect, useRef, useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders } from "./AuthContext";
import HtmlEmailEditor from "./HtmlEmailEditor";

// The email as the lead's Email tab shows it (GET/POST /api/leads/{id}/emails).
export type SentEmail = { message_id: string; timestamp: number; platform: "email"; role: string; text: string; subject: string; from_address: string };
// One of the lead's files as its Files show it: ref names it to the server (lead_files of POST /api/leads/{id}/emails).
export type LeadFile = { ref: string; name: string; group: string };

// Gmail sends at most 25 MB of attachments.
const ATTACHMENTS_LIMIT = 25 * 1024 * 1024;
const MB = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)} MB`;
const removeIcon = <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>;

/** A new email to the lead, or a reply to one of its emails (replyTo, in its thread), from the lead's Email tab: sent
 * from the company's address, with files uploaded and the lead's files (leadFiles, read by onLoadLeadFiles) attached. */
export default function EmailComposer({ leadId, token, to, subject: initialSubject, replyTo, leadFiles, leadFilesLoading, onLoadLeadFiles, onSent, onClose }: {
  leadId: string; token: string | null; to: string; subject: string; replyTo: string | null;
  leadFiles: LeadFile[]; leadFilesLoading: boolean; onLoadLeadFiles: () => void;
  onSent: (email: SentEmail) => void; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [subject, setSubject] = useState(initialSubject);
  const [html, setHtml] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [uploads, setUploads] = useState<File[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [attachMenu, setAttachMenu] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  // Email templates (Settings, Message templates), filled in with this lead's details: loaded each time the list opens.
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const [templates, setTemplates] = useState<{ id: string; name: string; subject: string; text: string }[] | null>(null);
  const [templatesError, setTemplatesError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  const pickedFiles = leadFiles.filter(file => picked.includes(file.ref));
  const groups = [...new Set(leadFiles.map(file => file.group))];
  function addUploads(chosen: FileList | null) {
    const added = Array.from(chosen || []);
    if (!added.length) return;
    const total = [...uploads, ...added].reduce((sum, file) => sum + file.size, 0);
    if (total > ATTACHMENTS_LIMIT) { setError(`The attachments are over 25 MB in total (${MB(total)}). Choose smaller files.`); return; }
    setError("");
    setUploads(previous => [...previous, ...added]);
  }
  async function toggleTemplates() {
    setAttachMenu(false);
    if (templatesOpen) { setTemplatesOpen(false); return; }
    setTemplatesOpen(true);
    setTemplates(null);
    setTemplatesError("");
    try {
      const response = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/message-templates?channel=email`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error(`Could not load the templates (error ${response.status}).`);
      const data = await response.json();
      setTemplates(Array.isArray(data.items) ? data.items : []);
    } catch (reason) { setTemplatesError(reason instanceof Error ? reason.message : "Could not load the templates."); }
  }
  // A picked template fills the email (asking first when it already has text); a reply keeps its "Re:" subject, so it
  // stays in its thread.
  function pickTemplate(template: { subject: string; text: string }) {
    if (!empty && html !== template.text && !window.confirm("Replace the email you are writing with this template?")) return;
    setHtml(template.text);
    if (!replyTo) setSubject(template.subject);
    setTemplatesOpen(false);
  }
  function openLeadFiles() {
    setAttachMenu(false);
    setPickerOpen(true);
    onLoadLeadFiles();
  }
  const empty = !html.replace(/<[^>]*>|&nbsp;|\s/g, "");
  async function send() {
    if (sending || !subject.trim() || empty) return;
    setSending(true); setError("");
    try {
      const form = new FormData();
      form.append("to", to);
      form.append("subject", subject.trim());
      form.append("html", html);
      if (replyTo) form.append("reply_to", replyTo);
      for (const ref of picked) form.append("lead_files", ref);
      for (const file of uploads) form.append("files", file, file.name);
      const response = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/emails`, {
        method: "POST", headers: authHeaders(token), body: form,
      });
      const raw = await response.text();
      let body: { detail?: unknown } | null = null;
      try { body = JSON.parse(raw); } catch { body = null; }
      // An error is shown whole: the CRM's message as it sent it, or else whatever answered (its status and text).
      if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail
        : `Could not send the email (error ${response.status}${response.statusText ? ` ${response.statusText}` : ""}): ${body?.detail !== undefined ? JSON.stringify(body.detail) : raw || "no details were given"}`);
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
    {(uploads.length > 0 || pickedFiles.length > 0) && <ul className="crm-email-composer-attachments" aria-label="Attachments">
      {uploads.map((file, index) => <li key={`upload-${index}`}>
        <span title={file.name}>{file.name}</span><small>{MB(file.size)}</small>
        <button type="button" aria-label={`Remove ${file.name}`} title="Remove" disabled={sending} onClick={() => setUploads(previous => previous.filter((_, at) => at !== index))}>{removeIcon}</button>
      </li>)}
      {pickedFiles.map(file => <li key={file.ref}>
        <span title={file.name}>{file.name}</span><small>{file.group}</small>
        <button type="button" aria-label={`Remove ${file.name}`} title="Remove" disabled={sending} onClick={() => setPicked(previous => previous.filter(ref => ref !== file.ref))}>{removeIcon}</button>
      </li>)}
    </ul>}
    {pickerOpen && <section className="crm-email-composer-picker" aria-label="Lead files">
      <header><strong>Lead files</strong><button type="button" className="slds-button slds-button_neutral" onClick={() => setPickerOpen(false)}>Done</button></header>
      {leadFilesLoading && !leadFiles.length ? <p>Loading files...</p> : !leadFiles.length ? <p>This lead has no files.</p> : groups.map(group => <fieldset key={group}>
        <legend>{group}</legend>
        {leadFiles.filter(file => file.group === group).map(file => <label key={file.ref}>
          <input type="checkbox" checked={picked.includes(file.ref)} disabled={sending}
            onChange={event => setPicked(previous => event.target.checked ? [...previous, file.ref] : previous.filter(ref => ref !== file.ref))} />
          <span>{file.name}</span>
        </label>)}
      </fieldset>)}
    </section>}
    {error && <p role="alert" className="crm-email-composer-error">{error}</p>}
    <footer>
      <div className="crm-email-composer-attach">
        <button type="button" className="slds-button slds-button_neutral" aria-haspopup="listbox" aria-expanded={templatesOpen} disabled={sending} onClick={() => void toggleTemplates()}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" /><path d="M14 3v6h6M8 13h8M8 17h5" /></svg>
          Templates
        </button>
        {templatesOpen && <div role="listbox" aria-label="Email templates" className="crm-email-composer-templates">
          {templatesError ? <p className="crm-email-composer-error">{templatesError}</p>
            : templates === null ? <p>Loading templates...</p>
            : templates.length === 0 ? <p>No email templates yet. An admin can add them in Settings, Message templates.</p>
            : templates.map(template => <button key={template.id} type="button" role="option" aria-selected={false} onClick={() => pickTemplate(template)}>
                <strong>{template.name}</strong><span>{template.subject}</span>
              </button>)}
        </div>}
        <span className="crm-email-composer-attach-button">
        <button type="button" className="slds-button slds-button_neutral" aria-haspopup="menu" aria-expanded={attachMenu} disabled={sending} onClick={() => { setTemplatesOpen(false); setAttachMenu(open => !open); }}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m21.4 11.1-9.2 9.2a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7l-9.2 9.2a2 2 0 0 1-2.8-2.8l8.5-8.5" /></svg>
          Attach
        </button>
        {attachMenu && <div role="menu">
          <button type="button" role="menuitem" onClick={() => { setAttachMenu(false); fileInput.current?.click(); }}>Upload from computer</button>
          <button type="button" role="menuitem" onClick={openLeadFiles}>From lead files</button>
        </div>}
        <input ref={fileInput} type="file" multiple hidden onChange={event => { addUploads(event.target.files); event.target.value = ""; }} />
        </span>
      </div>
      <button type="button" className="slds-button slds-button_brand" disabled={sending || !subject.trim() || empty} onClick={() => void send()}>{sending ? "Sending..." : "Send"}</button>
    </footer>
  </dialog>;
}
