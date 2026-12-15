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
  id: string; created_at: string; customer: string; company: string; referral_source: string; rep: string;
  status: string; priority: string; move_type: string; move_date: string; pickup: string; delivery: string; value: number;
};
type Report = {
  totals: { leads: number; sold: number; booking_percentage: number | null; value: number; sold_value: number; average_job: number | null };
  rows: Row[]; offset: number; page_size: number;
  // What each filter offers: the values of the leads the other filters' picks keep.
  options: Options;
};
type Options = { companies: Option[]; reps: Option[]; referral_sources: Option[]; statuses: Option[]; priorities: Option[] };

const usd = (value: number) => value.toLocaleString("en-US", { style: "currency", currency: "USD" });
const shortDate = (value: string) => value ? new Date(value.length === 10 ? `${value}T12:00:00` : value)
  .toLocaleDateString("en-US", { timeZone: "America/New_York" }) : "";
// The table's columns: the key the server sorts by, and the heading.
const COLUMNS: [string, string][] = [
  ["created", "Created"], ["customer", "Customer"], ["company", "Company"], ["referral_source", "Referral source"],
  ["rep", "Rep"], ["status", "Status"], ["priority", "Priority"], ["move_type", "Move type"], ["pickup", "Pickup"], ["delivery", "Delivery"],
  ["move_date", "Move date"], ["value", "Value"],
];

/** A filter offering several values: none checked means all of them. A checked value stays listed (names: every value's
 * name seen) when the other filters' picks leave no lead with it, so it can be unchecked. */
function MultiFilter({ label, options: offered, names, chosen, onChange }: { label: string; options: Option[]; names: Record<string, string>; chosen: string[]; onChange: (values: string[]) => void }) {
  const options = [...offered, ...chosen.filter(id => !offered.some(option => option.id === id)).map(id => ({ id, name: names[id] ?? id }))];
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
  const { token, user } = useAuth();
  // A sales rep sees only their own leads: no Rep filter.
  const isRep = user?.role === "sales_rep";
  const [range, setRange] = useState(() => period("This Month"));
  const [companies, setCompanies] = useState<string[]>([]);
  const [reps, setReps] = useState<string[]>([]);
  const [referralSources, setReferralSources] = useState<string[]>([]);
  const [statuses, setStatuses] = useState<string[]>([]);
  const [priorities, setPriorities] = useState<string[]>([]);
  const [sort, setSort] = useState({ key: "created", direction: "desc" as "asc" | "desc" });
  const [options, setOptions] = useState<Options>({ companies: [], reps: [], referral_sources: [], statuses: [], priorities: [] });
  // Every value's name seen, per filter (the filters' ids can repeat, as No company and No rep).
  const [names, setNames] = useState<Record<keyof Options, Record<string, string>>>({ companies: {}, reps: {}, referral_sources: {}, statuses: {}, priorities: {} });
  const [report, setReport] = useState<Report>();
  // The rows loaded so far: the first page, then the next ones as the table is scrolled to its end.
  const [rows, setRows] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const tableBox = useRef<HTMLDivElement>(null);
  const tableEnd = useRef<HTMLTableRowElement>(null);
  // Counts the filter changes: a page asked for before the last one is dropped when it comes.
  const generation = useRef(0);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [downloading, setDownloading] = useState(false);

  // The filters and order, as the report and its Excel file are asked for them.
  const filterParams = () => {
    const params = new URLSearchParams({ start: range.start, end: range.end, sort: sort.key, direction: sort.direction });
    companies.forEach(id => params.append("company_ids", id));
    reps.forEach(id => params.append("rep_ids", id));
    referralSources.forEach(value => params.append("referral_sources", value));
    statuses.forEach(value => params.append("statuses", value));
    priorities.forEach(value => params.append("priorities", value));
    return params;
  };
  async function download() {
    setDownloading(true); setError("");
    try {
      const response = await fetch(`${API_BASE}/api/stats/leads-report.xlsx?${filterParams()}`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error(response.status === 503 || response.status === 504 ? "The file took too long. Try a shorter date range." : "Could not make the Excel file.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `leads-${range.start}-to-${range.end}.xlsx`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not make the Excel file."); }
    finally { setDownloading(false); }
  }
  async function loadPage(offset: number, signal?: AbortSignal) {
    const params = filterParams();
    params.set("offset", String(offset));
    const response = await fetch(`${API_BASE}/api/stats/leads-report?${params}`, { headers: authHeaders(token), signal });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) throw new Error(response.status === 503 || response.status === 504
      ? "The report took too long. Try a shorter date range." : typeof data?.detail === "string" ? data.detail : "Could not load the report.");
    return data as Report;
  }
  async function loadMore() {
    // After a failed load it waits for Try again, never retrying on its own.
    if (loading || loadingMore || error || !report || rows.length >= report.totals.leads) return;
    const current = generation.current;
    setLoadingMore(true);
    try {
      const page = await loadPage(rows.length);
      if (current !== generation.current) return;
      setRows(previous => { const seen = new Set(previous.map(row => row.id)); return [...previous, ...page.rows.filter(row => !seen.has(row.id))]; });
    } catch (reason) { if (current === generation.current) setError(reason instanceof Error ? reason.message : "Could not load more leads."); }
    finally { if (current === generation.current) setLoadingMore(false); }
  }
  // The next page once the table is scrolled near its last row.
  useEffect(() => {
    const end = tableEnd.current;
    if (!end) return;
    const observer = new IntersectionObserver(entries => { if (entries.some(entry => entry.isIntersecting)) void loadMore(); },
      { root: tableBox.current, rootMargin: "300px" });
    observer.observe(end);
    return () => observer.disconnect();
  });
  useEffect(() => {
    const controller = new AbortController();
    generation.current += 1;
    setLoading(true); setLoadingMore(false); setError("");
    tableBox.current?.scrollTo({ top: 0 });
    loadPage(0, controller.signal)
      .then(data => {
        setReport(data); setRows(data.rows); setOptions(data.options);
        setNames(previous => Object.fromEntries((Object.keys(previous) as (keyof Options)[]).map(field =>
          [field, { ...previous[field], ...Object.fromEntries((data.options[field] ?? []).map(option => [option.id, option.name])) }])) as typeof previous);
      })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Could not load the report."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
    // loadPage reads only the filters listed here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, range, companies, reps, referralSources, statuses, priorities, sort, attempt]);

  const totals = report?.totals;
  return <main className="reports-page leads-report">
    <header><div className="reports-eyebrow">Reports</div><h1>Leads</h1><p>{isRep ? "Your leads created in the range. Filter and sort to see what sold, by company, referral source, status and priority." : "Every lead created in the range. Filter and sort to see what sold, by company, rep, referral source, status and priority."}</p></header>
    <div className="leads-report-filters">
      <MultiFilter label="Company" options={options.companies} names={names.companies} chosen={companies} onChange={setCompanies} />
      {!isRep && <MultiFilter label="Rep" options={options.reps} names={names.reps} chosen={reps} onChange={setReps} />}
      <MultiFilter label="Referral source" options={options.referral_sources} names={names.referral_sources} chosen={referralSources} onChange={setReferralSources} />
      <MultiFilter label="Status" options={options.statuses} names={names.statuses} chosen={statuses} onChange={setStatuses} />
      <MultiFilter label="Priority" options={options.priorities} names={names.priorities} chosen={priorities} onChange={setPriorities} />
      <div className="leads-report-actions">
        <ReportControls datesOnly range={range} companies={[]} reps={[]} options={{ companies: [], reps: [] }} onApply={next => setRange(next)} />
        <button type="button" className="slds-button leads-report-download" disabled={downloading || !report?.totals.leads} onClick={() => void download()}
          title={downloading ? "Preparing the Excel file..." : "Download Excel"} aria-label={downloading ? "Preparing the Excel file" : "Download Excel"}>
          <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><clipPath id="leads-report-excel-sheet"><rect x="6" y="2" width="16.5" height="20" rx="2" /></clipPath><g clipPath="url(#leads-report-excel-sheet)"><rect x="6" y="2" width="16.5" height="5" fill="#33c481" /><rect x="6" y="7" width="16.5" height="5" fill="#21a366" /><rect x="6" y="12" width="16.5" height="5" fill="#107c41" /><rect x="6" y="17" width="16.5" height="5" fill="#185c37" /><rect x="14.25" y="2" width="8.25" height="10" fill="#fff" fillOpacity="0.12" /></g><rect x="1.5" y="6.5" width="11" height="11" rx="1.6" fill="#107c41" /><text x="7" y="15.4" textAnchor="middle" fontSize="9.5" fontWeight="700" fontFamily="Arial, Helvetica, sans-serif" fill="#fff">X</text></svg>
        </button>
      </div>
    </div>
    {error && <div className="reports-error" role="alert">{error}<button className="slds-button" type="button" onClick={() => setAttempt(attempt + 1)}>Try again</button></div>}
    <section className="reports-metrics" aria-label="Totals">
      <article><span>Leads</span><strong>{totals ? totals.leads.toLocaleString() : "—"}</strong><small>Created in the range</small></article>
      <article><span>Sold</span><strong>{totals ? totals.sold.toLocaleString() : "—"}</strong><small>Booked, scheduled or completed</small></article>
      <article><span>Booking percentage</span><strong>{totals?.booking_percentage == null ? "—" : `${totals.booking_percentage}%`}</strong><small>Sold out of the leads</small></article>
      <article><span>Sold value</span><strong>{totals ? usd(totals.sold_value) : "—"}</strong><small>{totals ? `${usd(totals.value)} for all the leads` : ""}</small></article>
      <article><span>Average job</span><strong>{totals?.average_job == null ? "—" : usd(totals.average_job)}</strong><small>Sold value per sold lead</small></article>
    </section>
    <section className="reports-results">
      <div className="reports-table" ref={tableBox} aria-busy={loading || loadingMore}><table><thead><tr>{COLUMNS.map(([key, title]) => <th key={title} aria-sort={sort.key === key ? (sort.direction === "asc" ? "ascending" : "descending") : undefined}>
        {key ? <button type="button" className="leads-report-sort" onClick={() => { setSort(sort.key === key ? { key, direction: sort.direction === "asc" ? "desc" : "asc" } : { key, direction: key === "created" ? "desc" : "asc" }); }}>
          {title}<svg width="10" height="12" viewBox="0 0 10 12" aria-hidden="true" className={sort.key === key ? "" : "leads-report-sort-idle"}>{sort.key === key ? <path d={sort.direction === "asc" ? "M5 2 9 8H1z" : "M5 10 1 4h8z"} fill="currentColor" /> : <path d="M5 1 8 5H2zM5 11 2 7h6z" fill="currentColor" />}</svg>
        </button> : title}</th>)}</tr></thead><tbody>
        {rows.map(row => <tr key={row.id}>
          <td>{shortDate(row.created_at)}</td>
          <td><Link to={`/leads/${row.id}`} target="_blank" rel="noopener noreferrer">{row.customer || "Open lead"}</Link></td>
          <td>{row.company}</td><td>{row.referral_source}</td><td>{row.rep}</td><td>{row.status}</td><td>{row.priority}</td>
          <td>{row.move_type}</td><td>{row.pickup}</td><td>{row.delivery}</td><td>{shortDate(row.move_date)}</td>
          <td className="leads-report-money">{row.value ? usd(row.value) : ""}</td>
        </tr>)}
        {report && !rows.length && <tr><td colSpan={COLUMNS.length} className="reports-empty">No leads match this range and these filters.</td></tr>}
        {!report && loading && <tr><td colSpan={COLUMNS.length} className="reports-empty" role="status">Loading leads...</td></tr>}
        {report && rows.length < report.totals.leads && <tr ref={tableEnd}><td colSpan={COLUMNS.length} className="reports-empty" role="status">Loading more leads...</td></tr>}
      </tbody></table></div>
      <footer>
        <span>{totals ? `Showing ${rows.length.toLocaleString()} of ${totals.leads.toLocaleString()} leads` : ""}{loading && report ? " - Loading..." : ""}</span>
      </footer>
    </section>
  </main>;
}
