import { useEffect, useRef, useState } from 'react';
import Signing, { type SignResult } from './Signing';
import { authHeaders, useAuth } from './AuthContext';
import PdfPages from './PdfPages';

// The Re-sign answer: the signature removed, and the estimate's status without it.
// The job's price sheet on rep pages, and how long the job keeps it.
export type PriceSheet = { name: string; earlier_version: boolean; url: string; signed: boolean; valid_days: number; valid_until: string | null; current: { name: string } | null };
export type SignatureRemoved = { removed_id: string; signature_status: 'unsigned' | 'signed' | 'changed'; work_order_available: boolean;
  bill_of_lading: { signed: boolean } | null; price_sheet: PriceSheet | null };
import './PdfViewer.css';

export default function EstimateViewer({ base, headers, customerName, version, url, error, onClose, alreadySigned = false, approved = true, rep = false, onApproved, filename, onSignatureRemoved, onSigned, signedElsewhere = 0, signatureRemovedElsewhere = 0 }: {
  base: string; headers: Record<string, string>; customerName: string; version: string; filename: string;
  url: string; error: string; onClose: () => void;
  alreadySigned?: boolean;
  // Signing needs a rep's approval of this exact estimate; the rep view can give it.
  approved?: boolean; rep?: boolean; onApproved?: () => void;
  // Called once Re-sign removes the saved signature: the page opens the current estimate in its place,
  // so what is signed next is what the estimate is now, even if it changed elsewhere.
  onSignatureRemoved: (result: SignatureRemoved) => void;
  // Called once the signature is saved: the page shows the estimate signed right away.
  onSigned: (signature: SignResult) => void;
  // Counts the estimate signed on another open page of the move: this one then shows it signed.
  signedElsewhere?: number;
  // Counts the signature removed on another open page (Re-sign): this one then shows the unsigned copy the page gives.
  signatureRemovedElsewhere?: number;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [signing, setSigning] = useState(false);
  // Each time the estimate opens: a move day marked Full on the dispatch calendar that nobody approved booking on yet.
  // The customer is told their moving team needs to approve it; a rep that it can't be booked; an admin, or the
  // dispatcher the lead is assigned to (signed in to the CRM), is asked and can approve it. The server enforces the
  // same on approving and signing.
  const { user, token } = useAuth();
  const canApproveDay = rep && !!token && (user?.role === 'admin' || user?.role === 'dispatch');
  const [blockedDay, setBlockedDay] = useState(false);
  const [approvingDay, setApprovingDay] = useState(false);
  const [dayNotice, setDayNotice] = useState<{ title: string; message: string; canBook: boolean } | null>(null);
  const dayNoticeDialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { if (dayNotice) dayNoticeDialog.current?.showModal(); }, [dayNotice]);
  useEffect(() => {
    if (alreadySigned) return;
    let cancelled = false;
    void (async () => {
      const response = await fetch(base + '/full-day', { headers, cache: 'no-store' }).catch(() => null);
      const day = response?.ok ? await response.json().catch(() => null) as { full?: boolean; approved?: boolean; day?: string; company?: string } | null : null;
      if (cancelled || !day?.full || day.approved) return;
      setBlockedDay(true);
      const calendar = day.company ? `the ${day.company} dispatch calendar` : 'the dispatch calendar';
      setDayNotice(!rep
        ? { title: 'Your move date needs approval', message: `${day.day} needs to be approved by your moving team before you can sign. Please contact your rep.`, canBook: false }
        : canApproveDay
          ? { title: 'This day is full', message: `${day.day} is marked full on ${calendar}. Are you sure you want to book on this day?`, canBook: true }
          : { title: 'This day is full', message: `${day.day} is marked full on ${calendar}, so a job can't be booked on it. Ask dispatch, or choose another date.`, canBook: false });
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  async function closeDayNotice(book: boolean) {
    if (book) {
      setApprovingDay(true);
      try {
        const response = await fetch(base + '/full-day-approval', { method: 'POST', headers: authHeaders(token), cache: 'no-store' }).catch(() => null);
        const body = await response?.json().catch(() => null) as { detail?: string } | null;
        if (!response?.ok) {
          setDayNotice({ title: "Couldn't approve this day", message: body?.detail || 'Try again in a moment.', canBook: false });
          return;
        }
        setBlockedDay(false);
      } finally {
        setApprovingDay(false);
      }
    }
    dayNoticeDialog.current?.close();
    setDayNotice(null);
  }
  // On a phone the form opens above the pages: brought into view when it opens.
  const signForm = useRef<HTMLElement>(null);
  useEffect(() => { if (signing) signForm.current?.scrollIntoView({ block: 'nearest' }); }, [signing]);
  const [savedHere, setSigned] = useState(false);
  const [cleared, setCleared] = useState(false);
  const [clearing, setClearing] = useState(false);
  const signed = (!cleared && alreadySigned) || savedHere;
  const [signedUrl, setSignedUrl] = useState('');
  const [loadError, setLoadError] = useState('');
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => () => { if (signedUrl) URL.revokeObjectURL(signedUrl); }, [signedUrl]);
  async function resign() {
    setClearing(true); setLoadError('');
    try {
      const remove = (withoutCopy: boolean) => fetch(`${base}/estimate-signatures/${encodeURIComponent(version)}/resign${withoutCopy ? '?without_copy=true' : ''}`, { method: 'POST', headers, cache: 'no-store' });
      let response = await remove(false);
      if (response.status === 409) {
        // No copy of the signed PDF could be saved: removed only if the person confirms.
        const detail = (await response.json().catch(() => ({}))).detail;
        if (detail?.code !== 'no_copy') throw new Error('Could not remove the signature. Please try Re-sign again.');
        if (!window.confirm(detail.message)) return;
        response = await remove(true);
      }
      if (!response.ok) throw new Error('Could not remove the signature. Please try Re-sign again.');
      setCleared(true); setSigned(false);
      onSignatureRemoved(await response.json());
    } catch (e) { setLoadError((e as Error).message); }
    finally { setClearing(false); }
  }
  const [approving, setApproving] = useState(false);
  async function approve() {
    setApproving(true); setLoadError('');
    try {
      const response = await fetch(`${base}/estimate-signatures/${encodeURIComponent(version)}/approve`, { method: 'POST', headers, cache: 'no-store' });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not approve the estimate. Please try again.');
      onApproved?.();
    } catch (e) { setLoadError((e as Error).message); }
    finally { setApproving(false); }
  }
  async function showSigned(id: string) {
    setSigned(true); setSigning(false); setLoadError('');
    try {
      const response = await fetch(`${base}/estimate-signatures/${encodeURIComponent(id)}/pdf`, { headers, cache: 'no-store' });
      if (!response.ok) throw new Error('Your signature is saved, but the signed PDF could not load. Try again.');
      setSignedUrl(URL.createObjectURL(await response.blob()));
    } catch (e) { setLoadError((e as Error).message); }
  }
  // Signed on another open page while this shows the approved copy: the signed copy takes its place.
  useEffect(() => {
    if (signedElsewhere && approved && version && !signed) void showSigned(version);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedElsewhere]);
  // The signature was removed on another open page: back to the unsigned copy.
  useEffect(() => {
    if (!signatureRemovedElsewhere) return;
    setCleared(true); setSigned(false); setSignedUrl(''); setSigning(false); setLoadError('');
  }, [signatureRemovedElsewhere]);
  return <dialog ref={dialog} className="pdf-viewer" aria-labelledby="estimate-viewer-title" onCancel={e => { e.preventDefault(); if (!signing && !clearing) onClose(); }}>
    <header className="pdf-viewer-header">
      <div><h2 id="estimate-viewer-title">Your estimate</h2><p>{signed ? 'Your signature has been saved.' : blockedDay ? (rep ? 'The move day is full on the dispatch calendar.' : 'Your moving team needs to approve your move date before you can sign.') : !approved ? (rep ? 'Review this estimate, then approve it for signing.' : 'Your moving team is reviewing this estimate. You can sign it once they approve it.') : 'Review your estimate, then sign here.'}</p></div>
      <div className="pdf-viewer-actions">
        {url && version && signed && <button className="cm-secondary-btn" disabled={clearing} onClick={() => void resign()} title="Remove the saved signature and sign this estimate again">{clearing ? 'Removing signature...' : 'Re-sign'}</button>}
        {url && version && !signed && !approved && rep && <button className="cm-primary" disabled={approving || blockedDay} title={blockedDay ? 'The move day is full on the dispatch calendar' : undefined} onClick={() => void approve()}>{approving ? 'Approving...' : 'Approve for signing'}</button>}
        {url && version && !signed && approved && <button className="cm-primary" disabled={blockedDay} title={blockedDay ? 'Your moving team needs to approve the move date first' : undefined} onClick={() => setSigning(true)}>Sign estimate</button>}
        {(signedUrl || ((!signed || alreadySigned) && url)) && <a className="cm-secondary-btn" href={signedUrl || url} download={filename}>Download PDF</a>}
        <button className="cm-secondary-btn" disabled={signing || clearing} onClick={onClose} aria-label="Close estimate">Close</button>
      </div>
    </header>
    {error && <p role="alert">{error}</p>}
    {loadError && <p role="alert">{loadError} <button className="cm-secondary-btn" onClick={() => void showSigned(version)}>Retry signed PDF</button></p>}
    <div className="pdf-viewer-content">
      {/* Drawn on every device: a copy arriving from another page (approved, signed, changed) replaces the pages in place. */}
      {url ? <PdfPages url={signedUrl || url} title={signed ? 'Signed estimate PDF' : 'Estimate PDF'} /> : !error && <p role="status">Preparing your latest estimate...</p>}
      {signing && <aside ref={signForm}><Signing base={base} headers={headers} customerName={customerName} disabled={false} version={version} hideHistory onClose={() => setSigning(false)} onSigned={signature => { onSigned(signature); void showSigned(signature.id); }} /></aside>}
    </div>
    {dayNotice && <dialog ref={dayNoticeDialog} className="day-full-notice" aria-labelledby="day-full-title" aria-describedby="day-full-message"
      onCancel={e => { e.preventDefault(); e.stopPropagation(); if (!approvingDay) void closeDayNotice(false); }}>
      <div className="day-full-notice-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <rect x="3" y="4" width="18" height="17" rx="2" /><path d="M16 2v4M8 2v4M3 10h18M10 14l4 4M14 14l-4 4" />
        </svg>
      </div>
      <h3 id="day-full-title">{dayNotice.title}</h3>
      <p id="day-full-message">{dayNotice.message}</p>
      <footer>
        {dayNotice.canBook
          ? <><button className="cm-secondary-btn" disabled={approvingDay} onClick={() => void closeDayNotice(false)}>Cancel</button>
            <button className="cm-primary" disabled={approvingDay} onClick={() => void closeDayNotice(true)}>{approvingDay ? 'Approving...' : 'Book anyway'}</button></>
          : <button className="cm-primary" autoFocus onClick={() => void closeDayNotice(false)}>OK</button>}
      </footer>
    </dialog>}
  </dialog>;
}
