import "./LeadsList.css";
﻿import { useEffect, useState, useRef, useCallback } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Lead, formatLabel, formatValue } from "./leadUtils";
import { API_BASE } from "./apiConfig";
import { useAuth, authHeaders } from "./AuthContext";

interface Tooltip {
  text: string;
  x: number;
  y: number;
}

// Fields hidden from the main table (shown only on detail page)
const HIDDEN_FROM_TABLE = new Set([
  "entry_id",
  "page_id",
  "form_id",
  "adgroup_id",
  "ad_id",
  "inbox_url",
]);

const TABLE_FIELDS = [
  "full_name",
  "status",
  "company_name",
  "assigned_to_name",
  "pickup_zip",
  "delivery_zip",
  "when_is_the_move?",
  "move_size",
  "phone_number",
  "email",
  "are_you_moving_within_the_state_or_out_of_state?",
  "created_time",
  "leadgen_id",
];

const COL_WIDTHS: Record<string, number> = {
  leadgen_id: 120,
  full_name: 250,
  company_name: 190,
  assigned_to_name: 160,
  pickup_zip: 230,
  delivery_zip: 230,
  "when_is_the_move?": 180,
  move_size: 140,
  phone_number: 150,
  email: 220,
  "are_you_moving_within_the_state_or_out_of_state?": 120,
  created_time: 200,
};

const DEFAULT_MAX = 180;

function cellStyle(key: string): React.CSSProperties {
  return {
    maxWidth: COL_WIDTHS[key] ?? DEFAULT_MAX,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    padding: "8px 12px",
  };
}

export default function LeadsList() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { token, user } = useAuth();
  const [leads, setLeads] = useState<Lead[]>([]);
  const easternParts = new Intl.DateTimeFormat('en-US', {timeZone:'America/New_York',year:'numeric',month:'2-digit'}).formatToParts(new Date());
  const currentMonth = `${easternParts.find(p => p.type === 'year')!.value}-${easternParts.find(p => p.type === 'month')!.value}`;
  const [overviewMonth, setOverviewMonth] = useState(currentMonth);
  const isCurrentMonth = overviewMonth === currentMonth;
  const monthLabel = new Date(`${overviewMonth}-01T12:00:00`).toLocaleDateString('en-US', {month:'long',year:'numeric'});
  function moveMonth(delta: number) {
    const [year, month] = overviewMonth.split('-').map(Number);
    const date = new Date(year, month - 1 + delta, 1);
    setOverviewMonth(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`);
  }
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState<{new_today: number; new_month: number; quotes: number; quote_value: number; booked_value: number} | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [tooltip, setTooltip] = useState<Tooltip | null>(null);
  const urlSearch = searchParams.get("search") || "";
  const [search, setSearch] = useState(urlSearch);
  const [searchInput, setSearchInput] = useState(urlSearch);
  // The global search's "See all results" links here with ?search=.
  useEffect(() => {
    if (!urlSearch) return;
    setSearch(urlSearch);
    setSearchInput(urlSearch);
  }, [urlSearch]);
  const [statusFilter, setStatusFilter] = useState("");
  const [companyFilter, setCompanyFilter] = useState("");
  const [assignedToFilter, setAssignedToFilter] = useState("");
  const [companies, setCompanies] = useState<{ id: string; name: string }[]>([]);
  const [reps, setReps] = useState<{ id: string; name: string }[]>([]);
  const [sortBy, setSortBy] = useState("created_time");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const observerRef = useRef<IntersectionObserver | null>(null);
  const tooltipRef = useRef<HTMLDivElement | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const activeRequestRef = useRef<AbortController | null>(null);
  const requestVersionRef = useRef(0);
  const hasLoadedRef = useRef(false);
  const companyIdFilter = searchParams.get("company_id") || "";
  const companyNameFilter = searchParams.get("company_name") || "";

  const STATUS_OPTIONS = ["new", "contacted", "quoted", "booked", "scheduled", "completed", "lost", "cancelled"];
  const SORTABLE_COLS = new Set(["created_time", "full_name", "status", "move_size", "pickup_zip", "delivery_zip", "company_name"]);

  const handleSort = (col: string) => {
    if (!SORTABLE_COLS.has(col)) return;
    if (sortBy === col) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(col);
      setSortDir("asc");
    }
  };

  useEffect(() => {
    fetch(`${API_BASE}/api/companies/mine`, { headers: authHeaders(token) })
      .then((r) => r.json())
      .then((data) => setCompanies(Array.isArray(data) ? data : []))
      .catch(() => {});
    fetch(`${API_BASE}/api/users/mine-reps`, { headers: authHeaders(token) })
      .then((r) => r.json())
      .then((data) => setReps(Array.isArray(data) ? data : []))
      .catch(() => {});
  }, [token]);

  const fetchLeads = useCallback(async (offset: number = 0, query: string = "") => {
    const isFirst = offset === 0;
    activeRequestRef.current?.abort();
    const controller = new AbortController();
    activeRequestRef.current = controller;
    const requestVersion = isFirst ? ++requestVersionRef.current : requestVersionRef.current;
    if (isFirst) {
      setError("");
      setSummary(null);
      setHasMore(false);
      setLoading(true);
      setLoadingMore(false);
    } else {
      setLoadingMore(true);
    }
    try {
      const params = new URLSearchParams({ limit: "50", offset: String(offset) });
      params.set("overview_month", overviewMonth);
      if (query) params.set("search", query);
      const effectiveCompanyId = companyIdFilter || companyFilter;
      if (effectiveCompanyId) params.set("company_id", effectiveCompanyId);
      if (statusFilter) params.set("status", statusFilter);
      if (assignedToFilter) params.set("assigned_to", assignedToFilter);
      params.set("sort_by", sortBy);
      params.set("sort_dir", sortDir);
      const res = await fetch(`${API_BASE}/api/leads?${params}`, {
        headers: authHeaders(token),
        signal: controller.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (requestVersion !== requestVersionRef.current) return;
      setLeads((previous) => {
        if (isFirst) return data.items;
        const merged = new Map(previous.map((lead) => [lead.id, lead]));
        for (const lead of data.items) merged.set(lead.id, lead);
        return [...merged.values()];
      });
      setHasMore(data.has_more);
      setTotal(data.total);
      if (isFirst) setSummary(data.summary || null);
      hasLoadedRef.current = true;
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (requestVersion !== requestVersionRef.current) return;
      setError(err instanceof Error ? err.message : "Unknown error");
    } finally {
      if (requestVersion === requestVersionRef.current && activeRequestRef.current === controller) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [token, companyIdFilter, companyFilter, assignedToFilter, statusFilter, sortBy, sortDir, overviewMonth]);

  useEffect(() => {
    fetchLeads(0, search);
    return () => activeRequestRef.current?.abort();
  }, [fetchLeads, search, companyIdFilter, companyFilter, assignedToFilter, statusFilter, sortBy, sortDir]);

  const handleSearchChange = (value: string) => {
    setSearchInput(value);
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => setSearch(value), 300);
  };

  const sentinelRef = useCallback(
    (node: HTMLDivElement | null) => {
      if (observerRef.current) observerRef.current.disconnect();
      if (!node || !hasMore) return;
      observerRef.current = new IntersectionObserver((entries) => {
        if (entries[0].isIntersecting && hasMore && !loadingMore) {
          fetchLeads(leads.length, search);
        }
      });
      observerRef.current.observe(node);
    },
    [hasMore, loadingMore, fetchLeads, leads.length, search]
  );

  const getColumns = (data: Lead[]): string[] => {
    if (!data.length) return [];
    const allKeys = Object.keys(data[0]).filter(
      (k) => !HIDDEN_FROM_TABLE.has(k)
    );
    const ordered: string[] = [];
    for (const f of TABLE_FIELDS) {
      if (allKeys.includes(f)) ordered.push(f);
    }
    const remaining = allKeys.filter((k) => !ordered.includes(k));
    ordered.push(...remaining);
    return ordered;
  };

  if (loading && !hasLoadedRef.current) return <p>Loading...</p>;

  const columns = getColumns(leads);

  return (
    <div className="leads-workspace" style={{ padding: "20px 24px", fontFamily: "inherit", display: "flex", flexDirection: "column", height: "calc(100vh - 52px)", boxSizing: "border-box", overflow: "hidden" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 12, flexWrap: "wrap" }}>
        <div className="leads-heading"><span className="leads-icon" aria-hidden="true"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><rect x="4" y="3" width="16" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="M6.5 15a2.5 2.5 0 0 1 5 0M14 8h3M14 12h3M8 18h9"/></svg></span><div><span className="leads-eyebrow">SALES WORKSPACE</span><h1>Leads</h1><p>{loading ? "Updating records..." : `${total.toLocaleString()} records`} &middot; {companyNameFilter || companies.find(c => c.id === companyFilter)?.name || "All accessible companies"}</p></div></div>
      </div>
      <div className="leads-month-controls"><strong>Sales overview</strong><div role="group" aria-label="Statistics month"><button type="button" className="slds-button" aria-label="Previous month" onClick={() => moveMonth(-1)}>&lsaquo;</button><span aria-live="polite">{monthLabel}</span><button type="button" className="slds-button" aria-label="Next month" disabled={overviewMonth >= currentMonth} onClick={() => moveMonth(1)}>&rsaquo;</button><button type="button" className="slds-button" disabled={isCurrentMonth} onClick={() => setOverviewMonth(currentMonth)}>This month</button></div></div>
      <div className="leads-metrics" aria-label="Sales overview">
        {([
          [isCurrentMonth ? 'New leads today' : 'New leads', isCurrentMonth ? summary?.new_today : summary?.new_month, false, isCurrentMonth ? 'Created today \u00b7 Eastern time' : monthLabel],
          [isCurrentMonth ? 'Quotes this month' : 'Quotes', summary?.quotes, false, `Priority 1 leads \u00b7 ${isCurrentMonth ? 'Month to date' : monthLabel}`],
          [isCurrentMonth ? 'Quote value this month' : 'Quote value', summary?.quote_value, true, `Current quote totals \u00b7 ${isCurrentMonth ? 'Month to date' : monthLabel}`],
          [isCurrentMonth ? 'Booked value this month' : 'Booked value', summary?.booked_value, true, `Booked sales \u00b7 ${isCurrentMonth ? 'Month to date' : monthLabel}`],
        ] as const).map(([label, value, money, caption], index) => <section className={`leads-metric metric-${index}`} key={label}>
          <span className="leads-metric-label">{label}</span><strong>{value == null ? '\u2014' : money ? new Intl.NumberFormat('en-US', {style:'currency',currency:'USD',maximumFractionDigits:0}).format(value) : value.toLocaleString()}</strong><small>{caption}</small>
        </section>)}
      </div>
      {error && (
        <div style={{ marginBottom: 10, padding: "8px 12px", background: "#fef2f2", border: "1px solid #fca5a5", borderRadius: 4, color: "#b91c1c", fontSize: 13, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>Failed to load leads: {error}</span>
          <button className="slds-button" onClick={() => { setError(""); fetchLeads(0, search); }} style={{ border: "none", background: "none", cursor: "pointer", color: "#b91c1c", fontWeight: 700 }}>Retry</button>
        </div>
      )}
      {companyIdFilter ? (
        <div style={{ marginBottom: 12, fontSize: 13, color: "#334155", display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <span>
            Showing company: <strong>{companyNameFilter || companyIdFilter}</strong>
          </span>
          <button className="slds-button"
            type="button"
            onClick={() => setSearchParams((prev) => {
              const next = new URLSearchParams(prev);
              next.delete("company_id");
              next.delete("company_name");
              return next;
            })}
            style={{ border: "1px solid #cbd5e1", borderRadius: 6, background: "#fff", padding: "4px 10px", cursor: "pointer" }}
          >
            Show All Companies
          </button>
        </div>
      ) : null}
      <div className="leads-filters" style={{ display: "flex", gap: 10, marginBottom: 12, flexWrap: "wrap", alignItems: "center" }}>
        <input
          aria-label="Search leads"
          type="text"
          placeholder="Search by name, ID, phone, or email..."
          value={searchInput}
          onChange={(e) => handleSearchChange(e.target.value)}
          style={{
            width: 320,
            padding: "8px 12px",
            border: "1px solid #dddbda",
            borderRadius: 4,
            fontSize: 14,
            outline: "none",
            background: "#fff",
          }}
        />
        <select
          aria-label="Status" value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          style={{ padding: "8px 12px", border: "1px solid #dddbda", borderRadius: 4, fontSize: 14, background: "#fff", cursor: "pointer" }}
        >
          <option value="">All Statuses</option>
          {STATUS_OPTIONS.map((s) => (
            <option key={s} value={s}>{s.charAt(0).toUpperCase() + s.slice(1)}</option>
          ))}
        </select>
        {!companyIdFilter && (companies.length > 1 || user?.role === "admin") && (
          <select
            aria-label="Company" value={companyFilter}
            onChange={(e) => setCompanyFilter(e.target.value)}
            style={{ padding: "8px 12px", border: "1px solid #dddbda", borderRadius: 4, fontSize: 14, background: "#fff", cursor: "pointer" }}
          >
            <option value="">All Companies</option>
            {user?.role === "admin" && <option value="__unassigned__">Unassigned company</option>}
            {companies.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
        )}
        {reps.length > 0 && user?.role !== "sales_rep" && (
          <select
            aria-label="Sales representative" value={assignedToFilter}
            onChange={(e) => setAssignedToFilter(e.target.value)}
            style={{ padding: "8px 12px", border: "1px solid #dddbda", borderRadius: 4, fontSize: 14, background: "#fff", cursor: "pointer" }}
          >
            <option value="">All Reps</option>
            <option value="__unassigned__">Unassigned</option>
            {reps.map((r) => (
              <option key={r.id} value={r.id}>{r.name}</option>
            ))}
          </select>
        )}
      </div>
      <div className="leads-list-caption"><strong>Lead directory</strong><span>{leads.length.toLocaleString()} of {total.toLocaleString()} records &middot; Overview follows filters</span><button type="button" className="slds-button" onClick={() => { if (debounceRef.current) clearTimeout(debounceRef.current); setSearchInput(""); setSearch(""); setStatusFilter(""); setCompanyFilter(""); setAssignedToFilter(""); setSearchParams({}); }}>Clear filters</button></div>
      {leads.length === 0 ? (
        <p>No leads found.</p>
      ) : (
        <div className="leads-table-scroll" style={{ flex: 1, overflow: "auto", background: "#fff", border: "1px solid #dddbda", borderRadius: 4, boxShadow: "0 1px 2px rgba(0,0,0,.08)" }}>
        <table style={{ width: "max-content", minWidth: "100%", borderCollapse: "collapse" }}>
          <thead>
            <tr>
              {columns.map((col) => {
                const isSortable = SORTABLE_COLS.has(col);
                const isActive = sortBy === col;
                return (
                <th
                  key={col}
                  className={col === "full_name" ? "leads-frozen" : undefined}
                  aria-sort={isActive ? (sortDir === "asc" ? "ascending" : "descending") : undefined}
                  onClick={() => handleSort(col)}
                  style={{
                    ...cellStyle(col),
                    textAlign: "left",
                    borderBottom: "2px solid #dddbda",
                    position: "sticky",
                    top: 0,
                    background: "#f3f2f2",
                    zIndex: 1,
                    fontSize: 12,
                    fontWeight: 700,
                    color: isActive ? "#032d60" : "#3e3e3c",
                    textTransform: "uppercase",
                    letterSpacing: "0.04em",
                    cursor: isSortable ? "pointer" : "default",
                    userSelect: "none",
                    whiteSpace: "nowrap",
                  }}
                >
                  {formatLabel(col)}{isActive ? (sortDir === "asc" ? " ▲" : " ▼") : isSortable ? " ⇅" : ""}
                </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {leads.map((lead, i) => (
              <tr
                key={lead.id || i}
                onClick={() => window.open(`/leads/${lead.id}`, "_blank", "noopener,noreferrer")}
                style={{ cursor: "pointer" }}
                onMouseOver={(e) =>
                  (e.currentTarget.style.background = "#f0f9ff")
                }
                onMouseOut={(e) =>
                  (e.currentTarget.style.background = "transparent")
                }
              >
                {columns.map((col) => {
                  const text = col === "company_name" && !lead.company_id ? "Unassigned company" : formatValue(col, lead[col]);
                  const isCompanyCell = col === "company_name" && lead.company_id;
                  return (
                    <td
                      key={col}
                      className={col === "full_name" ? "leads-frozen" : undefined}
                      title={text}
                      style={{
                        ...cellStyle(col),
                        borderBottom: "1px solid #eee",
                      }}
                      onMouseEnter={(e) => {
                        const td = e.currentTarget;
                        if (td.scrollWidth > td.clientWidth) {
                          const rect = td.getBoundingClientRect();
                          setTooltip({ text, x: rect.left, y: rect.top });
                        }
                      }}
                      onMouseLeave={(e) => {
                        const related = e.relatedTarget as Node | null;
                        if (tooltipRef.current?.contains(related)) return;
                        setTooltip(null);
                      }}
                    >
                      {col === "status" ? <span className={`lead-status status-${String(lead.status || "new").toLowerCase()}`}>{text}</span> : col === "full_name" ? <Link to={`/leads/${lead.id}`} target="_blank" rel="noopener noreferrer" onClick={e => e.stopPropagation()}>{text || "Unnamed lead"}</Link> : isCompanyCell ? (
                        <Link
                          to={`/?company_id=${encodeURIComponent(String(lead.company_id))}&company_name=${encodeURIComponent(String(lead.company_name || ""))}`}
                          onClick={(e) => e.stopPropagation()}
                          style={{ color: "#2563eb", textDecoration: "none" }}
                        >
                          {text}
                        </Link>
                      ) : (
                        text
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <div ref={sentinelRef} style={{ height: 1 }} />
        {loadingMore && <p style={{ padding: "8px 12px", margin: 0 }}>Loading more...</p>}
        </div>
      )}

      {tooltip && (
        <div
          ref={tooltipRef}
          onMouseLeave={() => setTooltip(null)}
          style={{
            position: "fixed",
            left: tooltip.x,
            top: tooltip.y,
            maxWidth: 400,
            padding: "8px 12px",
            background: "#1a1a1a",
            color: "#fff",
            borderRadius: 6,
            fontSize: 13,
            lineHeight: 1.4,
            whiteSpace: "pre-wrap",
            wordBreak: "break-word",
            boxShadow: "0 4px 12px rgba(0,0,0,.25)",
            zIndex: 1000,
            userSelect: "text",
            cursor: "text",
          }}
        >
          {tooltip.text}
        </div>
      )}

    </div>
  );
}

