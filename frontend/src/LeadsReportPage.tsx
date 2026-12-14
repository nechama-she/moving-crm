import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";
import ReportControls from "./ReportControls";
import { period } from "./reportPeriods";
import "./ReportsPage.css";
import "./LeadsReportPage.css";

type Option = { id: string; name: string };
type Row = {
  id: string; created_at: string; customer: string; company: string; source: string; referral_source: string; rep: string;
  status: string; sold: boolean; move_type: string; move_date: string; pickup: string; delivery: string; value: number;
};
type Report = {
  totals: { leads: number; sold: number; booking_percentage: number | null; value: number; sold_value: number };
  rows: Row[]; offset: number; page_size: number;
};

const usd = (value: number) => value.toLocaleString("en-US", { style: "currency", currency: "USD" });
const shortDate = (value: string) => value ? new Date(value.length === 10 ? `${value}T12:00:00` : value)
  .toLocaleDateString("en-US", { timeZone: "America/New_York" }) : "";
// The table's columns: the key the server sorts by, and the heading.
const COLUMNS: [string, string][] = [
  ["created", "Created"], ["customer", "Customer"], ["company", "Company"], ["source", "Source"], ["referral_source", "Referral source"],
  ["rep", "Rep"], ["status", "Status"], ["", "Sold"], ["move_type", "Move type"], ["pickup", "Pickup"], ["delivery", "Delivery"],
  ["move_date", "Move date"], ["", "Value"],
];

/** A filter offering several values: none checked means all of them. */
function MultiFilter({ label, options, chosen, onChange }: { label: string; options: Option[]; chosen: string[]; onChange: (values: string[]) => void }) {
  const box = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const close = (event: PointerEvent) => { if (box.current?.open && !box.current.contains(event.target as Node)) box.current.open = false; };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, []);
  const summary = !chosen.length ? "All" : chosen.length === 1 ? options.find(option => option.id === chosen[0])?.name || "1 chosen" : `${chosen.length} chosen`;
  return <details ref={box} className="leads-report-filter">
    <summary><span>{label}</span><strong>{summary}</strong></summary>
    <div className="leads-report-filter-menu">
      <button type="button" className="slds-button" disabled={!chosen.length} onClick={() => onChange([])}>All</button>
      {options.map(option => <label key={option.id}><input type="checkbox" checked={chosen.includes(option.id)}
        onChange={() => onChange(chosen.includes(option.id) ? chosen.filter(id => id !== option.id) : [...chosen, option.id])} />{option.name}</label>)}
    </div>
  </details>;
}

/** Reports > Leads: every lead created in the range, one row each, filtered and sorted, with the totals of what is filtered. */
export default function LeadsReportPage() {
  const { token } = useAuth();
  const [range, setRange] = useState(() => period("This Month"));
  const [companies, setCompanies] = useState<string[]>([]);
  const [sources, setSources] = useState<string[]>([]);
  const [sold, setSold] = useState("");
  const [sort, setSort] = useState({ key: "created", direction: "desc" as "asc" | "desc" });
  const [offset, setOffset] = useState(0);
  const [options, setOptions] = useState<{ companies: Option[]; sources: Option[] }>({ companies: [], sources: [] });
  const [report, setReport] = useState<Report>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_BASE}/api/stats/leads-report/options`, { headers: authHeaders(token), signal: controller.signal })
      .then(response => response.ok ? response.json() : null).then(data => { if (data) setOptions(data); }).catch(() => undefined);
    return () => controller.abort();
  }, [token]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError("");
    const params = new URLSearchParams({ start: range.start, end: range.end, sort: sort.key, direction: sort.direction, offset: String(offset) });
    companies.forEach(id => params.append("company_ids", id));
    sources.forEach(source => params.append("sources", source));
    if (sold) params.set("sold", sold);
    fetch(`${API_BASE}/api/stats/leads-report?${params}`, { headers: authHeaders(token), signal: controller.signal })
      .then(async response => {
        const data = await response.json().catch(() => null);
        if (!response.ok || !data) throw new Error(response.status === 503 || response.status === 504
          ? "The report took too long. Try a shorter date range." : typeof data?.detail === "string" ? data.detail : "Could not load the report.");
        return data as Report;
      })
      .then(setReport)
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Could not load the report."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [token, range, companies, sources, sold, sort, offset, attempt]);

  // A new filter or sort starts again from the first page.
  const filter = <T,>(set: (value: T) => void) => (value: T) => { set(value); setOffset(0); };
  const totals = report?.totals;
  const pageSize = report?.page_size || 50;
  return <main className="reports-page leads-report">
    <header><div className="reports-eyebrow">Reports</div><h1>Leads</h1><p>Every lead created in the range. Filter and sort to see what sold, by company, source and more.</p></header>
    <div className="leads-report-filters">
      <MultiFilter label="Company" options={options.companies} chosen={companies} onChange={filter(setCompanies)} />
      <MultiFilter label="Source" options={options.sources} chosen={sources} onChange={filter(setSources)} />
      <label className="leads-report-select"><span>Sold</span><select value={sold} onChange={event => filter(setSold)(event.target.value)}>
        <option value="">All</option><option value="yes">Sold</option><option value="no">Not sold</option></select></label>
      <ReportControls datesOnly range={range} companies={[]} reps={[]} options={{ companies: [], reps: [] }} onApply={next => filter(setRange)(next)} />
    </div>
    {error && <div className="reports-error" role="alert">{error}<button className="slds-button" type="button" onClick={() => setAttempt(attempt + 1)}>Try again</button></div>}
    <section className="reports-metrics" aria-label="Totals">
      <article><span>Leads</span><strong>{totals ? totals.leads.toLocaleString() : "—"}</strong><small>Created in the range</small></article>
      <article><span>Sold</span><strong>{totals ? totals.sold.toLocaleString() : "—"}</strong><small>Booked, scheduled or completed</small></article>
      <article><span>Booking percentage</span><strong>{totals?.booking_percentage == null ? "—" : `${totals.booking_percentage}%`}</strong><small>Sold out of the leads</small></article>
      <article><span>Sold value</span><strong>{totals ? usd(totals.sold_value) : "—"}</strong><small>{totals ? `${usd(totals.value)} for all the leads` : ""}</small></article>
    </section>
    <section className="reports-results">
      <div className="reports-table" aria-busy={loading}><table><thead><tr>{COLUMNS.map(([key, title]) => <th key={title} aria-sort={sort.key === key ? (sort.direction === "asc" ? "ascending" : "descending") : undefined}>
        {key ? <button type="button" className="leads-report-sort" onClick={() => { setSort(sort.key === key ? { key, direction: sort.direction === "asc" ? "desc" : "asc" } : { key, direction: key === "created" ? "desc" : "asc" }); setOffset(0); }}>
          {title}{sort.key === key && <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d={sort.direction === "asc" ? "M5 2 9 8H1z" : "M5 8 1 2h8z"} fill="currentColor" /></svg>}
        </button> : title}</th>)}</tr></thead><tbody>
        {report?.rows.map(row => <tr key={row.id}>
          <td>{shortDate(row.created_at)}</td>
          <td><Link to={`/leads/${row.id}`} target="_blank" rel="noopener noreferrer">{row.customer || "Open lead"}</Link></td>
          <td>{row.company}</td><td>{row.source}</td><td>{row.referral_source}</td><td>{row.rep}</td><td>{row.status}</td>
          <td><span className={`reports-badge ${row.sold ? "booked" : ""}`}>{row.sold ? "Sold" : "No"}</span></td>
          <td>{row.move_type}</td><td>{row.pickup}</td><td>{row.delivery}</td><td>{shortDate(row.move_date)}</td>
          <td className="leads-report-money">{row.value ? usd(row.value) : ""}</td>
        </tr>)}
        {report && !report.rows.length && <tr><td colSpan={COLUMNS.length} className="reports-empty">No leads match this range and these filters.</td></tr>}
        {!report && loading && <tr><td colSpan={COLUMNS.length} className="reports-empty" role="status">Loading leads...</td></tr>}
      </tbody></table></div>
      <footer>
        <span>{totals ? `${totals.leads.toLocaleString()} leads${totals.leads ? ` - Page ${Math.floor(offset / pageSize) + 1} of ${Math.ceil(totals.leads / pageSize)}` : ""}` : ""}{loading && report ? " - Loading..." : ""}</span>
        <button className="slds-button" type="button" disabled={loading || offset === 0} onClick={() => setOffset(Math.max(0, offset - pageSize))}>Previous</button>
        <button className="slds-button" type="button" disabled={loading || !totals || offset + pageSize >= totals.leads} onClick={() => setOffset(offset + pageSize)}>Next</button>
      </footer>
    </section>
  </main>;
}
