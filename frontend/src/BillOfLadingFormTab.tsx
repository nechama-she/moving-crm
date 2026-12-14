import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { API_BASE } from './apiConfig';
import { authHeaders, useAuth } from './AuthContext';
import './BillOfLadingFormTab.css';

type Source = { key: string; label: string; numbered: boolean };
type FormField = {
  id: string; page: number; source: string; signature_number: number | null;
  left: number; top: number; width: number; height: number; mandatory: boolean; found_label: string;
};
type Place = Pick<FormField, 'left' | 'top' | 'width' | 'height'>;
type FormState = {
  form: ({ file_name: string; uploaded_at: string; size: number } & FormSettings) | null;
  pages: { page: number; read_by: 'text' | 'ocr' | 'unread' }[];
  fields: FormField[];
  sources: Source[];
};
// As on every company document: its name, the paperwork it goes with, the moves it is for, and whether it is included.
export type FormSettings = { title: string; used_in: string; move_type: string; enabled: boolean };
type Drag = { id: string; mode: 'move' | 'resize'; x: number; y: number; start: FormField; rect: DOMRect; change?: Partial<FormField> };
type Draw = { page: number; x: number; y: number; rect: DOMRect; place: Place };

// A field placed with a click, before it is resized; and the smallest a field can be made (shares of the page).
const CLICK_SIZE = { width: 0.22, height: 0.02 };
const MIN_SIZE = 0.01;

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));
const percent = (place: Place) => ({ left: `${place.left * 100}%`, top: `${place.top * 100}%`, width: `${place.width * 100}%`, height: `${place.height * 100}%` });

// The widest a page is shown; the CSS keeps .bol-form-page to the same.
const MAX_PAGE_WIDTH = 900;

/** The uploaded PDF's pages, drawn to fit the width, with what overlay gives for each page (by its index) laid over it.
 * The PDF is read once; when the space gets wider or narrower the pages are drawn again, sharp at the new size. */
function FormPages({ url, overlay }: { url: string; overlay: (page: number) => ReactNode }) {
  const container = useRef<HTMLDivElement>(null);
  const [pdf, setPdf] = useState<import('pdfjs-dist').PDFDocumentProxy>();
  const [width, setWidth] = useState(0);
  const [pages, setPages] = useState<HTMLCanvasElement[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setWidth(Math.min(Math.round(element.clientWidth), MAX_PAGE_WIDTH)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    let cancelled = false;
    let task: { destroy: () => Promise<void> } | null = null;
    setPdf(undefined); setPages([]); setError('');
    (async () => {
      const pdfjs = await import('pdfjs-dist');
      const worker = await import('pdfjs-dist/build/pdf.worker.min.mjs?url');
      pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
      const loading = pdfjs.getDocument(url);
      task = loading;
      const loaded = await loading.promise;
      if (!cancelled) setPdf(loaded);
    })().catch(reason => { if (!cancelled) setError((reason as Error).message || 'Could not show the PDF.'); });
    return () => { cancelled = true; void task?.destroy(); };
  }, [url]);
  useEffect(() => {
    if (!pdf || !width) return;
    let cancelled = false;
    // Drawn again after the size settles, not on every step of a window being resized.
    const timer = window.setTimeout(() => void (async () => {
      const drawn: HTMLCanvasElement[] = [];
      for (let number = 1; number <= pdf.numPages; number += 1) {
        const page = await pdf.getPage(number);
        const viewport = page.getViewport({ scale: width / page.getViewport({ scale: 1 }).width });
        const ratio = window.devicePixelRatio || 1;
        const canvas = document.createElement('canvas');
        canvas.width = Math.floor(viewport.width * ratio);
        canvas.height = Math.floor(viewport.height * ratio);
        await page.render({ canvasContext: canvas.getContext('2d')!, viewport, transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0] }).promise;
        if (cancelled) return;
        drawn.push(canvas);
      }
      setPages(drawn);
    })().catch(reason => { if (!cancelled) setError((reason as Error).message || 'Could not show the PDF.'); }), 150);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [pdf, width]);
  return <div ref={container} role="document" aria-label="Bill of Lading form">
    {error && <p role="alert">Could not show the PDF. ({error})</p>}
    {!error && !pages.length && <p role="status">Loading PDF...</p>}
    {pages.map((canvas, index) => <div key={index} className="bol-form-page">
      <div ref={holder => { if (holder && holder.firstChild !== canvas) holder.replaceChildren(canvas); }} />
      {overlay(index)}
    </div>)}
  </div>;
}

/** Settings: the company's own Bill of Lading PDF, as it looks, with the fields filled from the move placed on it. */
/** shown: whether the page shows the form now. Kept while hidden so the list can name it (onSummary: its settings, null
 * when none is uploaded, undefined while loading); its PDF is loaded only once it is first shown. */
export default function BillOfLadingFormTab({ companyId, shown, uses, onSummary }: {
  companyId: string; shown: boolean; uses: Record<string, string>; onSummary: (settings: FormSettings | null | undefined) => void;
}) {
  const { token } = useAuth();
  const [state, setState] = useState<FormState>();
  const [pdfUrl, setPdfUrl] = useState('');
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [adding, setAdding] = useState(false);
  const [newSource, setNewSource] = useState('customer_name');
  const [newNumber, setNewNumber] = useState(1);
  const [drawing, setDrawing] = useState<Draw>();
  const fileInput = useRef<HTMLInputElement>(null);
  const drag = useRef<Drag>();
  const base = `${API_BASE}/api/companies/${companyId}/bill-of-lading-form`;

  async function api(url: string, method = 'GET', body?: unknown, signal?: AbortSignal) {
    const response = await fetch(url, { method, headers: { ...authHeaders(token), 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body), signal });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Could not save or load the Bill of Lading form.');
    return data;
  }
  function setFields(update: (fields: FormField[]) => FormField[]) {
    setState(current => current && { ...current, fields: update(current.fields) });
  }

  useEffect(() => {
    if (!companyId) return;
    const controller = new AbortController();
    setState(undefined); setSelected(''); setAdding(false); setMessage('');
    api(base, 'GET', undefined, controller.signal).then(setState).catch(e => { if (!controller.signal.aborted) setMessage(e.message); });
    return () => controller.abort();
  }, [companyId, token]);
  const form = state?.form;
  useEffect(() => {
    onSummary(state === undefined ? undefined : form && { title: form.title, used_in: form.used_in, move_type: form.move_type, enabled: form.enabled });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state === undefined, form?.title, form?.used_in, form?.move_type, form?.enabled]);
  const [title, setTitle] = useState('');
  useEffect(() => setTitle(form?.title || ''), [form?.title]);
  // The PDF, loaded once the form is first shown, and again when another one is uploaded.
  const [opened, setOpened] = useState(shown);
  useEffect(() => { if (shown) setOpened(true); }, [shown]);
  const uploadedAt = state?.form?.uploaded_at;
  useEffect(() => {
    setPdfUrl('');
    if (!uploadedAt || !opened) return;
    const controller = new AbortController();
    let url = '';
    fetch(`${base}/pdf`, { headers: authHeaders(token), signal: controller.signal })
      .then(response => { if (!response.ok) throw new Error('Could not load the form PDF.'); return response.blob(); })
      .then(blob => { url = URL.createObjectURL(blob); setPdfUrl(url); })
      .catch(e => { if (!controller.signal.aborted) setMessage(e.message); });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [uploadedAt, base, token, opened]);
  useEffect(() => {
    if (!adding) return;
    const cancel = (event: KeyboardEvent) => { if (event.key === 'Escape') { setAdding(false); setDrawing(undefined); } };
    window.addEventListener('keydown', cancel);
    return () => window.removeEventListener('keydown', cancel);
  }, [adding]);

  async function saveSettings(change: Partial<FormSettings>) {
    if (!state?.form) return;
    const before = state.form;
    setState(current => current?.form ? { ...current, form: { ...current.form, ...change } } : current);
    try {
      const saved = await api(base, 'PATCH', change);
      setState(current => current?.form ? { ...current, form: { ...current.form, ...saved } } : current);
    } catch (e) {
      setState(current => current?.form ? { ...current, form: { ...current.form, ...before } } : current);
      setTitle(before.title);
      setMessage((e as Error).message);
    }
  }
  function saveTitle() {
    const value = title.trim();
    if (!state?.form || value === state.form.title) return;
    if (!value) { setTitle(state.form.title); setMessage('Give the form a name.'); return; }
    void saveSettings({ title: value });
  }

  async function upload(file: File) {
    if (state?.form && !window.confirm('Replace the form with this PDF? The fields on the current form are removed, and the fields are found again on the new one.')) {
      if (fileInput.current) fileInput.current.value = '';
      return;
    }
    setBusy(true); setSelected(''); setAdding(false); setMessage('Reading the form. This can take a few seconds...');
    try {
      const body = new FormData();
      body.append('file', file);
      const response = await fetch(base, { method: 'PUT', headers: authHeaders(token), body });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Could not upload the PDF.');
      setState(data);
      setMessage(data.fields.length
        ? `Found ${data.fields.length} fields. Check each one: drag a field to move it, drag its corner to resize it.`
        : 'No fields were found on this form. Add them with Place on form.');
    } catch (e) { setMessage((e as Error).message); }
    finally { setBusy(false); if (fileInput.current) fileInput.current.value = ''; }
  }

  /** Saves what changed on one field; on failure, puts back what it was. */
  async function save(id: string, change: Partial<FormField>, before: FormField) {
    setFields(fields => fields.map(field => field.id === id ? { ...field, ...change } : field));
    try {
      await api(`${base}/fields/${id}`, 'PATCH', change);
    } catch (e) {
      const restore = Object.fromEntries(Object.keys(change).map(key => [key, before[key as keyof FormField]]));
      setFields(fields => fields.map(field => field.id === id ? { ...field, ...restore } : field));
      setMessage((e as Error).message);
    }
  }
  async function remove(field: FormField) {
    setFields(fields => fields.filter(row => row.id !== field.id)); setSelected('');
    try { await api(`${base}/fields/${field.id}`, 'DELETE'); }
    catch (e) { setFields(fields => [...fields, field]); setMessage((e as Error).message); }
  }
  async function add(page: number, place: Place) {
    const source = state?.sources.find(row => row.key === newSource);
    if (!source) return;
    setAdding(false);
    try {
      const saved = await api(`${base}/fields`, 'POST', { page, source: source.key, signature_number: source.numbered ? newNumber : null, mandatory: false, ...place });
      setFields(fields => [...fields, saved]); setSelected(saved.id); setMessage('');
    } catch (e) { setMessage((e as Error).message); }
  }

  // Moving and resizing a field, and drawing a new one, on the page it is on.
  function startDrag(event: ReactPointerEvent<HTMLElement>, field: FormField, mode: Drag['mode']) {
    if (adding || event.button !== 0) return;
    event.stopPropagation(); event.preventDefault();
    const overlay = event.currentTarget.closest('.bol-form-overlay');
    if (!overlay) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    setSelected(field.id);
    drag.current = { id: field.id, mode, x: event.clientX, y: event.clientY, start: field, rect: overlay.getBoundingClientRect() };
  }
  function startDraw(event: ReactPointerEvent<HTMLElement>, page: number) {
    if (!adding || event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const rect = event.currentTarget.getBoundingClientRect();
    const x = (event.clientX - rect.left) / rect.width, y = (event.clientY - rect.top) / rect.height;
    setDrawing({ page, x, y, rect, place: { left: x, top: y, width: 0, height: 0 } });
  }
  function pointerMove(event: ReactPointerEvent<HTMLElement>) {
    const current = drag.current;
    if (current) {
      if (!current.change && Math.abs(event.clientX - current.x) + Math.abs(event.clientY - current.y) < 3) return;
      const dx = (event.clientX - current.x) / current.rect.width, dy = (event.clientY - current.y) / current.rect.height;
      const { left, top, width, height } = current.start;
      current.change = current.mode === 'move'
        ? { left: clamp(left + dx, 0, 1 - width), top: clamp(top + dy, 0, 1 - height) }
        : { width: clamp(width + dx, MIN_SIZE, 1 - left), height: clamp(height + dy, MIN_SIZE, 1 - top) };
      const change = current.change;
      setFields(fields => fields.map(field => field.id === current.id ? { ...field, ...change } : field));
    } else if (drawing) {
      const x = clamp((event.clientX - drawing.rect.left) / drawing.rect.width, 0, 1);
      const y = clamp((event.clientY - drawing.rect.top) / drawing.rect.height, 0, 1);
      setDrawing({ ...drawing, place: { left: Math.min(x, drawing.x), top: Math.min(y, drawing.y), width: Math.abs(x - drawing.x), height: Math.abs(y - drawing.y) } });
    }
  }
  function pointerUp() {
    const current = drag.current;
    drag.current = undefined;
    if (current?.change) void save(current.id, current.change, current.start);
    if (drawing) {
      setDrawing(undefined);
      const { place } = drawing;
      // A click (or a tiny drag) places a field of the usual size there.
      void add(drawing.page, place.width >= MIN_SIZE && place.height >= MIN_SIZE ? place : {
        left: clamp(drawing.x, 0, 1 - CLICK_SIZE.width), top: clamp(drawing.y, 0, 1 - CLICK_SIZE.height), ...CLICK_SIZE,
      });
    }
  }
  function pointerCancel() {
    const current = drag.current;
    drag.current = undefined;
    if (current?.change) setFields(fields => fields.map(field => field.id === current.id ? current.start : field));
    setDrawing(undefined);
  }

  const sources = state?.sources || [];
  const sourceOf = (key: string) => sources.find(source => source.key === key);
  const name = (field: Pick<FormField, 'source' | 'signature_number'>) => `${sourceOf(field.source)?.label || field.source}${field.signature_number ? ` ${field.signature_number}` : ''}`;
  const signatures = Math.max(0, ...(state?.fields || []).filter(field => field.source === 'signature').map(field => field.signature_number || 0));
  const numbers = (key: string) => Array.from({ length: key === 'signature' ? signatures + 1 : Math.max(signatures, 1) }, (_, index) => index + 1);
  const field = state?.fields.find(row => row.id === selected);
  function select(id: string) {
    setSelected(id);
    document.getElementById(`bol-form-field-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function overlay(page: number) {
    if (!state) return null;
    return <div className={`bol-form-overlay${adding ? ' is-adding' : ''}`} onPointerDown={event => startDraw(event, page)}
      onPointerMove={pointerMove} onPointerUp={pointerUp} onPointerCancel={pointerCancel}>
      {state.fields.filter(row => row.page === page).map(row => <div key={row.id} id={`bol-form-field-${row.id}`} role="button" tabIndex={0}
        className={`bol-form-field${row.source.startsWith('signature') ? ' is-signature' : ''}${row.id === selected ? ' is-selected' : ''}`}
        style={percent(row)} aria-pressed={row.id === selected} aria-label={`${name(row)}${row.mandatory ? ', mandatory' : ''}`}
        onPointerDown={event => startDrag(event, row, 'move')}
        onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelected(row.id); } }}>
        <span className="bol-form-field-name">{name(row)}{row.mandatory && <b aria-hidden="true">*</b>}</span>
        <span className="bol-form-resize" aria-hidden="true" onPointerDown={event => startDrag(event, row, 'resize')} />
      </div>)}
      {drawing?.page === page && <div className="bol-form-field is-drawing" style={percent(drawing.place)} />}
    </div>;
  }

  const input = <input ref={fileInput} type="file" accept="application/pdf,.pdf" hidden onChange={event => { const file = event.target.files?.[0]; if (file) void upload(file); }} />;
  if (!state) return <section className="bol-form" aria-label="Bill of Lading form"><p role="status">{message || 'Loading...'}</p></section>;
  if (!state.form) return <section className="bol-form" aria-label="Bill of Lading form">
    <div className="bol-form-empty">
      <h2>Your Bill of Lading</h2>
      <p>Upload the Bill of Lading PDF your company uses today. A scan of the printed paper works too. It stays exactly as it looks:
        we find the spots we fill in (customer name, pickup address, order number, dates, totals and signatures) and mark them for you to check.</p>
      <button type="button" disabled={busy || !companyId} onClick={() => fileInput.current?.click()}>{busy ? 'Reading the form...' : 'Upload PDF'}</button>
      {input}
    </div>
    <p role="status">{message}</p>
  </section>;

  const unread = state.pages.filter(page => page.read_by === 'unread').map(page => page.page + 1);
  const scanned = state.pages.filter(page => page.read_by === 'ocr').map(page => page.page + 1);
  const pages = (list: number[]) => `${list.length > 1 ? 'Pages' : 'Page'} ${list.join(', ')}`;
  return <section className="bol-form" aria-label="Bill of Lading form">
    <div className="bol-form-header">
      <div><strong>{state.form.file_name}</strong><small>Uploaded {new Date(state.form.uploaded_at).toLocaleString()}</small></div>
      <button type="button" disabled={busy} onClick={() => fileInput.current?.click()}>{busy ? 'Reading the form...' : 'Replace PDF'}</button>
      {input}
    </div>
    <label>Document name<input value={title} maxLength={200} onChange={event => setTitle(event.target.value)} onBlur={saveTitle}
      onKeyDown={event => { if (event.key === 'Enter') saveTitle(); }} /></label>
    <div className="company-documents-options"><label>Used in<select value={state.form.used_in} onChange={event => void saveSettings({ used_in: event.target.value })}>
      {Object.entries(uses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>Include for<select value={state.form.move_type} onChange={event => void saveSettings({ move_type: event.target.value })}><option>Long Distance</option><option>Local</option><option value="All">All moves</option></select></label>
      <label><input type="checkbox" checked={state.form.enabled} onChange={event => void saveSettings({ enabled: event.target.checked })} /> Include in {uses[state.form.used_in]?.toLowerCase() || 'estimate'}</label></div>
    {unread.length > 0 && <p role="alert">{pages(unread)} could not be read. Place the fields there by hand.</p>}
    {scanned.length > 0 && <p className="bol-form-note">{pages(scanned)} {scanned.length > 1 ? 'are scans' : 'is a scan'}: check {scanned.length > 1 ? 'their' : 'its'} fields closely.</p>}
    <p role="status">{message}</p>
    <div className="bol-form-layout">
      <div className={`bol-form-pages${adding ? ' is-adding' : ''}`}>
        {pdfUrl ? <FormPages url={pdfUrl} overlay={overlay} /> : <p role="status">Loading PDF...</p>}
      </div>
      <aside className="bol-form-panel">
        <section aria-label="Add field">
          <h3>Add field</h3>
          <label>Filled with<select value={newSource} onChange={event => { setNewSource(event.target.value); setNewNumber(event.target.value === 'signature' ? signatures + 1 : 1); }}>
            {sources.map(source => <option key={source.key} value={source.key}>{source.label}</option>)}
          </select></label>
          {sourceOf(newSource)?.numbered && <label>Signature<select value={newNumber} onChange={event => setNewNumber(Number(event.target.value))}>
            {numbers(newSource).map(number => <option key={number} value={number}>{number}</option>)}
          </select></label>}
          {adding
            ? <><p className="bol-form-hint">Click on the form where the field goes, or drag to draw it.</p><button type="button" onClick={() => setAdding(false)}>Cancel</button></>
            : <button type="button" onClick={() => { setAdding(true); setSelected(''); }}>Place on form</button>}
        </section>
        {field && <section aria-label="Selected field" className="bol-form-selected">
          <h3>{name(field)}</h3>
          {field.found_label && <p className="bol-form-note">Found next to "{field.found_label}"</p>}
          <label>Filled with<select value={field.source} onChange={event => {
            const numbered = sourceOf(event.target.value)?.numbered;
            void save(field.id, { source: event.target.value, signature_number: numbered ? field.signature_number || 1 : null }, field);
          }}>{sources.map(source => <option key={source.key} value={source.key}>{source.label}</option>)}</select></label>
          {sourceOf(field.source)?.numbered && <label>Signature<select value={field.signature_number || 1} onChange={event => void save(field.id, { signature_number: Number(event.target.value) }, field)}>
            {numbers(field.source).map(number => <option key={number} value={number}>{number}</option>)}
          </select></label>}
          <label className="bol-form-check"><input type="checkbox" checked={field.mandatory} onChange={event => void save(field.id, { mandatory: event.target.checked }, field)} /> Mandatory</label>
          <button type="button" onClick={() => void remove(field)}>Remove field</button>
        </section>}
        <section aria-label="Fields on the form">
          <h3>Fields on the form ({state.fields.length})</h3>
          {state.pages.map(page => {
            const rows = state.fields.filter(row => row.page === page.page).sort((a, b) => a.top - b.top || a.left - b.left);
            return rows.length > 0 && <div key={page.page}>
              {state.pages.length > 1 && <h4>Page {page.page + 1}</h4>}
              <ul>{rows.map(row => <li key={row.id}><button type="button" aria-current={row.id === selected ? 'true' : undefined} onClick={() => select(row.id)}>
                <span>{name(row)}</span>{row.mandatory && <small>Mandatory</small>}
              </button></li>)}</ul>
            </div>;
          })}
          {!state.fields.length && <p>No fields yet.</p>}
        </section>
      </aside>
    </div>
  </section>;
}
