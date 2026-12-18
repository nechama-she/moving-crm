import "./EmailComposer.css";
import { useEffect, useRef, useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders } from "./AuthContext";
import HtmlEmailEditor from "./HtmlEmailEditor";
import ReportFileGallery from "./ReportFileGallery";

// The email as the lead's Email tab shows it (GET/POST /api/leads/{id}/emails).
export type SentEmail = { message_id: string; timestamp: number; platform: "email"; role: string; text: string; subject: string; from_address: string };
// One of the lead's files as its Files show it: ref names it to the server (lead_files of POST /api/leads/{id}/emails).
export type LeadFile = { ref: string; name: string; group: string; content_type?: string };

// Gmail sends at most 25 MB of attachments.
const ATTACHMENTS_LIMIT = 25 * 1024 * 1024;
const MB = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)} MB`;
// An attachment's icon, as the customer page shows a file: a picture from the computer as itself, else the document
// icon with the file's type.
function FileIcon({ name, file }: { name: string; file?: File }) {
  const [preview, setPreview] = useState("");
  useEffect(() => {
    if (!file?.type.startsWith("image/")) return;
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  if (preview) return <img className="crm-email-composer-file-icon" src={preview} alt="" />;
  const type = name.includes(".") ? name.split(".").pop()!.slice(0, 4).toUpperCase() : "FILE";
  return <span className="crm-email-composer-file-icon" aria-hidden="true">
    <svg width="14" height="16" viewBox="0 0 24 28" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M4 1h10l6 6v20H4zM14 1v7h6M8 14h8M8 19h8" /></svg>
    <small>{type}</small>
  </span>;
}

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
  // A template picked while the email has text: the list asks before replacing it.
  const [replacing, setReplacing] = useState<{ name: string; subject: string; text: string } | null>(null);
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
    setReplacing(null);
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
  function pickTemplate(template: { name: string; subject: string; text: string }, confirmed = false) {
    if (!confirmed && !empty && html !== template.text) { setReplacing(template); return; }
    setHtml(template.text);
    if (!replyTo) setSubject(template.subject);
    setReplacing(null);
    setTemplatesOpen(false);
  }
  // A lead file's preview, as the customer page shows it (only its pictures and videos load one, when in view): a file
  // through the customer page's preview, a signed PDF through its own link; a page document has none.
  async function previewLeadFile(ref: string) {
    const [kind, id] = ref.split(":");
    const path = kind === "attachment" ? `customer-page/file-preview/${encodeURIComponent(id)}` : kind === "signed" ? `signed-pdfs/${encodeURIComponent(id)}/url` : "";
    if (!path) return null;
    const response = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/${path}`, { headers: authHeaders(token) });
    return response.ok ? ((await response.json()).url as string) || null : null;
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
      // Each picture written into the email (such as the company logo) goes beside it as an image, its HTML pointing to it
      // (cid:inline-<n>): the firewall blocks a request with a data: image in it. The same picture twice is sent once.
      const inline = new Map<string, string>();
      form.append("html", html.replace(/src=(["'])data:(image\/(?:png|jpe?g|gif|webp));base64,([A-Za-z0-9+/=\s]+)\1/gi, (_, quote: string, type: string, data: string) => {
        let name = inline.get(data);
        if (!name) {
          name = `inline-${inline.size + 1}`;
          inline.set(data, name);
          const bytes = Uint8Array.from(atob(data.replace(/\s/g, "")), char => char.charCodeAt(0));
          form.append("inline_images", new Blob([bytes], { type: type.toLowerCase() === "image/jpg" ? "image/jpeg" : type.toLowerCase() }), name);
        }
        return `src=${quote}cid:${name}${quote}`;
      }));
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
        <FileIcon name={file.name} file={file} />
        <span title={file.name}>{file.name}</span><small>{MB(file.size)}</small>
        <button type="button" aria-label={`Remove ${file.name}`} title="Remove" disabled={sending} onClick={() => setUploads(previous => previous.filter((_, at) => at !== index))}>{removeIcon}</button>
      </li>)}
      {pickedFiles.map(file => <li key={file.ref}>
        <FileIcon name={file.name} />
        <span title={file.name}>{file.name}</span><small>{file.group}</small>
        <button type="button" aria-label={`Remove ${file.name}`} title="Remove" disabled={sending} onClick={() => setPicked(previous => previous.filter(ref => ref !== file.ref))}>{removeIcon}</button>
      </li>)}
    </ul>}
    {pickerOpen && <section className="crm-email-composer-picker" aria-label="Lead files">
      <header><strong>Lead files</strong><button type="button" className="slds-button slds-button_neutral" onClick={() => setPickerOpen(false)}>Done</button></header>
      {leadFilesLoading && !leadFiles.length ? <p>Loading files...</p> : !leadFiles.length ? <p>This lead has no files.</p> : <div className="crm-report-gallery">
        {groups.map(group => <ReportFileGallery key={group} title={group} disabled={sending} selectedIds={picked} onSelectionChange={setPicked}
          files={leadFiles.filter(file => file.group === group).map(file => ({ id: file.ref, name: file.name, content_type: file.content_type }))}
          loadPreview={previewLeadFile} />)}
      </div>}
    </section>}
    {error && <p role="alert" className="crm-email-composer-error">{error}</p>}
    <footer>
      <div className="crm-email-composer-attach">
        <button type="button" className="slds-button slds-button_neutral" aria-haspopup="listbox" aria-expanded={templatesOpen} disabled={sending} onClick={() => void toggleTemplates()}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" /><path d="M14 3v6h6M8 13h8M8 17h5" /></svg>
          Templates
        </button>
        {templatesOpen && <div role="listbox" aria-label="Email templates" className="crm-email-composer-templates">
          {replacing ? <div className="crm-email-composer-replace" role="alertdialog" aria-label="Replace the email">
              <p>Replace the email you are writing with <strong>{replacing.name}</strong>?</p>
              <div>
                <button type="button" className="slds-button slds-button_neutral" autoFocus onClick={() => setReplacing(null)}>Cancel</button>
                <button type="button" className="slds-button slds-button_brand" onClick={() => pickTemplate(replacing, true)}>Replace</button>
              </div>
            </div>
            : templatesError ? <p className="crm-email-composer-error">{templatesError}</p>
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
