import CalendarDateRange from "./CalendarDateRange";
import RangeDays from "./aurora/RangeDays";
import { dayKey, rangeDays, rangeLabel } from "./aurora/dateRange";
import { getUiMode } from "./aurora/uiMode";
import { isDarkTheme, useIsDarkTheme } from "./aurora/theme";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";
import ResetPasswordButton from "./ResetPasswordButton";
import { ExcelButton, type ExcelFile, type ExcelSheet } from "./excelDownload";

type DispatchPageMode = "calendar" | "manage";

type Company = {
  id: string;
  name: string;
  color?: string;
};

type UserCompany = {
  id: string;
  name: string;
};

type AppUser = {
  id: string;
  name: string;
  email: string;
  phone?: string;
  role: string;
  companies?: UserCompany[];
};

type EstimatedTotal = {
  subtotal: number;
  taxableAmount: number;
  tax: number;
  finalTotal: number;
};

type LeadPayment = {
  amount: number;
  takenByUser: string;
};

type LeadJob = {
  id: string;
  lead_id: string;
  company_id?: string;
  company_name?: string;
  company_color?: string;
  job_order?: number;
  // The job's number, such as 48213075526-1.
  number: string;
  foreman_id?: string;
  foreman_name?: string;
  full_name: string;
  move_date: string;
  booked_move_date: string;
  pickup_zip: string;
  delivery_zip: string;
  status: string;
  volume?: number | null;
  weight?: number | null;
  price?: number | null;
  estimatedTotal?: EstimatedTotal | null;
  payments?: LeadPayment[];
  // The pickup window's last day (the move date itself unless a range is set).
  pickup_window_end?: string;
  // A move whose window started before the month (or range): loaded only to show its days in it.
  previous_day?: boolean;
};

type DispatchJobSearchResult = LeadJob & {
  company_id: string;
  company_name: string;
  leadgen_id: string;
};

type DispatchCalendarDaySetting = {
  day_date: string;
  is_full: boolean;
  note: string;
};

type CompanyTone = {
  tint: string;
  border: string;
  text: string;
};

const DEFAULT_COMPANY_TONE: CompanyTone = Object.freeze({ tint: "#e0f2fe", border: "#7dd3fc", text: "#0c4a6e" });
const ALL_SELECTED_COMPANIES_VALUE = "__all_selected_companies__";

function companyKeyForJob(job: LeadJob): string {
  return job.company_name || job.company_id || "unknown";
}

function toneForCompanyColor(companyColor?: string, companyName?: string): CompanyTone {
  const normalizedColor = normalizeHexColor(companyColor) || generateCompanyColorFromName(companyName);
  // The new look in dark mode: a dark tint of the company color with light text.
  if (isDarkTheme()) {
    const base = normalizedColor || "#38bdf8";
    return { tint: mixHexColors(base, "#141926", 0.8), border: mixHexColors(base, "#141926", 0.45), text: mixHexColors(base, "#ffffff", 0.6) };
  }
  if (!normalizedColor) return DEFAULT_COMPANY_TONE;

  return {
    tint: mixHexColors(normalizedColor, "#ffffff", 0.82),
    border: mixHexColors(normalizedColor, "#ffffff", 0.48),
    text: mixHexColors(normalizedColor, "#111827", 0.35),
  };
}

function monthKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function parseMonthFromSearch(search: string): Date | null {
  const params = new URLSearchParams(search);
  const raw = (params.get("move_month") || "").trim();
  const match = raw.match(/^(\d{4})-(\d{2})$/);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (!Number.isFinite(year) || !Number.isFinite(month) || month < 1 || month > 12) return null;
  return new Date(year, month - 1, 1);
}

function parseDispatchCompanySelectionFromSearch(search: string): { ids: string[]; hasParam: boolean } {
  const params = new URLSearchParams(search);
  if (!params.has("dispatch_company_ids")) {
    return { ids: [], hasParam: false };
  }
  const raw = (params.get("dispatch_company_ids") || "").trim();
  if (!raw || raw === "__none__") {
    return { ids: [], hasParam: true };
  }

  const seen = new Set<string>();
  const ids = raw
    .split(",")
    .map((part) => part.trim())
    .filter((part) => {
      if (!part || seen.has(part)) return false;
      seen.add(part);
      return true;
    });

  return { ids, hasParam: true };
}

function parseCalendarDate(raw: string): Date | null {
  const value = (raw || "").trim();
  if (!value) return null;
  const ymd = value.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (ymd) {
    const year = Number(ymd[1]);
    const month = Number(ymd[2]);
    const day = Number(ymd[3]);
    const localDate = new Date(year, month - 1, day);
    if (Number.isNaN(localDate.getTime())) return null;
    return localDate;
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed;
}

function normalizeHexColor(value?: string): string | null {
  const raw = (value || "").trim();
  if (!/^#[0-9a-fA-F]{6}$/.test(raw)) return null;
  return raw.toLowerCase();
}

function mixHexColors(baseHex: string, mixHex: string, mixRatio: number): string {
  const baseRgb = hexToRgb(baseHex);
  const mixRgb = hexToRgb(mixHex);
  if (!baseRgb || !mixRgb) return baseHex;

  const ratio = Math.max(0, Math.min(1, mixRatio));
  return rgbToHex({
    red: Math.round(baseRgb.red * (1 - ratio) + mixRgb.red * ratio),
    green: Math.round(baseRgb.green * (1 - ratio) + mixRgb.green * ratio),
    blue: Math.round(baseRgb.blue * (1 - ratio) + mixRgb.blue * ratio),
  });
}

function hexToRgb(hex: string): { red: number; green: number; blue: number } | null {
  const normalized = normalizeHexColor(hex);
  if (!normalized) return null;
  return {
    red: Number.parseInt(normalized.slice(1, 3), 16),
    green: Number.parseInt(normalized.slice(3, 5), 16),
    blue: Number.parseInt(normalized.slice(5, 7), 16),
  };
}

function rgbToHex(rgb: { red: number; green: number; blue: number }): string {
  return `#${rgb.red.toString(16).padStart(2, "0")}${rgb.green.toString(16).padStart(2, "0")}${rgb.blue.toString(16).padStart(2, "0")}`;
}

function generateCompanyColorFromName(name?: string): string | null {
  const normalizedName = (name || "").trim().toLowerCase();
  if (!normalizedName) return null;

  let hash = 2166136261;
  for (let idx = 0; idx < normalizedName.length; idx += 1) {
    hash ^= normalizedName.charCodeAt(idx);
    hash = Math.imul(hash, 16777619);
  }

  const byte0 = (hash >>> 24) & 0xff;
  const byte1 = (hash >>> 16) & 0xff;
  const byte2 = (hash >>> 8) & 0xff;
  const byte3 = hash & 0xff;

  const hue = ((byte0 << 8) | byte1) % 360;
  const saturation = 58 + (byte2 % 15);
  const lightness = 42 + (byte3 % 12);

  return hslToHex(hue, saturation / 100, lightness / 100);
}

function hslToHex(hue: number, saturation: number, lightness: number): string {
  const chroma = (1 - Math.abs(2 * lightness - 1)) * saturation;
  const hueSection = hue / 60;
  const xVal = chroma * (1 - Math.abs((hueSection % 2) - 1));

  let red1 = 0;
  let green1 = 0;
  let blue1 = 0;

  if (hueSection >= 0 && hueSection < 1) {
    red1 = chroma;
    green1 = xVal;
  } else if (hueSection < 2) {
    red1 = xVal;
    green1 = chroma;
  } else if (hueSection < 3) {
    green1 = chroma;
    blue1 = xVal;
  } else if (hueSection < 4) {
    green1 = xVal;
    blue1 = chroma;
  } else if (hueSection < 5) {
    red1 = xVal;
    blue1 = chroma;
  } else {
    red1 = chroma;
    blue1 = xVal;
  }

  const match = lightness - chroma / 2;
  return rgbToHex({
    red: Math.round((red1 + match) * 255),
    green: Math.round((green1 + match) * 255),
    blue: Math.round((blue1 + match) * 255),
  });
}

function formatMoney(value: number): string {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(value || 0);
}

function cents(value: number): number {
  return Math.round(value * 100) / 100;
}

function formatPercent(value: number): string {
  return `${value.toFixed(1)}%`;
}

function formatJobVolumeWeight(job: LeadJob): string {
  const volume = typeof job.volume === "number" && Number.isFinite(job.volume) ? Math.round(job.volume) : null;
  const weight = typeof job.weight === "number" && Number.isFinite(job.weight) ? Math.round(job.weight) : null;
  if (volume == null && weight == null) return "Cuft/Weight: -";
  return `Cuft/Weight: ${volume ?? "-"} / ${weight ?? "-"}`;
}

function parseEstimatedTotal(raw: unknown): EstimatedTotal | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>;
  return {
    subtotal: Number(value.subtotal || 0),
    taxableAmount: Number(value.taxableAmount || 0),
    tax: Number(value.tax || 0),
    finalTotal: Number(value.finalTotal || 0),
  };
}

function parsePayments(raw: unknown): LeadPayment[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    const value = (item && typeof item === "object") ? item as Record<string, unknown> : {};
    return {
      amount: Number(value.amount || 0),
      takenByUser: String(value.takenByUser || ""),
    };
  });
}

export default function DispatchPage({ mode }: { mode?: DispatchPageMode }) {
  const location = useLocation();
  useIsDarkTheme(); // company tints are computed per theme
  const navigate = useNavigate();
  const { token, user } = useAuth();
  const dispatchCompanySelectionFromSearch = useMemo(
    () => parseDispatchCompanySelectionFromSearch(location.search),
    [location.search]
  );
  const isAdmin = user?.role === "admin";
  const isDispatch = user?.role === "dispatch";
  const isForeman = user?.role === "foreman";
  const effectiveMode: DispatchPageMode = mode || (isDispatch ? "calendar" : "manage");
  const showCalendar = effectiveMode === "calendar";
  const showManage = effectiveMode === "manage";

  const [users, setUsers] = useState<AppUser[]>([]);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");

  const [dispatchCompanies, setDispatchCompanies] = useState<Company[]>([]);
  const [selectedDispatchCompanyIds, setSelectedDispatchCompanyIds] = useState<string[]>(
    () => parseDispatchCompanySelectionFromSearch(location.search).ids
  );
  const [dispatchMonth, setDispatchMonth] = useState(() => {
    const fromSearch = parseMonthFromSearch(location.search);
    if (fromSearch) return fromSearch;
    const d = new Date();
    return new Date(d.getFullYear(), d.getMonth(), 1);
  });
  const [calendarJobs, setCalendarJobs] = useState<LeadJob[]>([]);
  // Moves on the day before the month: shown on the calendar's first day only, left out of the counts and totals.
  const [previousDayJobs, setPreviousDayJobs] = useState<LeadJob[]>([]);
  const [dateRange, setDateRange] = useState<{ from: string; to: string } | null>(null);
  const [calendarLoading, setCalendarLoading] = useState(false);
  const [calendarError, setCalendarError] = useState("");
  const [daySettings, setDaySettings] = useState<Record<string, DispatchCalendarDaySetting>>({});
  const [daySettingsError, setDaySettingsError] = useState("");
  const [selectedJobId, setSelectedJobId] = useState("");
  const [jobSearch, setJobSearch] = useState("");
  const [jobSearchResults, setJobSearchResults] = useState<DispatchJobSearchResult[]>([]);
  const [jobSearchLoading, setJobSearchLoading] = useState(false);
  const [jobSearchError, setJobSearchError] = useState("");
  const [jobSearchOpen, setJobSearchOpen] = useState(false);
  const [totalsExpanded, setTotalsExpanded] = useState(false);
  const [mobileSummaryExpanded, setMobileSummaryExpanded] = useState(false);
  useEffect(() => {
    const mobileQuery = window.matchMedia("(max-width: 640px)");
    const collapseCompanyTotals = () => {
      if (mobileQuery.matches) {
        setTotalsExpanded(false);
        setMobileSummaryExpanded(false);
      }
    };
    collapseCompanyTotals();
    mobileQuery.addEventListener("change", collapseCompanyTotals);
    return () => mobileQuery.removeEventListener("change", collapseCompanyTotals);
  }, []);
  const jobSearchRef = useRef<HTMLDivElement | null>(null);

  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [selectedCompanyIds, setSelectedCompanyIds] = useState<string[]>([]);
  const [showInitialCompanyPicker, setShowInitialCompanyPicker] = useState(false);
  const handledRouteJobIdRef = useRef("");
  const singleSelectedDispatchCompanyId = selectedDispatchCompanyIds.length === 1 ? selectedDispatchCompanyIds[0] : "";

  const filteredCalendarJobs = useMemo(() => {
    if (selectedDispatchCompanyIds.length === 0) return [];
    if (selectedDispatchCompanyIds.length === dispatchCompanies.length) return calendarJobs;
    const selected = new Set(selectedDispatchCompanyIds);
    return calendarJobs.filter((job) => selected.has(String((job as unknown as { company_id?: string }).company_id || "")));
  }, [calendarJobs, selectedDispatchCompanyIds, dispatchCompanies.length]);

  // The calendar's jobs: the month's, and the previous day's moves for their second day.
  const calendarGridJobs = useMemo(() => {
    const selected = new Set(selectedDispatchCompanyIds);
    return [...filteredCalendarJobs, ...previousDayJobs.filter((job) => selected.has(String((job as unknown as { company_id?: string }).company_id || "")))];
  }, [filteredCalendarJobs, previousDayJobs, selectedDispatchCompanyIds]);

  const monthlyJobsByCompanyId = useMemo(() => {
    const counts = new Map<string, number>();
    for (const job of calendarJobs) {
      const companyId = String((job as unknown as { company_id?: string }).company_id || "");
      if (!companyId) continue;
      counts.set(companyId, (counts.get(companyId) || 0) + 1);
    }
    return counts;
  }, [calendarJobs]);

  const monthlyEstimatedByCompanyId = useMemo(() => {
    const totals = new Map<string, number>();
    const seenLeadKeysByCompany = new Map<string, Set<string>>();

    for (const job of calendarJobs) {
      const companyId = String((job as unknown as { company_id?: string }).company_id || "");
      if (!companyId) continue;

      const leadKey = String(job.lead_id || job.id || "");
      if (!leadKey) continue;

      let seenLeadKeys = seenLeadKeysByCompany.get(companyId);
      if (!seenLeadKeys) {
        seenLeadKeys = new Set<string>();
        seenLeadKeysByCompany.set(companyId, seenLeadKeys);
      }
      if (seenLeadKeys.has(leadKey)) continue;
      seenLeadKeys.add(leadKey);

      totals.set(companyId, (totals.get(companyId) || 0) + Number(job.estimatedTotal?.finalTotal || 0));
    }

    return totals;
  }, [calendarJobs]);

  const monthlyEstimatedAll = useMemo(() => {
    const seenLeadKeys = new Set<string>();
    let total = 0;
    for (const job of calendarJobs) {
      const leadKey = String(job.lead_id || job.id || "");
      if (!leadKey || seenLeadKeys.has(leadKey)) continue;
      seenLeadKeys.add(leadKey);
      total += Number(job.estimatedTotal?.finalTotal || 0);
    }
    return total;
  }, [calendarJobs]);

  const totalLeadCount = useMemo(() => {
    return new Set(calendarJobs.map((job) => String(job.lead_id || "")).filter(Boolean)).size;
  }, [calendarJobs]);

  const filteredLeadCount = useMemo(() => {
    return new Set(filteredCalendarJobs.map((job) => String(job.lead_id || "")).filter(Boolean)).size;
  }, [filteredCalendarJobs]);

  const calendarMoneySummary = useMemo(() => {
    const uniqueLeads = new Map<string, LeadJob>();
    const companyBuckets = new Map<string, {
      companyId: string;
      companyName: string;
      companyColor?: string;
      leads: Map<string, LeadJob>;
    }>();

    for (const job of filteredCalendarJobs) {
      if (!job.lead_id) continue;
      if (!uniqueLeads.has(job.lead_id)) {
        uniqueLeads.set(job.lead_id, job);
      }

      const companyId = String(job.company_id || "");
      if (!companyId) continue;
      let bucket = companyBuckets.get(companyId);
      if (!bucket) {
        bucket = {
          companyId,
          companyName: String(job.company_name || "Unknown company"),
          companyColor: job.company_color,
          leads: new Map<string, LeadJob>(),
        };
        companyBuckets.set(companyId, bucket);
      }
      if (!bucket.leads.has(job.lead_id)) {
        bucket.leads.set(job.lead_id, job);
      }
    }

    function summarizeJobs(items: Iterable<LeadJob>) {
      let estimatedTotal = 0;
      let paymentsTotal = 0;
      let leadCount = 0;
      for (const job of items) {
        leadCount += 1;
        estimatedTotal += Number(job.estimatedTotal?.finalTotal || 0);
        paymentsTotal += (job.payments || []).reduce((sum, payment) => sum + Number(payment.amount || 0), 0);
      }
      const remainingTotal = estimatedTotal - paymentsTotal;
      const paymentsPercent = estimatedTotal > 0 ? (paymentsTotal / estimatedTotal) * 100 : 0;
      const remainingPercent = estimatedTotal > 0 ? (remainingTotal / estimatedTotal) * 100 : 0;
      return {
        estimatedTotal,
        paymentsTotal,
        remainingTotal,
        paymentsPercent,
        remainingPercent,
        leadCount,
      };
    }

    const companies = Array.from(companyBuckets.values())
      .map((bucket) => ({
        companyId: bucket.companyId,
        companyName: bucket.companyName,
        companyColor: bucket.companyColor,
        ...summarizeJobs(bucket.leads.values()),
      }))
      .sort((left, right) => left.companyName.localeCompare(right.companyName));

    return {
      ...summarizeJobs(uniqueLeads.values()),
      companies,
    };
  }, [filteredCalendarJobs]);

  const dispatchUsers = useMemo(
    () => users.filter((u) => u.role === "dispatch").sort((a, b) => a.name.localeCompare(b.name)),
    [users]
  );

  useEffect(() => {
    if (!isAdmin || !showManage) {
      setLoading(false);
      return;
    }
    void loadData();
  }, [token, isAdmin, showManage]);

  useEffect(() => {
    if (!showCalendar) return;
    void loadDispatchCompanies(isAdmin);
  }, [token, showCalendar, isAdmin]);

  useEffect(() => {
    if (!showCalendar) return;
    void loadDispatchCalendarJobs(dispatchMonth);
  }, [token, showCalendar, dispatchMonth, dateRange]);

  useEffect(() => {
    if (!showCalendar) return;
    const params = new URLSearchParams(location.search);
    const targetMonth = monthKey(dispatchMonth);
    let didChange = false;

    if (params.get("move_month") !== targetMonth) {
      params.set("move_month", targetMonth);
      didChange = true;
    }

    if (dispatchCompanies.length > 0) {
      const currentRaw = (params.get("dispatch_company_ids") || "").trim();
      if (selectedDispatchCompanyIds.length === dispatchCompanies.length) {
        if (params.has("dispatch_company_ids")) {
          params.delete("dispatch_company_ids");
          didChange = true;
        }
      } else if (selectedDispatchCompanyIds.length === 0) {
        if (currentRaw !== "__none__") {
          params.set("dispatch_company_ids", "__none__");
          didChange = true;
        }
      } else {
        const nextRaw = selectedDispatchCompanyIds.join(",");
        if (currentRaw !== nextRaw) {
          params.set("dispatch_company_ids", nextRaw);
          didChange = true;
        }
      }
    }

    if (!didChange) return;
    navigate({ pathname: location.pathname, search: `?${params.toString()}` }, { replace: true });
  }, [
    showCalendar,
    dispatchMonth,
    selectedDispatchCompanyIds,
    dispatchCompanies.length,
    location.pathname,
    location.search,
    navigate,
  ]);

  useEffect(() => {
    if (!showCalendar || isForeman || !singleSelectedDispatchCompanyId) {
      setDaySettings({});
      setDaySettingsError("");
      return;
    }
    void loadDispatchCalendarDaySettings(singleSelectedDispatchCompanyId, dispatchMonth);
  }, [token, showCalendar, isForeman, singleSelectedDispatchCompanyId, dispatchMonth]);

  useEffect(() => {
    if (!showCalendar || dispatchCompanies.length === 0) return;
    const params = new URLSearchParams(location.search);
    const routeJobId = (params.get("job_id") || "").trim();
    if (!routeJobId) return;
    if (handledRouteJobIdRef.current === routeJobId) return;
    void focusDispatchJobById(routeJobId);
  }, [showCalendar, dispatchCompanies, location.search]);

  useEffect(() => {
    function onDocMouseDown(event: MouseEvent) {
      if (!jobSearchRef.current) return;
      const target = event.target as Node;
      if (!jobSearchRef.current.contains(target)) {
        setJobSearchOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocMouseDown);
    return () => document.removeEventListener("mousedown", onDocMouseDown);
  }, []);

  useEffect(() => {
    if (!showCalendar) return;
    const q = jobSearch.trim();
    if (q.length < 2) {
      setJobSearchResults([]);
      setJobSearchLoading(false);
      setJobSearchError("");
      return;
    }

    const timeout = setTimeout(() => {
      void (async () => {
        setJobSearchLoading(true);
        setJobSearchError("");
        try {
          const params = new URLSearchParams({ query: q, limit: "10" });
          const res = await fetch(`${API_BASE}/api/dispatch-job-search?${params.toString()}`, { headers: authHeaders(token) });
          if (!res.ok) throw new Error(`Dispatch job search HTTP ${res.status}`);
          const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
          const items = Array.isArray(data.items) ? data.items : [];
          setJobSearchResults(
            items.map((item) => ({
              id: String(item.id || ""),
              lead_id: String(item.lead_id || ""),
              job_order: Number(item.job_order || 0),
              number: String(item.number || ""),
              full_name: String(item.full_name || "Unnamed"),
              move_date: String(item.move_date || ""),
              booked_move_date: String(item.booked_move_date || ""),
              pickup_zip: String(item.pickup_zip || ""),
              delivery_zip: String(item.delivery_zip || ""),
              status: String(item.status || ""),
              price: item.price == null ? null : Number(item.price),
              company_id: String(item.company_id || ""),
              company_name: String(item.company_name || ""),
              company_color: String(item.company_color || ""),
              leadgen_id: String(item.leadgen_id || ""),
            }))
          );
          setJobSearchOpen(true);
        } catch (err: unknown) {
          setJobSearchError(err instanceof Error ? err.message : "Failed to search jobs");
          setJobSearchResults([]);
        } finally {
          setJobSearchLoading(false);
        }
      })();
    }, 250);

    return () => clearTimeout(timeout);
  }, [jobSearch, token, showCalendar]);

  async function loadData() {
    setLoading(true);
    setError("");
    try {
      const [usersRes, companiesRes] = await Promise.all([
        fetch(`${API_BASE}/api/users`, { headers: authHeaders(token) }),
        fetch(`${API_BASE}/api/companies`, { headers: authHeaders(token) }),
      ]);
      if (!usersRes.ok) throw new Error(`Users HTTP ${usersRes.status}`);
      if (!companiesRes.ok) throw new Error(`Companies HTTP ${companiesRes.status}`);
      const usersData = (await usersRes.json()) as AppUser[];
      const companiesData = (await companiesRes.json()) as Company[];
      setUsers(usersData || []);
      setCompanies((companiesData || []).sort((a, b) => a.name.localeCompare(b.name)));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load dispatch users and companies");
    } finally {
      setLoading(false);
    }
  }

  async function loadDispatchCompanies(forAdmin: boolean) {
    setCalendarError("");
    try {
      const endpoint = forAdmin ? "/api/companies" : "/api/companies/mine";
      const companiesRes = await fetch(`${API_BASE}${endpoint}`, { headers: authHeaders(token) });
      if (!companiesRes.ok) throw new Error(`Companies HTTP ${companiesRes.status}`);

      const companiesData = (await companiesRes.json()) as Company[];
      const assignedCompanies = (companiesData || []).sort((a, b) => a.name.localeCompare(b.name));
      setDispatchCompanies(assignedCompanies);

      if (assignedCompanies.length > 0) {
        setSelectedDispatchCompanyIds((prev) => {
          if (dispatchCompanySelectionFromSearch.hasParam) {
            return dispatchCompanySelectionFromSearch.ids.filter((id) => assignedCompanies.some((c) => c.id === id));
          }
          if (prev.length === 0) return assignedCompanies.map((c) => c.id);
          const valid = prev.filter((id) => assignedCompanies.some((c) => c.id === id));
          return valid.length > 0 ? valid : assignedCompanies.map((c) => c.id);
        });
      } else {
        setSelectedDispatchCompanyIds([]);
        setCalendarJobs([]);
      }
    } catch (err: unknown) {
      setCalendarError(err instanceof Error ? err.message : "Failed to load companies");
    }
  }

  async function loadDispatchCalendarJobs(month: Date) {
    setCalendarLoading(true);
    setCalendarError("");
    try {
      const params = new URLSearchParams({
        move_month: monthKey(month),
      });
      if (dateRange) {
        params.set("date_from", dateRange.from);
        params.set("date_to", dateRange.to);
      }
      const res = await fetch(`${API_BASE}/api/dispatch-calendar?${params.toString()}`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`Dispatch calendar HTTP ${res.status}`);
      const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
      const items = Array.isArray(data.items) ? data.items : [];
      const loaded: LeadJob[] = items.map((item) => ({
          previous_day: item.previous_day === true,
          pickup_window_end: String(item.pickup_window_end || ""),
          id: String(item.id || ""),
          lead_id: String(item.lead_id || ""),
          company_id: String(item.company_id || ""),
          company_name: String(item.company_name || ""),
          company_color: String(item.company_color || ""),
          job_order: Number(item.job_order || 0),
          number: String(item.number || ""),
          full_name: String(item.full_name || "Unnamed"),
          move_date: String(item.move_date || ""),
          booked_move_date: String(item.booked_move_date || ""),
          pickup_zip: String(item.pickup_zip || ""),
          delivery_zip: String(item.delivery_zip || ""),
          status: String(item.status || ""),
          volume: item.volume == null ? null : Number(item.volume),
          weight: item.weight == null ? null : Number(item.weight),
          price: item.price == null ? null : Number(item.price),
          estimatedTotal: parseEstimatedTotal(item.estimatedTotal),
          payments: parsePayments(item.payments),
        }));
      setCalendarJobs(loaded.filter((job) => !job.previous_day));
      setPreviousDayJobs(loaded.filter((job) => job.previous_day));
    } catch (err: unknown) {
      setCalendarError(err instanceof Error ? err.message : "Failed to load dispatch jobs");
      setCalendarJobs([]);
      setPreviousDayJobs([]);
    } finally {
      setCalendarLoading(false);
    }
  }

  async function loadDispatchCalendarDaySettings(companyId: string, month: Date) {
    setDaySettingsError("");
    try {
      const params = new URLSearchParams({
        company_id: companyId,
        move_month: monthKey(month),
      });
      const res = await fetch(`${API_BASE}/api/dispatch-calendar-days?${params.toString()}`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`Dispatch day settings HTTP ${res.status}`);
      const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
      const items = Array.isArray(data.items) ? data.items : [];
      const nextMap: Record<string, DispatchCalendarDaySetting> = {};
      for (const item of items) {
        const dayDate = String(item.day_date || "");
        if (!dayDate) continue;
        nextMap[dayDate] = {
          day_date: dayDate,
          is_full: Boolean(item.is_full),
          note: String(item.note || ""),
        };
      }
      setDaySettings(nextMap);
    } catch (err: unknown) {
      setDaySettingsError(err instanceof Error ? err.message : "Failed to load day settings");
      setDaySettings({});
    }
  }

  async function loadDispatchCalendarDaySettingForCompany(companyId: string, dayDate: string, month: Date): Promise<DispatchCalendarDaySetting | null> {
    const params = new URLSearchParams({
      company_id: companyId,
      move_month: monthKey(month),
    });
    const res = await fetch(`${API_BASE}/api/dispatch-calendar-days?${params.toString()}`, { headers: authHeaders(token) });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const err = (await res.json()) as { detail?: string };
        detail = err.detail || detail;
      } catch {
        // keep default detail
      }
      throw new Error(detail);
    }
    const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
    const items = Array.isArray(data.items) ? data.items : [];
    const match = items.find((item) => String(item.day_date || "") === dayDate);
    if (!match) return null;
    return {
      day_date: String(match.day_date || dayDate),
      is_full: Boolean(match.is_full),
      note: String(match.note || ""),
    };
  }

  async function saveDispatchCalendarDaySettingForCompany(
    companyId: string,
    dayDate: string,
    isFull: boolean,
    note: string
  ): Promise<DispatchCalendarDaySetting | null> {
    setDaySettingsError("");
    const cleanNote = note.trim();
    const res = await fetch(`${API_BASE}/api/dispatch-calendar-days`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders(token) },
      body: JSON.stringify({
        company_id: companyId,
        day_date: dayDate,
        is_full: isFull,
        note: cleanNote,
      }),
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const err = (await res.json()) as { detail?: string };
        detail = err.detail || detail;
      } catch {
        // keep default detail
      }
      throw new Error(detail);
    }
    const payload = (await res.json()) as { ok?: boolean; item?: Record<string, unknown> | null };
    const item = payload.item;
    const nextSetting = item
      ? {
          day_date: String(item.day_date || dayDate),
          is_full: Boolean(item.is_full),
          note: String(item.note || ""),
        }
      : null;

    if (companyId === singleSelectedDispatchCompanyId) {
      setDaySettings((prev) => {
        const next = { ...prev };
        if (!nextSetting) {
          delete next[dayDate];
          return next;
        }
        next[nextSetting.day_date] = nextSetting;
        return next;
      });
    }

    return nextSetting;
  }

  function selectDispatchJob(job: DispatchJobSearchResult) {
    const parsed = parseCalendarDate(job.move_date);
    if (!parsed) return;
    setSelectedJobId(job.id);
    setSelectedDispatchCompanyIds([job.company_id]);
    setDispatchMonth(new Date(parsed.getFullYear(), parsed.getMonth(), 1));
    setJobSearch(job.full_name);
    setJobSearchResults([]);
    setJobSearchOpen(false);
  }

  async function focusDispatchJobById(jobId: string) {
    try {
      const params = new URLSearchParams({ query: jobId, limit: "25" });
      const res = await fetch(`${API_BASE}/api/dispatch-job-search?${params.toString()}`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`Dispatch job search HTTP ${res.status}`);
      const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
      const items = Array.isArray(data.items) ? data.items : [];
      const mapped = items.map((item) => ({
        id: String(item.id || ""),
        lead_id: String(item.lead_id || ""),
        job_order: Number(item.job_order || 0),
        number: String(item.number || ""),
        full_name: String(item.full_name || "Unnamed"),
        move_date: String(item.move_date || ""),
        booked_move_date: String(item.booked_move_date || ""),
        pickup_zip: String(item.pickup_zip || ""),
        delivery_zip: String(item.delivery_zip || ""),
        status: String(item.status || ""),
        price: item.price == null ? null : Number(item.price),
        company_id: String(item.company_id || ""),
        company_name: String(item.company_name || ""),
        company_color: String(item.company_color || ""),
        leadgen_id: String(item.leadgen_id || ""),
      }));
      const match = mapped.find((item) => item.id === jobId);
      if (!match) return;
      const parsed = parseCalendarDate(match.move_date);
      if (parsed) {
        setDispatchMonth(new Date(parsed.getFullYear(), parsed.getMonth(), 1));
      }
      setSelectedDispatchCompanyIds([match.company_id]);
      setSelectedJobId(match.id);
      setJobSearch(match.full_name);
      setJobSearchResults([]);
      setJobSearchOpen(false);
      handledRouteJobIdRef.current = jobId;
    } catch {
      // Keep current calendar view if deep-link job lookup fails.
    }
  }

  function toggleCompany(companyId: string) {
    setSelectedCompanyIds((prev) =>
      prev.includes(companyId) ? prev.filter((id) => id !== companyId) : [...prev, companyId]
    );
  }

  async function copyPassword() {
    if (!password) return;
    try {
      await navigator.clipboard.writeText(password);
      setInfo("Temporary password copied.");
    } catch {
      setError("Could not copy password. Please copy manually.");
    }
  }

  async function createDispatchUser() {
    setError("");
    setInfo("");
    if (!name.trim() || !email.trim() || !password.trim()) {
      setError("Name, email, and password are required.");
      return;
    }

    setSaving(true);
    try {
      const createRes = await fetch(`${API_BASE}/api/users`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({
          name: name.trim(),
          email: email.trim(),
          phone: phone.trim(),
          password,
          role: "dispatch",
        }),
      });
      if (!createRes.ok) {
        const err = await createRes.json().catch(() => ({ detail: "Failed to create dispatch user" }));
        throw new Error(err.detail || "Failed to create dispatch user");
      }

      const created = (await createRes.json()) as AppUser;

      for (const companyId of selectedCompanyIds) {
        const assignRes = await fetch(`${API_BASE}/api/users/${created.id}/companies`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...authHeaders(token) },
          body: JSON.stringify({ company_id: companyId }),
        });
        if (!assignRes.ok) {
          const err = await assignRes.json().catch(() => ({ detail: "Company assignment failed" }));
          throw new Error(`Created dispatch user but failed assigning company: ${err.detail || assignRes.status}`);
        }
      }

      setInfo("Dispatch user created.");
      setName("");
      setEmail("");
      setPhone("");
      setPassword("");
      setShowPassword(false);
      setSelectedCompanyIds([]);
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create dispatch user");
    } finally {
      setSaving(false);
    }
  }

  async function assignCompany(userId: string, companyId: string) {
    if (!companyId) return;
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/users/${userId}/companies`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ company_id: companyId }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Failed to assign company" }));
        throw new Error(err.detail || "Failed to assign company");
      }
      setInfo("Company assigned.");
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to assign company");
    }
  }

  async function unassignCompany(userId: string, companyId: string) {
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/users/${userId}/companies/${companyId}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Failed to remove company" }));
        throw new Error(err.detail || "Failed to remove company");
      }
      setInfo("Company removed from dispatch user.");
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to remove company");
    }
  }

  async function updateDispatchUser(userId: string, values: { name: string; email: string; phone: string }) {
    setError(""); setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/users/dispatchers/${userId}`, { method: "PUT", headers: { "Content-Type": "application/json", ...authHeaders(token) }, body: JSON.stringify(values) });
      const body = await res.json().catch(() => null);
      if (!res.ok) throw new Error(body?.detail || "Failed to update dispatch user");
      setInfo("Dispatch user updated.");
      await loadData();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Failed to update dispatch user");
      throw reason;
    }
  }

  async function deleteDispatchUser(dispatchUser: AppUser) {
    if (!window.confirm(`Delete ${dispatchUser.name}? This cannot be undone.`)) return;
    setError(""); setInfo("");
    try {
      const res = await fetch(`${API_BASE}/api/users/dispatchers/${dispatchUser.id}`, { method: "DELETE", headers: authHeaders(token) });
      const body = await res.json().catch(() => null);
      if (!res.ok) throw new Error(body?.detail || "Failed to delete dispatch user");
      setInfo("Dispatch user deleted.");
      await loadData();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Failed to delete dispatch user"); }
  }

  // The totals cards and the company breakdown, as the page shows them, and the filters they are for.
  function summarySheet(): ExcelSheet {
    const summaryRow = (name: string, item: typeof calendarMoneySummary) => [
      name, item.leadCount, cents(item.estimatedTotal), cents(item.paymentsTotal), item.paymentsPercent / 100,
      cents(item.remainingTotal), item.remainingPercent / 100,
    ];
    const names = dispatchCompanies.filter((company) => selectedDispatchCompanyIds.includes(company.id)).map((company) => company.name);
    return {
      title: "Summary",
      columns: [
        { header: "Company" }, { header: "Leads", kind: "number", width: 8 }, { header: "Estimated total", kind: "money", width: 16 },
        { header: "Payments", kind: "money", width: 14 }, { header: "Payments %", kind: "percent", width: 12 },
        { header: "Remaining", kind: "money", width: 14 }, { header: "Remaining %", kind: "percent", width: 12 },
      ],
      rows: calendarMoneySummary.companies.map((company) => summaryRow(company.companyName, { ...company, companies: [] })),
      totals: summaryRow("Total", calendarMoneySummary),
      notes: [
        dateRange ? `Dates: ${dateRange.from} to ${dateRange.to}` : `Month: ${dispatchMonth.toLocaleString(undefined, { month: "long", year: "numeric" })}`,
        `Companies: ${names.length === dispatchCompanies.length ? "All" : names.join(", ") || "None"}`,
      ],
    };
  }

  if (showCalendar) {
    return (
      <div style={{ padding: "20px 24px", overflow: "auto", height: "calc(100vh - 52px)", boxSizing: "border-box" }}>
        <h1 style={{ fontSize: 20, color: "#032d60", fontWeight: 700, marginBottom: 4 }}>{isForeman ? "My Jobs Calendar" : "Dispatcher Calender"}</h1>
        <p style={{ marginTop: 4, marginBottom: 16, color: "#706e6b" }}>
          {isForeman ? "Only jobs assigned to you are shown." : "Jobs grouped by booked move date for all checked companies in the selected dates."}
        </p>
        <CalendarDateRange key={`${monthKey(dispatchMonth)}:${dateRange?.from || ""}:${dateRange?.to || ""}`} value={dateRange} month={dispatchMonth} onChange={range => {
        setDateRange(range);
        if (range) setDispatchMonth(new Date(`${range.from.slice(0, 7)}-01T00:00:00`));
      }} />

        {calendarError ? <p style={{ marginBottom: 10, color: "#ba0517", fontSize: 13 }}>{calendarError}</p> : null}
        {daySettingsError ? <p style={{ marginBottom: 10, color: "#ba0517", fontSize: 13 }}>{daySettingsError}</p> : null}

        {!calendarLoading && dispatchCompanies.length > 0 ? (
          <div style={{ marginBottom: 12, display: "grid", gap: 8 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
              <div style={{ fontSize: 12, color: "#475569", fontWeight: 700 }}>Companies</div>
              <div style={{ fontSize: 12, color: "#334155", fontWeight: 600 }}>
                Total leads {dateRange ? "in date range" : "this month"}: {totalLeadCount} ({calendarJobs.length} jobs)
                {selectedDispatchCompanyIds.length > 0 && selectedDispatchCompanyIds.length !== dispatchCompanies.length
                  ? ` • Showing ${filteredLeadCount} leads (${filteredCalendarJobs.length} jobs)`
                  : ""}
              </div>
            </div>
            <div className="mobile-filter-rail" style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              <button
                className="slds-button mobile-filter-pill"
                type="button"
                onClick={() => {
                  const allIds = dispatchCompanies.map((c) => c.id);
                  const isAllSelected = selectedDispatchCompanyIds.length > 0 && selectedDispatchCompanyIds.length === dispatchCompanies.length;
                  setSelectedDispatchCompanyIds(isAllSelected ? [] : allIds);
                }}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  border: selectedDispatchCompanyIds.length > 0 && selectedDispatchCompanyIds.length === dispatchCompanies.length
                    ? "1px solid #0f766e"
                    : "1px solid #cbd5e1",
                  background: selectedDispatchCompanyIds.length > 0 && selectedDispatchCompanyIds.length === dispatchCompanies.length
                    ? "#ccfbf1"
                    : "#fff",
                  color: selectedDispatchCompanyIds.length > 0 && selectedDispatchCompanyIds.length === dispatchCompanies.length
                    ? "#115e59"
                    : "#334155",
                  borderRadius: 999,
                  padding: "5px 10px",
                  fontSize: 12,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                <span style={{ width: 8, height: 8, borderRadius: 999, background: "#0f766e", display: "inline-block" }} />
                <span style={{ display: "grid", lineHeight: 1.15, textAlign: "left" }}>
                  <span>All ({calendarJobs.length})</span>
                  <span className="mobile-filter-secondary" style={{ fontSize: 11, fontWeight: 700 }}>{formatMoney(monthlyEstimatedAll)}</span>
                </span>
              </button>
              {dispatchCompanies.map((company) => {
                const checked = selectedDispatchCompanyIds.includes(company.id);
                const monthlyCount = monthlyJobsByCompanyId.get(company.id) || 0;
                const monthlyEstimated = monthlyEstimatedByCompanyId.get(company.id) || 0;
                const tone = toneForCompanyColor(company.color, company.name);
                return (
                  <button
                    className="slds-button mobile-filter-pill"
                    type="button"
                    key={company.id}
                    onClick={() => {
                      setSelectedDispatchCompanyIds((prev) =>
                        checked ? prev.filter((id) => id !== company.id) : [...prev, company.id]
                      );
                    }}
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 6,
                      border: checked ? `1px solid ${tone.border}` : "1px solid #cbd5e1",
                      background: checked ? tone.tint : "#fff",
                      color: checked ? tone.text : "#334155",
                      borderRadius: 999,
                      padding: "5px 10px",
                      fontSize: 12,
                      fontWeight: checked ? 700 : 600,
                      cursor: "pointer",
                    }}
                    aria-pressed={checked}
                    title={company.name}
                  >
                    <span style={{ width: 8, height: 8, borderRadius: 999, background: tone.border, display: "inline-block" }} />
                    <span style={{ display: "grid", lineHeight: 1.15, textAlign: "left" }}>
                      <span>{company.name} ({monthlyCount})</span>
                      <span className="mobile-filter-secondary" style={{ fontSize: 11, fontWeight: 700 }}>{formatMoney(monthlyEstimated)}</span>
                    </span>
                  </button>
                );
              })}
            </div>
            <div style={{ fontSize: 11, color: "#64748b" }}>
              Day settings default to the current company filter. If multiple companies are checked, save applies to all selected companies.
            </div>

            <button
              type="button"
              className="slds-button mobile-totals-toggle"
              aria-expanded={mobileSummaryExpanded}
              onClick={() => setMobileSummaryExpanded((expanded) => !expanded)}
            >
              <span className="mobile-totals-summary">
                <strong>Totals</strong>
                <span>{calendarMoneySummary.leadCount} leads · {formatMoney(calendarMoneySummary.estimatedTotal)}</span>
              </span>
              <span>{mobileSummaryExpanded ? "Hide ▴" : "Show ▾"}</span>
            </button>
            <div className={`calendar-summary-totals${mobileSummaryExpanded ? " mobile-summary-visible" : ""}`} style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 10, marginTop: 4 }}>
              <div style={{ border: "1px solid #cbd5e1", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(135deg, #eff6ff 0%, #ffffff 100%)" }}>
                <div style={{ fontSize: 11, fontWeight: 800, color: "#1d4ed8", textTransform: "uppercase", letterSpacing: "0.05em" }}>Estimated Total</div>
                <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(calendarMoneySummary.estimatedTotal)}</div>
                <div style={{ marginTop: 4, fontSize: 12, color: "#475569" }}>{calendarMoneySummary.leadCount} lead{calendarMoneySummary.leadCount === 1 ? "" : "s"}</div>
              </div>
              <div style={{ border: "1px solid #bbf7d0", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(135deg, #f0fdf4 0%, #ffffff 100%)" }}>
                <div style={{ fontSize: 11, fontWeight: 800, color: "#15803d", textTransform: "uppercase", letterSpacing: "0.05em" }}>Payments</div>
                <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(calendarMoneySummary.paymentsTotal)}</div>
                <div style={{ marginTop: 4, fontSize: 12, color: "#166534" }}>{formatPercent(calendarMoneySummary.paymentsPercent)}</div>
              </div>
              <div style={{ border: "1px solid #fde68a", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(135deg, #fffbeb 0%, #ffffff 100%)" }}>
                <div style={{ fontSize: 11, fontWeight: 800, color: "#b45309", textTransform: "uppercase", letterSpacing: "0.05em" }}>Remaining</div>
                <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(calendarMoneySummary.remainingTotal)}</div>
                <div style={{ marginTop: 4, fontSize: 12, color: "#92400e" }}>{formatPercent(calendarMoneySummary.remainingPercent)}</div>
              </div>
            </div>

            <div style={{ border: "1px solid #dbe4ef", borderRadius: 14, background: "#fff", overflow: "hidden" }}>
              <button className="slds-button"
                type="button"
                onClick={() => setTotalsExpanded((prev) => !prev)}
                style={{ width: "100%", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, border: "none", background: "#f8fafc", padding: "12px 14px", cursor: "pointer", textAlign: "left" }}
              >
                <div>
                  <div style={{ fontSize: 12, fontWeight: 800, color: "#0f172a" }}>Company Breakdown</div>
                  <div style={{ fontSize: 11, color: "#64748b" }}>Totals for currently selected companies</div>
                </div>
                <div style={{ fontSize: 12, fontWeight: 700, color: "#334155" }}>{totalsExpanded ? "Hide" : "Show"}</div>
              </button>
              {totalsExpanded ? (
                <div style={{ padding: 12, display: "grid", gap: 8 }}>
                  {calendarMoneySummary.companies.length === 0 ? (
                    <div style={{ fontSize: 12, color: "#64748b" }}>No companies selected.</div>
                  ) : calendarMoneySummary.companies.map((company) => {
                    const tone = toneForCompanyColor(company.companyColor, company.companyName);
                    return (
                      <div key={company.companyId} style={{ border: `1px solid ${tone.border}`, background: tone.tint, borderRadius: 12, padding: 12, display: "grid", gap: 6 }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                          <div style={{ fontSize: 13, fontWeight: 800, color: tone.text }}>{company.companyName}</div>
                          <div style={{ fontSize: 11, color: tone.text }}>{company.leadCount} lead{company.leadCount === 1 ? "" : "s"}</div>
                        </div>
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: 8 }}>
                          <div style={{ fontSize: 12, color: "#334155" }}>Estimated: <strong>{formatMoney(company.estimatedTotal)}</strong></div>
                          <div style={{ fontSize: 12, color: "#166534" }}>Payments: <strong>{formatMoney(company.paymentsTotal)}</strong> ({formatPercent(company.paymentsPercent)})</div>
                          <div style={{ fontSize: 12, color: "#92400e" }}>Remaining: <strong>{formatMoney(company.remainingTotal)}</strong> ({formatPercent(company.remainingPercent)})</div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : null}
            </div>
          </div>
        ) : null}

        {calendarLoading ? <p style={{ color: "#3e3e3c", fontSize: 13 }}>Loading calender...</p> : null}

        {!calendarLoading && dispatchCompanies.length === 0 ? (
          <div style={{ border: "1px solid #dddbda", borderRadius: 4, background: "#fff", padding: 14 }}>
            <p style={{ margin: 0, color: "#3e3e3c", fontSize: 13 }}>
              No companies are assigned to your dispatch user yet.
            </p>
          </div>
        ) : null}

        <div ref={jobSearchRef} style={{ marginBottom: 12, maxWidth: 520, position: "relative" }}>
          <label style={{ display: "grid", gap: 4, fontSize: 12, color: "#475569", fontWeight: 600 }}>
            Search dispatch jobs
            <input
              value={jobSearch}
              onChange={(e) => {
                setJobSearch(e.target.value);
                setJobSearchOpen(true);
              }}
              onFocus={() => setJobSearchOpen(true)}
              placeholder="Search jobs by name, lead id, zip, or SmartMoving id..."
              style={inputStyle}
            />
          </label>
          {jobSearchLoading ? <div style={{ marginTop: 4, fontSize: 12, color: "#64748b" }}>Searching...</div> : null}
          {jobSearchError ? <div style={{ marginTop: 4, fontSize: 12, color: "#ba0517" }}>{jobSearchError}</div> : null}
          {jobSearchOpen && jobSearch.trim().length >= 2 ? (
            <div
              style={{
                position: "absolute",
                top: "calc(100% + 4px)",
                left: 0,
                right: 0,
                zIndex: 30,
                background: "#fff",
                border: "1px solid #cbd5e1",
                borderRadius: 6,
                boxShadow: "0 12px 24px rgba(15,23,42,.12)",
                maxHeight: 320,
                overflowY: "auto",
              }}
            >
              {jobSearchResults.length === 0 && !jobSearchLoading ? (
                <div style={{ padding: 10, fontSize: 13, color: "#64748b" }}>No jobs found.</div>
              ) : null}
              {jobSearchResults.map((job) => (
                <button className="slds-button"
                  key={job.id}
                  type="button"
                  onClick={() => selectDispatchJob(job)}
                  style={{
                    width: "100%",
                    display: "grid",
                    gap: 2,
                    textAlign: "left",
                    border: "none",
                    background: "#fff",
                    padding: "10px 12px",
                    cursor: "pointer",
                    borderBottom: "1px solid #e2e8f0",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                    <strong style={{ fontSize: 13, color: "#0f172a" }}>{job.full_name || "Unnamed"}</strong>
                    <span style={{ fontSize: 11, color: "#475569", fontWeight: 600 }}>{job.move_date}</span>
                  </div>
                  <div style={{ fontSize: 12, color: "#334155" }}>
                    {job.company_name || "Company"} • {job.pickup_zip || "?"} → {job.delivery_zip || "?"}
                  </div>
                  <div style={{ fontSize: 11, color: "#64748b" }}>
                    {job.leadgen_id ? `Lead ${job.leadgen_id} • ` : ""}{job.status || "booked"}
                  </div>
                </button>
              ))}
            </div>
          ) : null}
        </div>

        {selectedDispatchCompanyIds.length > 0 ? (
          <CompanyCalendar
            companyName={selectedDispatchCompanyIds.length === dispatchCompanies.length
              ? "All Companies"
              : selectedDispatchCompanyIds.length === 1
                ? (dispatchCompanies.find((c) => c.id === selectedDispatchCompanyIds[0])?.name || "Company")
                : `${selectedDispatchCompanyIds.length} Companies`}
            daySettingCompanies={isForeman ? [] : dispatchCompanies.filter((c) => selectedDispatchCompanyIds.includes(c.id))}
            jobs={calendarGridJobs}
            daySettings={daySettings}
            viewDate={dispatchMonth}
            shortRange={getUiMode() === "aurora" ? rangeDays(dateRange) : null}
            selectedJobId={selectedJobId}
            onPrevMonth={() => setDispatchMonth((d) => new Date(d.getFullYear(), d.getMonth() - 1, 1))}
            onNextMonth={() => setDispatchMonth((d) => new Date(d.getFullYear(), d.getMonth() + 1, 1))}
            onLoadDaySetting={loadDispatchCalendarDaySettingForCompany}
            onSaveDaySetting={saveDispatchCalendarDaySettingForCompany}
            summarySheet={summarySheet}
          />
        ) : null}
      </div>
    );
  }

  if (showManage && !isAdmin) {
    return (
      <div style={{ padding: "20px 24px" }}>
        <h1 style={{ fontSize: 20, color: "#032d60", marginBottom: 8 }}>Dispatcher Setup</h1>
        <p style={{ color: "#ba0517" }}>You do not have access to this page.</p>
      </div>
    );
  }

  if (!showManage) {
    return (
      <div style={{ padding: "20px 24px" }}>
        <h1 style={{ fontSize: 20, color: "#032d60", marginBottom: 8 }}>Dispatcher Page</h1>
        <p style={{ color: "#ba0517" }}>Unknown dispatch page mode.</p>
      </div>
    );
  }

  return (
    <div className="user-setup-page" style={{ padding: "20px 24px", overflow: "auto", height: "calc(100vh - 52px)", boxSizing: "border-box" }}>
      <h1 style={{ fontSize: 20, color: "#032d60", fontWeight: 700, marginBottom: 4 }}>Dispatcher Setup</h1>
      <p style={{ marginTop: 4, marginBottom: 16, color: "#706e6b" }}>
        Create dispatch users and map them to the companies they can access.
      </p>

      <div className="user-setup-create-card" style={{ border: "1px solid #dddbda", borderRadius: 4, padding: 16, background: "#fff", boxShadow: "0 1px 2px rgba(0,0,0,.06)", marginBottom: 14 }}>
        <h2 style={sectionHeader}>Create Dispatch User</h2>
        <div className="dispatch-user-create-grid">
          <label style={fieldLabel}>
            Name
            <input value={name} onChange={(e) => setName(e.target.value)} style={inputStyle} />
          </label>
          <label style={fieldLabel}>
            Email
            <input type="email" name="new-dispatch-email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} style={inputStyle} />
          </label>
          <label style={fieldLabel}>
            Phone (optional)
            <input type="tel" name="new-dispatch-phone" autoComplete="off" value={phone} onChange={(e) => setPhone(e.target.value)} style={inputStyle} />
          </label>
          <label className="dispatch-password-field" style={fieldLabel}>
            Temporary Password
            <div style={{ display: "grid", gap: 4 }}>
              <div className="dispatch-password-controls">
                <input
                  type={showPassword ? "text" : "password"}
                  name="new-dispatch-password"
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  style={{ ...inputStyle, flex: 1, minWidth: 0, height: 34 }}
                />
                <button className="slds-button"
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  style={{ border: "1px solid #dddbda", background: "#fff", borderRadius: 4, padding: "0 10px", fontSize: 12, height: 34 }}
                >
                  {showPassword ? "Hide" : "Show"}
                </button>
                <button className="slds-button"
                  type="button"
                  onClick={() => void copyPassword()}
                  disabled={!password}
                  style={{ border: "1px solid #dddbda", background: "#fff", borderRadius: 4, padding: "0 10px", fontSize: 12, height: 34 }}
                >
                  Copy
                </button>
              </div>
              <span style={{ display: "block", width: "100%", marginTop: 0, fontSize: 11, lineHeight: 1.35, color: "#706e6b", paddingLeft: 10 }}>
                This is the password the dispatch user will use for first login.
              </span>
            </div>
          </label>
        </div>

        <div style={{ marginTop: 12 }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: "#3e3e3c", marginBottom: 6 }}>Assign Companies</div>
          <div className="user-access-summary">
            <div>
              <strong>{selectedCompanyIds.length === 0 ? "No companies selected" : `${selectedCompanyIds.length} selected`}</strong>
              <span>{selectedCompanyIds.length === 0 ? "Choose the companies this dispatcher can access" : "Access limited to selected companies"}</span>
            </div>
            <button className="slds-button" type="button" onClick={() => setShowInitialCompanyPicker((open) => !open)}>
              {showInitialCompanyPicker ? "Done" : "Choose companies"}
            </button>
          </div>
          {showInitialCompanyPicker ? <div className="user-access-picker" style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {companies.map((company) => {
              const checked = selectedCompanyIds.includes(company.id);
              return (
                <button className="slds-button"
                  type="button"
                  key={company.id}
                  onClick={() => toggleCompany(company.id)}
                  style={{
                    border: checked ? "1px solid #0176d3" : "1px solid #c9c7c5",
                    background: checked ? "#eaf5fe" : "#fff",
                    color: checked ? "#014486" : "#3e3e3c",
                    borderRadius: 16,
                    padding: "5px 10px",
                    fontSize: 12,
                  }}
                >
                  {company.name}
                </button>
              );
            })}
          </div> : null}
        </div>

        <div style={{ marginTop: 14 }}>
          <button className="slds-button"
            type="button"
            onClick={createDispatchUser}
            disabled={saving}
            style={{ border: "none", background: saving ? "#5a9fd4" : "#0176d3", color: "#fff", borderRadius: 4, padding: "8px 14px", fontWeight: 600 }}
          >
            {saving ? "Creating..." : "Create Dispatch User"}
          </button>
        </div>
      </div>

      {error ? <p style={{ marginBottom: 10, color: "#ba0517", fontSize: 13 }}>{error}</p> : null}
      {info ? <p style={{ marginBottom: 10, color: "#2e844a", fontSize: 13 }}>{info}</p> : null}

      <div className="user-setup-list" style={{ border: "1px solid #dddbda", borderRadius: 4, overflow: "auto", background: "#fff", boxShadow: "0 1px 2px rgba(0,0,0,.06)" }}>
        <table className="user-setup-table" style={{ width: "100%", borderCollapse: "collapse", minWidth: 900 }}>
          <thead>
            <tr>
              <th style={th}>Name</th>
              <th style={th}>Email</th>
              <th style={th}>Phone</th>
              <th style={th}>Companies</th>
              <th style={th}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td style={td} colSpan={5}>Loading...</td>
              </tr>
            ) : null}
            {!loading && dispatchUsers.length === 0 ? (
              <tr>
                <td style={td} colSpan={5}>No dispatch users yet.</td>
              </tr>
            ) : null}

            {!loading && dispatchUsers.map((dispatchUser) => (
              <DispatchRow
                key={dispatchUser.id}
                dispatchUser={dispatchUser}
                companies={companies}
                onAssign={assignCompany}
                onUnassign={unassignCompany}
                onUpdate={updateDispatchUser}
                onDelete={deleteDispatchUser}
              />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function CompanyCalendar({
  companyName,
  daySettingCompanies,
  jobs,
  daySettings,
  viewDate,
  shortRange,
  selectedJobId,
  onPrevMonth,
  onNextMonth,
  onLoadDaySetting,
  onSaveDaySetting,
  summarySheet,
}: {
  companyName: string;
  daySettingCompanies: Company[];
  jobs: LeadJob[];
  daySettings: Record<string, DispatchCalendarDaySetting>;
  viewDate: Date;
  shortRange?: string[] | null;
  selectedJobId: string;
  onPrevMonth: () => void;
  onNextMonth: () => void;
  onLoadDaySetting: (companyId: string, dayDate: string, month: Date) => Promise<DispatchCalendarDaySetting | null>;
  onSaveDaySetting: (companyId: string, dayDate: string, isFull: boolean, note: string) => Promise<DispatchCalendarDaySetting | null>;
  // The Excel file's Summary sheet: the totals above the calendar and the filters they are for.
  summarySheet: () => ExcelSheet;
}) {
  const location = useLocation();
  const dark = useIsDarkTheme(); // company tints are computed per theme
  const [jobPanelDay, setJobPanelDay] = useState<number | null>(null);
  const [panelCompanyId, setPanelCompanyId] = useState("");
  const [panelNote, setPanelNote] = useState("");
  const [panelIsFull, setPanelIsFull] = useState(false);
  const [panelLoading, setPanelLoading] = useState(false);
  const [panelSaving, setPanelSaving] = useState(false);
  const [panelError, setPanelError] = useState("");
  const [mobileSelectedDay, setMobileSelectedDay] = useState(() => new Date().getDate());
  const [mobileMonthExpanded, setMobileMonthExpanded] = useState(false);
  const mobileDateRailRef = useRef<HTMLDivElement | null>(null);
  const year = viewDate.getFullYear();
  const month = viewDate.getMonth();
  const firstWeekday = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const monthLabel = viewDate.toLocaleString(undefined, { month: "long", year: "numeric" });
  useEffect(() => {
    const now = new Date();
    setMobileSelectedDay(
      now.getFullYear() === year && now.getMonth() === month ? now.getDate() : 1,
    );
  }, [year, month]);
  useEffect(() => {
    const selectedButton = mobileDateRailRef.current?.querySelector<HTMLElement>(
      `[data-mobile-day="${mobileSelectedDay}"]`,
    );
    selectedButton?.scrollIntoView({ behavior: "auto", block: "nearest", inline: "center" });
  }, [mobileSelectedDay, year, month]);
  const dispatchBackState = useMemo(
    () => ({
      backTo: `${location.pathname}${location.search}`,
      backLabel: "← Back to Calendar",
      backOrigin: "dispatch-calendar",
    }),
    [location.pathname, location.search]
  );

  const companyStyles = useMemo(() => {
    const uniqueCompanies = new Map<string, { name: string; tone: CompanyTone }>();
    const sortedJobs = [...jobs].sort((left, right) => {
      const leftName = (left.company_name || "").toLowerCase();
      const rightName = (right.company_name || "").toLowerCase();
      if (leftName !== rightName) return leftName.localeCompare(rightName);
      return companyKeyForJob(left).localeCompare(companyKeyForJob(right));
    });

    for (const job of sortedJobs) {
      const key = companyKeyForJob(job);
      if (uniqueCompanies.has(key)) continue;
      const tone = toneForCompanyColor(job.company_color, job.company_name);
      uniqueCompanies.set(key, { name: job.company_name || "Company", tone });
    }

    return uniqueCompanies;
  }, [jobs, dark]);

  function getCompanyTone(job: LeadJob): CompanyTone {
    const key = companyKeyForJob(job);
    return companyStyles.get(key)?.tone || toneForCompanyColor(job.company_color, job.company_name);
  }

  const dispatchJobChip = (job: LeadJob) => jobBar(job, false, false);
  // A job on the calendar; before/after: it goes on past the week's or month's edge there (square corners).
  const jobBar = (job: LeadJob, before: boolean, after: boolean, compact = false) => (
    <Link
      key={job.id}
      to={`/leads/${job.lead_id || job.id}?job_id=${encodeURIComponent(job.id)}`}
      state={dispatchBackState}
      data-company-key={companyKeyForJob(job)}
      style={{
        display: "block",
        fontSize: 11,
        color: getCompanyTone(job).text,
        textDecoration: "none",
        background: job.id === selectedJobId ? "#f8fafc" : getCompanyTone(job).tint,
        border: `1px solid ${job.id === selectedJobId ? "#2563eb" : getCompanyTone(job).border}`,
        borderRadius: `${before ? 0 : 4}px ${after ? 0 : 4}px ${after ? 0 : 4}px ${before ? 0 : 4}px`,
        padding: compact ? "2px 5px" : "4px 5px",
        overflow: "hidden",
        boxShadow: job.id === selectedJobId ? "0 0 0 1px rgba(37, 99, 235, 0.2)" : undefined,
      }}
      title={compact ? undefined : `${job.full_name} • ${job.pickup_zip || "?"} -> ${job.delivery_zip || "?"} • ${job.status}`}
    >
      {compact ? <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
        <span style={{ fontWeight: 600 }}>{job.full_name}</span>{" · "}<span style={{ fontWeight: 700 }}>{job.company_name || "Unknown company"}</span>
      </div> : <>
      <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontWeight: 600 }}>{job.full_name}</div>
      <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: getCompanyTone(job).text, fontWeight: 700 }}>{job.company_name || "Unknown company"}</div>
      <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "#475569" }}>{job.pickup_zip || "?"}{" -> "}{job.delivery_zip || "?"}</div>
      <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: job.id === selectedJobId ? "#1d4ed8" : getCompanyTone(job).text }}>{formatJobVolumeWeight(job)}</div>
      <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "#475569", fontSize: 11 }}>{job.number}</div>
      {job.price != null ? <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "#0f766e" }}>${job.price.toFixed(2)}</div> : null}
      </>}
    </Link>
  );

  // New look: Today / Next 7 days show only those days instead of the whole month.
  // Each job shows on every day of its pickup window: from the move date to the window's end (the move date alone,
  // unless a range is set).
  const jobDays = (job: LeadJob): Date[] => {
    const parsed = parseCalendarDate(job.move_date);
    if (!parsed) return [];
    const end = parseCalendarDate(job.pickup_window_end || "");
    const days = [parsed];
    const last = end && end > parsed ? end : parsed;
    while (days.length < 60 && days[days.length - 1] < last) {
      const day = days[days.length - 1];
      days.push(new Date(day.getFullYear(), day.getMonth(), day.getDate() + 1));
    }
    return days;
  };
  const jobsByDate = new Map<string, LeadJob[]>();
  for (const job of jobs) {
    for (const date of jobDays(job)) {
      const key = dayKey(date);
      jobsByDate.set(key, [...(jobsByDate.get(key) || []), job]);
    }
  }

  const jobsByDay = new Map<number, LeadJob[]>();
  for (const job of jobs) {
    for (const date of jobDays(job)) {
      if (date.getFullYear() !== year || date.getMonth() !== month) continue;
      const day = date.getDate();
      const bucket = jobsByDay.get(day) || [];
      bucket.push(job);
      jobsByDay.set(day, bucket);
    }
  }

  // The month grid, week by week: each job is one bar over its days in the week (two days: the move date and the day
  // after), in lanes like Google Calendar. The first three lanes show full cards; the ones below are one line each,
  // their full card on hover.
  type Bar = { job: LeadJob; start: number; span: number; lane: number; before: boolean; after: boolean };
  const monthWeeks = (() => {
    const weekCount = Math.ceil((firstWeekday + daysInMonth) / 7);
    const weekOf = (day: number) => Math.floor((firstWeekday + day - 1) / 7);
    const weeks = Array.from({ length: weekCount }, (_, week) => ({
      days: Array.from({ length: 7 }, (_, col) => { const day = week * 7 + col - firstWeekday + 1; return day >= 1 && day <= daysInMonth ? day : null; }),
      bars: [] as Bar[], lanes: 0,
    }));
    for (const job of jobs) {
      const all = jobDays(job);
      const inView = (date: Date) => date.getFullYear() === year && date.getMonth() === month;
      const days = all.filter(inView).map((date) => date.getDate());
      let index = 0;
      while (index < days.length) {
        const first = days[index];
        let span = 1;
        while (index + span < days.length && weekOf(days[index + span]) === weekOf(first)) span += 1;
        const last = days[index + span - 1];
        weeks[weekOf(first)].bars.push({ job, start: (firstWeekday + first - 1) % 7, span, lane: 0,
          before: !(inView(all[0]) && all[0].getDate() === first),
          after: !(inView(all[all.length - 1]) && all[all.length - 1].getDate() === last) });
        index += span;
      }
    }
    for (const week of weeks) {
      // Longer bars first on the same day, as Google Calendar; each takes the first lane free on all its days.
      week.bars.sort((a, b) => a.start - b.start || b.span - a.span);
      const taken: boolean[][] = [];
      for (const bar of week.bars) {
        let lane = 0;
        while ((taken[lane] || []).slice(bar.start, bar.start + bar.span).some(Boolean)) lane += 1;
        taken[lane] = taken[lane] || [];
        for (let col = bar.start; col < bar.start + bar.span; col += 1) taken[lane][col] = true;
        bar.lane = lane;
      }
      week.lanes = taken.length;
    }
    return weeks;
  })();

  // The jobs the calendar shows, day by day, with the same filters, as on their cards.
  function calendarFile(): ExcelFile {
    const days = shortRange
      ? shortRange.map((key) => [key, jobsByDate.get(key) || []] as const)
      : Array.from({ length: daysInMonth }, (_, index) => [dayKey(new Date(year, month, index + 1)), jobsByDay.get(index + 1) || []] as const);
    // The estimate and payments are the lead's: on its first job's row only, so a lead with two jobs is counted once.
    const counted = new Set<string>();
    const totals = { price: 0, estimated: 0, payments: 0 };
    // The file lists each job once, on its move date (the calendar also shows it the day after).
    const onMoveDate = (day: string, job: LeadJob) => { const parsed = parseCalendarDate(job.move_date); return !!parsed && dayKey(parsed) === day; };
    const rows = days.flatMap(([day, dayJobs]) => dayJobs.filter((job) => onMoveDate(day, job)).map((job) => {
      const first = !counted.has(job.lead_id || job.id);
      counted.add(job.lead_id || job.id);
      const estimated = Number(job.estimatedTotal?.finalTotal || 0);
      const payments = (job.payments || []).reduce((sum, payment) => sum + Number(payment.amount || 0), 0);
      totals.price += job.price || 0;
      if (first) { totals.estimated += estimated; totals.payments += payments; }
      return [
        day, job.full_name, job.company_name || "Unknown company", job.pickup_zip, job.delivery_zip,
        typeof job.volume === "number" && Number.isFinite(job.volume) ? Math.round(job.volume) : null,
        typeof job.weight === "number" && Number.isFinite(job.weight) ? Math.round(job.weight) : null,
        job.number, job.price ?? null,
        first ? cents(estimated) : null, first ? cents(payments) : null, first ? cents(estimated - payments) : null,
      ];
    }));
    return { fileName: `dispatch-calendar-${shortRange ? `${shortRange[0]}-to-${shortRange[shortRange.length - 1]}` : monthKey(viewDate)}.xlsx`, sheets: [summarySheet(), { title: "Jobs", columns: [
      { header: "Move date", kind: "date", width: 12 }, { header: "Client" }, { header: "Company" }, { header: "Pickup" }, { header: "Delivery" },
      { header: "Cuft", kind: "number", width: 10 }, { header: "Weight", kind: "number", width: 10 }, { header: "Job number" }, { header: "Price", kind: "money", width: 14 },
      { header: "Estimated total", kind: "money", width: 16 }, { header: "Payments", kind: "money", width: 14 }, { header: "Remaining", kind: "money", width: 14 },
    ], rows, totals: ["Total", `${counted.size} lead${counted.size === 1 ? "" : "s"}, ${rows.length} job${rows.length === 1 ? "" : "s"}`, "", "", "", "", "", "",
      cents(totals.price), cents(totals.estimated), cents(totals.payments), cents(totals.estimated - totals.payments)] }] };
  }

  const panelDayJobs = useMemo(() => {
    const base = jobPanelDay == null ? [] : (jobsByDay.get(jobPanelDay) || []);
    return [...base].sort((left, right) => {
      const leftCompany = (left.company_name || "").trim().toLowerCase() || "zzz";
      const rightCompany = (right.company_name || "").trim().toLowerCase() || "zzz";
      if (leftCompany !== rightCompany) return leftCompany.localeCompare(rightCompany);

      const leftName = (left.full_name || "").toLowerCase();
      const rightName = (right.full_name || "").toLowerCase();
      if (leftName !== rightName) return leftName.localeCompare(rightName);

      return String(left.id || "").localeCompare(String(right.id || ""));
    });
  }, [jobPanelDay, jobsByDay]);
  const panelDayCompanyGroups = useMemo(() => {
    const map = new Map<string, LeadJob[]>();
    for (const job of panelDayJobs) {
      const key = String(job.company_name || "Unknown company").trim() || "Unknown company";
      const bucket = map.get(key) || [];
      bucket.push(job);
      map.set(key, bucket);
    }
    return [...map.entries()].map(([companyName, jobs]) => ({ companyName, jobs }));
  }, [panelDayJobs]);

  useEffect(() => {
    if (!selectedJobId) return;
    const selectedJob = jobs.find((job) => job.id === selectedJobId);
    if (!selectedJob) return;
    const parsed = parseCalendarDate(selectedJob.move_date);
    if (!parsed || parsed.getFullYear() !== year || parsed.getMonth() !== month) return;
    const day = parsed.getDate();
    const dayJobs = jobsByDay.get(day) || [];
    if (dayJobs.some((job) => job.id === selectedJobId)) {
      return;
    }
  }, [jobs, selectedJobId, year, month]);

  function dayDateKey(day: number): string {
    return `${year}-${String(month + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
  }

  function defaultPanelCompanyId(): string {
    if (daySettingCompanies.length === 1) return daySettingCompanies[0].id;
    if (daySettingCompanies.length > 1) return ALL_SELECTED_COMPANIES_VALUE;
    return "";
  }

  function openDayPanel(day: number, preferredCompanyId = "") {
    const dayJobs = jobsByDay.get(day) || [];
    const fallbackCompanyId = defaultPanelCompanyId();
    if (fallbackCompanyId === ALL_SELECTED_COMPANIES_VALUE) {
      setPanelCompanyId(ALL_SELECTED_COMPANIES_VALUE);
      setPanelError("");
      setJobPanelDay(day);
      return;
    }
    const preferred = preferredCompanyId && (
      preferredCompanyId === ALL_SELECTED_COMPANIES_VALUE
      || daySettingCompanies.some((company) => company.id === preferredCompanyId)
    )
      ? preferredCompanyId
      : "";
    const dayMatchedCompanyId = daySettingCompanies.find((company) =>
      dayJobs.some((job) => String(job.company_id || "") === company.id)
    )?.id || "";
    setPanelCompanyId(preferred || dayMatchedCompanyId || fallbackCompanyId);
    setPanelError("");
    setJobPanelDay(day);
  }

  function openRangeDay(key: string) {
    const date = new Date(`${key}T00:00:00`);
    const monthDelta = (date.getFullYear() - year) * 12 + (date.getMonth() - month);
    if (monthDelta === 0) {
      openDayPanel(date.getDate());
      return;
    }
    if (monthDelta < 0) onPrevMonth();
    else onNextMonth();
    setPanelCompanyId(defaultPanelCompanyId());
    setPanelError("");
    setJobPanelDay(date.getDate());
  }

  const rangeDayTools = (key: string) => {
    const setting = daySettings[key];
    return (
      <>
        {setting?.is_full ? <span className="aur-range-flag">Full</span> : null}
        <button className="slds-button aur-range-tool" type="button" onClick={() => openRangeDay(key)} title="Open day panel" aria-label="Open day panel">
          <NoteIcon active={Boolean(setting?.note)} />
        </button>
        {setting?.note ? <p className="aur-range-note" title={setting.note}>{setting.note}</p> : null}
      </>
    );
  };

  function closeDayPanel() {
    if (panelSaving) return;
    setJobPanelDay(null);
    setPanelError("");
  }

  function shiftDispatchDayPanel(deltaDays: number) {
    if (jobPanelDay == null) return;
    const nextDate = new Date(year, month, jobPanelDay + deltaDays);
    const monthDelta = (nextDate.getFullYear() - year) * 12 + (nextDate.getMonth() - month);
    if (monthDelta < 0) {
      onPrevMonth();
    } else if (monthDelta > 0) {
      onNextMonth();
    }
    setJobPanelDay(nextDate.getDate());
    setPanelError("");
  }

  async function saveDayPanelSetting() {
    if (jobPanelDay == null) return;
    if (!panelCompanyId) {
      setPanelError("Select a company first.");
      return;
    }
    setPanelSaving(true);
    setPanelError("");
    try {
      const dayKey = dayDateKey(jobPanelDay);
      if (panelCompanyId === ALL_SELECTED_COMPANIES_VALUE) {
        await Promise.all(daySettingCompanies.map((company) => onSaveDaySetting(company.id, dayKey, panelIsFull, panelNote)));
      } else {
        const saved = await onSaveDaySetting(panelCompanyId, dayKey, panelIsFull, panelNote);
        setPanelIsFull(Boolean(saved?.is_full));
        setPanelNote(saved?.note || "");
      }
    } catch (err: unknown) {
      setPanelError(err instanceof Error ? err.message : "Failed to save day setting");
    } finally {
      setPanelSaving(false);
    }
  }

  useEffect(() => {
    if (jobPanelDay == null) return;
    if (!panelCompanyId || panelCompanyId === ALL_SELECTED_COMPANIES_VALUE) {
      setPanelIsFull(false);
      setPanelNote("");
      setPanelLoading(false);
      return;
    }
    let cancelled = false;
    setPanelLoading(true);
    setPanelError("");
    void (async () => {
      try {
        const setting = await onLoadDaySetting(panelCompanyId, dayDateKey(jobPanelDay), viewDate);
        if (cancelled) return;
        setPanelIsFull(Boolean(setting?.is_full));
        setPanelNote(setting?.note || "");
      } catch (err: unknown) {
        if (cancelled) return;
        setPanelError(err instanceof Error ? err.message : "Failed to load day setting");
        setPanelIsFull(false);
        setPanelNote("");
      } finally {
        if (!cancelled) {
          setPanelLoading(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [jobPanelDay, panelCompanyId, viewDate, onLoadDaySetting]);

  return (
    <section className={shortRange ? "aur-range-mode" : undefined} style={{ border: "1px solid #dddbda", borderRadius: 4, background: "#fff", boxShadow: "0 1px 2px rgba(0,0,0,.06)", marginBottom: 14 }}>
      <div style={{ padding: "10px 14px", borderBottom: "1px solid #dddbda", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <div style={{ marginRight: "auto" }}>
          <h2 style={{ margin: 0, fontSize: 15, color: "#032d60" }}>{companyName}</h2>
          <p style={{ margin: "2px 0 0", fontSize: 12, color: "#64748b" }}>Calendar for selected jobs</p>
        </div>
        <ExcelButton file={calendarFile} />
        {shortRange ? <strong className="aur-range-title">{rangeLabel(shortRange)}</strong> : (
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <button className="slds-button" type="button" onClick={onPrevMonth} style={calendarNavBtn}>◀</button>
          <button
            type="button"
            className="slds-button calendar-month-toggle"
            aria-expanded={mobileMonthExpanded}
            title={mobileMonthExpanded ? "Show day agenda" : "Show full month"}
            onClick={() => setMobileMonthExpanded((expanded) => !expanded)}
            style={{ minWidth: 150, textAlign: "center", fontSize: 13, color: "#0f172a", border: "none", background: "transparent", fontWeight: 700, padding: "6px 8px" }}
          >
            {monthLabel}
            <span className="calendar-view-caret" aria-hidden="true">{mobileMonthExpanded ? " ▴" : " ▾"}</span>
          </button>
          <button className="slds-button" type="button" onClick={onNextMonth} style={calendarNavBtn}>▶</button>
        </div>
        )}
      </div>

      {shortRange ? <RangeDays days={shortRange} jobsByDate={jobsByDate} renderJob={dispatchJobChip} renderDayTools={rangeDayTools} /> : null}

      <div className={`calendar-scroll desktop-calendar${mobileMonthExpanded ? " mobile-month-visible" : ""}`} style={{ padding: 10 }}>
        <div className="calendar-week-grid" style={{ display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))", gap: 6, marginBottom: 6 }}>
          {weekdayLabels.map((label) => (
            <div key={label} style={{ fontSize: 11, color: "#64748b", fontWeight: 700, textTransform: "uppercase", textAlign: "center" }}>
              {label}
            </div>
          ))}
        </div>

        {monthWeeks.map((week, weekIndex) => (
          <div key={weekIndex} className="calendar-week-grid" style={{ display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))",
            gridTemplateRows: `auto repeat(${week.lanes}, auto) 1fr`, columnGap: 6, marginBottom: 6 }}>
            {week.days.map((day, col) => {
              if (day == null) return <div key={`blank-${col}`} style={{ ...calendarBlankCell, gridColumn: col + 1, gridRow: "1 / -1" }} />;
              const dayJobs = jobsByDay.get(day) || [];
              const dayKey = dayDateKey(day);
              const daySetting = daySettings[dayKey];
              const isFullDay = Boolean(daySetting?.is_full);
              const dayNote = daySetting?.note || "";
              const isSelectedDay = selectedJobId ? dayJobs.some((job) => job.id === selectedJobId) : false;
              return (
              <Fragment key={day}>
              <div
                style={{
                  ...calendarDayCell,
                  gridColumn: col + 1,
                  gridRow: "1 / -1",
                  border: isSelectedDay ? "1px solid #2563eb" : calendarDayCell.border,
                  boxShadow: isSelectedDay ? "0 0 0 2px rgba(37, 99, 235, 0.15)" : undefined,
                  background: isSelectedDay ? "#eff6ff" : (isFullDay ? "#fff7ed" : calendarDayCell.background),
                }}
              />
              <div style={{ gridColumn: col + 1, gridRow: 1, position: "relative", padding: "6px 6px 0", minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 6 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                    <div style={{ fontSize: 12, fontWeight: 700, color: "#1e293b" }}>{day}</div>
                    {/* A busy day (its jobs past three are one line each): the whole day opens in the day panel, as More did. */}
                    {dayJobs.length > 3 ? (
                      <button className="slds-button" type="button" onClick={() => openDayPanel(day)} title="Open the whole day"
                        style={{ border: "1px solid #cbd5e1", background: "#f8fafc", borderRadius: 999, color: "#0f172a", fontSize: 10, fontWeight: 700, padding: "1px 7px", cursor: "pointer", whiteSpace: "nowrap" }}>
                        {dayJobs.length} jobs
                      </button>
                    ) : null}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <button className="slds-button"
                      type="button"
                      onClick={() => openDayPanel(day)}
                      style={{
                        ...calendarActionIconBtn,
                        borderColor: dayNote ? "#0176d3" : "#cbd5e1",
                        background: dayNote ? "#eaf5fe" : "#fff",
                      }}
                      title="Open day panel"
                      aria-label="Open day panel"
                    >
                      <NoteIcon active={Boolean(dayNote)} />
                    </button>
                    <button className="slds-button"
                      type="button"
                      onClick={() => openDayPanel(day)}
                      style={{
                        ...calendarActionIconBtn,
                        borderColor: isFullDay ? "#0176d3" : "#cbd5e1",
                        background: isFullDay ? "#0176d3" : "#fff",
                        color: isFullDay ? "#fff" : "#334155",
                      }}
                      title="Open day panel"
                      aria-label="Open day panel"
                    >
                      <FullDayIcon active={isFullDay} />
                    </button>
                    {isFullDay ? (
                      <span style={{ fontSize: 10, fontWeight: 700, color: "#9a3412", background: "#ffedd5", borderRadius: 999, padding: "2px 6px" }}>
                        Full
                      </span>
                    ) : null}
                    {isSelectedDay ? (
                      <span style={{ fontSize: 10, fontWeight: 700, color: "#1d4ed8", background: "#dbeafe", borderRadius: 999, padding: "2px 6px" }}>
                        Selected
                      </span>
                    ) : null}
                  </div>
                </div>
                {dayNote ? (
                  <button className="slds-button"
                    type="button"
                    onClick={() => openDayPanel(day)}
                    style={{ marginBottom: 6, width: "100%", textAlign: "left", fontSize: 10, color: "#334155", background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 4, padding: "4px 5px", cursor: "pointer" }}
                    title={dayNote}
                    aria-label="Open day panel note"
                  >
                    {dayNote.length > 60 ? `${dayNote.slice(0, 60)}...` : dayNote}
                  </button>
                ) : null}
              </div>
              </Fragment>
              );
            })}
            {week.bars.map((bar) => (
              <div key={`${bar.job.id}-${bar.start}`} className={bar.lane >= 3 ? "dispatch-bar is-compact" : undefined}
                style={{ gridColumn: `${bar.start + 1} / span ${bar.span}`, gridRow: bar.lane + 2, position: "relative", zIndex: 1, minWidth: 0,
                  padding: `0 ${bar.after ? 0 : 6}px ${bar.lane >= 3 ? 3 : 6}px ${bar.before ? 0 : 6}px` }}>
                {jobBar(bar.job, bar.before, bar.after, bar.lane >= 3)}
                {bar.lane >= 3 ? <div className="dispatch-bar-details">{jobBar(bar.job, false, false)}</div> : null}
              </div>
            ))}
          </div>
        ))}
      </div>

      <div className={`mobile-calendar${mobileMonthExpanded ? " mobile-agenda-hidden" : ""}`} style={{ padding: 10 }}>
        <div ref={mobileDateRailRef} style={{ display: "flex", gap: 6, overflowX: "auto", paddingBottom: 8, scrollSnapType: "x proximity" }}>
          {Array.from({ length: daysInMonth }).map((_, index) => {
            const day = index + 1;
            const date = new Date(year, month, day);
            const selected = day === mobileSelectedDay;
            const count = (jobsByDay.get(day) || []).length;
            return (
              <button className="slds-button"
                key={day}
                data-mobile-day={day}
                type="button"
                onClick={() => setMobileSelectedDay(day)}
                style={{
                  flex: "0 0 54px",
                  scrollSnapAlign: "start",
                  border: `1px solid ${selected ? "#0176d3" : "#c9c7c5"}`,
                  borderRadius: 4,
                  padding: "6px 4px",
                  background: selected ? "#0176d3" : "#fff",
                  color: selected ? "#fff" : "#181818",
                  textAlign: "center",
                }}
              >
                <div style={{ fontSize: 10, fontWeight: 700, textTransform: "uppercase" }}>
                  {date.toLocaleDateString(undefined, { weekday: "short" })}
                </div>
                <div style={{ fontSize: 17, fontWeight: 800 }}>{day}</div>
                <div style={{ fontSize: 9, minHeight: 14 }}>{count ? `${count} job${count === 1 ? "" : "s"}` : ""}</div>
              </button>
            );
          })}
        </div>

        <div style={{ borderTop: "1px solid #dddbda", paddingTop: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center", marginBottom: 8 }}>
            <div>
              <strong style={{ color: "#032d60", fontSize: 14 }}>
                {new Date(year, month, mobileSelectedDay).toLocaleDateString(undefined, {
                  weekday: "long",
                  month: "long",
                  day: "numeric",
                })}
              </strong>
              <div style={{ color: "#706e6b", fontSize: 11 }}>{(jobsByDay.get(mobileSelectedDay) || []).length} jobs</div>
            </div>
            <button className="slds-button" type="button" onClick={() => openDayPanel(mobileSelectedDay)} style={{ ...calendarNavBtn, width: "auto", padding: "6px 9px", fontSize: 11 }}>
              Day settings
            </button>
          </div>

          {(jobsByDay.get(mobileSelectedDay) || []).length === 0 ? (
            <div style={{ border: "1px dashed #c9c7c5", borderRadius: 4, padding: 18, textAlign: "center", color: "#706e6b" }}>No jobs scheduled</div>
          ) : (
            <div style={{ display: "grid", gap: 8 }}>
              {(jobsByDay.get(mobileSelectedDay) || []).map((job) => {
                const tone = getCompanyTone(job);
                return (
                  <Link
                    key={job.id}
                    to={`/leads/${job.lead_id || job.id}?job_id=${encodeURIComponent(job.id)}`}
                    state={dispatchBackState}
                    style={{
                      display: "grid",
                      gap: 5,
                      padding: 12,
                      border: `1px solid ${job.id === selectedJobId ? "#2563eb" : tone.border}`,
                      borderLeft: `4px solid ${job.id === selectedJobId ? "#2563eb" : tone.border}`,
                      borderRadius: 4,
                      background: job.id === selectedJobId ? "#eff6ff" : tone.tint,
                      color: "#181818",
                      textDecoration: "none",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
                      <strong style={{ fontSize: 14 }}>{job.full_name || "Unnamed"}</strong>
                      <span style={{ color: tone.text, fontSize: 11, fontWeight: 700 }}>{job.number}</span>
                    </div>
                    <div style={{ color: tone.text, fontSize: 12, fontWeight: 700 }}>{job.company_name || "Unknown company"}</div>
                    <div style={{ color: "#3e3e3c", fontSize: 12 }}>{job.pickup_zip || "?"} → {job.delivery_zip || "?"}</div>
                    <div style={{ color: "#706e6b", fontSize: 11 }}>{formatJobVolumeWeight(job)}</div>
                    {job.price != null ? <div style={{ color: "#0f766e", fontSize: 12, fontWeight: 800 }}>${job.price.toFixed(2)}</div> : null}
                  </Link>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {jobPanelDay != null ? (
        <div
          role="presentation"
          onClick={closeDayPanel}
          style={{ position: "fixed", inset: 0, background: "rgba(15, 23, 42, 0.35)", zIndex: 95 }}
        >
          <div
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
            style={{
              position: "fixed",
              top: 0,
              right: 0,
              width: "min(420px, 100%)",
              height: "100vh",
              background: "#fff",
              borderLeft: "1px solid #cbd5e1",
              boxShadow: "-16px 0 32px rgba(15, 23, 42, 0.18)",
              display: "flex",
              flexDirection: "column",
              zIndex: 96,
            }}
          >
            <div style={{ padding: 14, borderBottom: "1px solid #e2e8f0", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <button className="slds-button" type="button" onClick={() => shiftDispatchDayPanel(-1)} style={calendarNavBtn} aria-label="Previous day">
                  ◀
                </button>
                <div>
                  <div style={{ fontSize: 14, fontWeight: 700, color: "#0f172a" }}>Day Panel • {dayDateKey(jobPanelDay)}</div>
                  <div style={{ fontSize: 12, color: "#64748b" }}>{panelDayJobs.length} job{panelDayJobs.length === 1 ? "" : "s"}</div>
                </div>
                <button className="slds-button" type="button" onClick={() => shiftDispatchDayPanel(1)} style={calendarNavBtn} aria-label="Next day">
                  ▶
                </button>
              </div>
              <button className="slds-button" type="button" onClick={closeDayPanel} style={calendarNavBtn} aria-label="Close day panel">
                ✕
              </button>
            </div>
            <div style={{ padding: 12, overflowY: "auto", display: "grid", gap: 12 }}>
              <div style={{ border: "1px solid #e2e8f0", borderRadius: 8, padding: 10, background: "#f8fafc", display: "grid", gap: 8 }}>
                <div style={{ fontSize: 12, color: "#334155", fontWeight: 700 }}>Day Settings</div>
                <label style={{ display: "grid", gap: 4, fontSize: 12, color: "#334155", fontWeight: 600 }}>
                  Company
                  <select
                    value={panelCompanyId}
                    onChange={(e) => setPanelCompanyId(e.target.value)}
                    style={{ ...inputStyle, height: 34 }}
                    disabled={daySettingCompanies.length === 0 || panelSaving}
                  >
                    {daySettingCompanies.length === 0 ? <option value="">No selected companies</option> : null}
                    {daySettingCompanies.length > 1 ? <option value={ALL_SELECTED_COMPANIES_VALUE}>All selected companies</option> : null}
                    {daySettingCompanies.map((company) => (
                      <option key={company.id} value={company.id}>{company.name}</option>
                    ))}
                  </select>
                </label>
                <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, color: "#334155", fontWeight: 600 }}>
                  <input
                    type="checkbox"
                    checked={panelIsFull}
                    onChange={(e) => setPanelIsFull(e.target.checked)}
                    disabled={!panelCompanyId || panelLoading || panelSaving || daySettingCompanies.length === 0}
                  />
                  Mark day as full
                </label>
                <label style={{ display: "grid", gap: 4, fontSize: 12, color: "#334155", fontWeight: 600 }}>
                  Note
                  <textarea
                    value={panelNote}
                    onChange={(e) => setPanelNote(e.target.value)}
                    placeholder="Add context for dispatchers (parking, access, constraints, etc.)"
                    rows={4}
                    disabled={!panelCompanyId || panelLoading || panelSaving || daySettingCompanies.length === 0}
                    style={{ width: "100%", boxSizing: "border-box", border: "1px solid #cbd5e1", borderRadius: 6, padding: "8px 10px", fontSize: 13, resize: "vertical", background: "#fff" }}
                  />
                </label>
                {panelLoading ? <div style={{ fontSize: 12, color: "#475569" }}>Loading day setting...</div> : null}
                {panelCompanyId === ALL_SELECTED_COMPANIES_VALUE ? <div style={{ fontSize: 12, color: "#475569" }}>Saving will apply to all selected companies.</div> : null}
                {panelError ? <div style={{ fontSize: 12, color: "#ba0517" }}>{panelError}</div> : null}
                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button className="slds-button"
                    type="button"
                    onClick={() => void saveDayPanelSetting()}
                    disabled={!panelCompanyId || panelLoading || panelSaving || daySettingCompanies.length === 0}
                    style={{ border: "1px solid #0176d3", background: "#0176d3", color: "#fff", borderRadius: 4, padding: "7px 12px", fontSize: 12, fontWeight: 600 }}
                  >
                    {panelSaving ? "Saving..." : "Save Day Setting"}
                  </button>
                </div>
              </div>

              <div style={{ fontSize: 12, color: "#334155", fontWeight: 700 }}>Jobs</div>
              {panelDayCompanyGroups.map((group) => (
                <div key={group.companyName} style={{ display: "grid", gap: 8 }}>
                  <div style={{ fontSize: 12, fontWeight: 800, color: "#0f172a", padding: "2px 2px", borderBottom: "1px solid #e2e8f0" }}>
                    {group.companyName}
                  </div>
                  {group.jobs.map((job) => (
                    <Link
                      key={job.id}
                      to={`/leads/${job.lead_id || job.id}?job_id=${encodeURIComponent(job.id)}`}
                      state={dispatchBackState}
                      onClick={closeDayPanel}
                      style={{
                        display: "grid",
                        gap: 3,
                        textDecoration: "none",
                        color: getCompanyTone(job).text,
                        border: job.id === selectedJobId ? "1px solid #2563eb" : `1px solid ${getCompanyTone(job).border}`,
                        background: job.id === selectedJobId ? "#eff6ff" : getCompanyTone(job).tint,
                        borderRadius: 8,
                        padding: 10,
                        boxShadow: job.id === selectedJobId ? "0 0 0 1px rgba(37, 99, 235, 0.12)" : "none",
                      }}
                      title={`${job.full_name} • ${job.pickup_zip || "?"} -> ${job.delivery_zip || "?"} • ${job.status}`}
                    >
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                        <strong style={{ fontSize: 13, color: "#0f172a" }}>{job.full_name}</strong>
                        <span style={{ fontSize: 11, color: getCompanyTone(job).text, fontWeight: 700 }}>{job.number}</span>
                      </div>
                      <div style={{ fontSize: 12, color: "#334155" }}>{job.pickup_zip || "?"} {" -> "} {job.delivery_zip || "?"}</div>
                      <div style={{ fontSize: 11, color: getCompanyTone(job).text, fontWeight: 600 }}>{formatJobVolumeWeight(job)}</div>
                      {job.price != null ? <div style={{ fontSize: 11, color: "#0f766e", fontWeight: 700 }}>${job.price.toFixed(2)}</div> : null}
                    </Link>
                  ))}
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function NoteIcon({ active }: { active: boolean }) {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false">
      <path
        d="M6 3h9l3 3v15H6z"
        fill={active ? "#0176d3" : "none"}
        stroke={active ? "#0176d3" : "currentColor"}
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path d="M15 3v4h4" fill="none" stroke={active ? "#fff" : "currentColor"} strokeWidth="1.6" strokeLinejoin="round" />
      <path d="M9 11h6M9 14h6" fill="none" stroke={active ? "#fff" : "currentColor"} strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

function FullDayIcon({ active }: { active: boolean }) {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false">
      <rect
        x="3.5"
        y="5"
        width="17"
        height="15"
        rx="2.5"
        fill={active ? "#fff" : "none"}
        stroke={active ? "#fff" : "currentColor"}
        strokeWidth="1.6"
      />
      <path d="M8 3.5v3M16 3.5v3M3.5 9h17" fill="none" stroke={active ? "#fff" : "currentColor"} strokeWidth="1.6" strokeLinecap="round" />
      <path d="M9 14l2 2 4-4" fill="none" stroke={active ? "#0176d3" : "currentColor"} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function DispatchRow({
  dispatchUser,
  companies,
  onAssign,
  onUnassign,
  onUpdate,
  onDelete,
}: {
  dispatchUser: AppUser;
  companies: Company[];
  onAssign: (userId: string, companyId: string) => Promise<void>;
  onUnassign: (userId: string, companyId: string) => Promise<void>;
  onUpdate: (userId: string, values: { name: string; email: string; phone: string }) => Promise<void>;
  onDelete: (user: AppUser) => Promise<void>;
}) {
  const [showCompanyManager, setShowCompanyManager] = useState(false);
  const [companySearch, setCompanySearch] = useState("");
  const [draftCompanyIds, setDraftCompanyIds] = useState<string[]>([]);
  const [savingCompanies, setSavingCompanies] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editName, setEditName] = useState(dispatchUser.name);
  const [editEmail, setEditEmail] = useState(dispatchUser.email);
  const [editPhone, setEditPhone] = useState(dispatchUser.phone || "");
  const [savingEdit, setSavingEdit] = useState(false);
  const assigned = dispatchUser.companies || [];
  const assignedIds = new Set(assigned.map((c) => c.id));
  const filteredCompanies = companies.filter((company) => company.name.toLowerCase().includes(companySearch.trim().toLowerCase()));

  async function saveCompanyAccess() {
    setSavingCompanies(true);
    try {
      const draftIds = new Set(draftCompanyIds);
      const additions = companies.filter((company) => draftIds.has(company.id) && !assignedIds.has(company.id));
      const removals = assigned.filter((company) => !draftIds.has(company.id));
      for (const company of additions) await onAssign(dispatchUser.id, company.id);
      for (const company of removals) await onUnassign(dispatchUser.id, company.id);
      setShowCompanyManager(false);
    } finally { setSavingCompanies(false); }
  }

  return (
    <tr className="user-setup-record" style={{ borderTop: "1px solid #e5e7eb" }}>
      <td data-label="Name" style={td}>{editing ? <input style={inputStyle} value={editName} onChange={(e) => setEditName(e.target.value)} /> : dispatchUser.name}</td>
      <td data-label="Email" style={td}>{editing ? <input style={inputStyle} type="email" value={editEmail} onChange={(e) => setEditEmail(e.target.value)} /> : dispatchUser.email}</td>
      <td data-label="Phone" style={td}>{editing ? <input style={inputStyle} value={editPhone} onChange={(e) => setEditPhone(e.target.value)} /> : (dispatchUser.phone || "")}</td>
      <td data-label="Companies" style={td}>
        <div className="user-access-summary">
          <div>
            <strong>{assigned.length === 0 ? "No companies" : `${assigned.length} companies`}</strong>
            <span>{assigned.length === 0 ? "No company access" : assigned.slice(0, 2).map((company) => company.name).join(", ")}{assigned.length > 2 ? ` +${assigned.length - 2}` : ""}</span>
          </div>
          <button className="slds-button" type="button" onClick={() => { setDraftCompanyIds(assigned.map((company) => company.id)); setCompanySearch(""); setShowCompanyManager(true); }}>
            Manage Companies
          </button>
        </div>
      </td>
      <td data-label="Actions" style={td}><div className="user-row-actions">
        {editing ? <><button className="slds-button" type="button" disabled={savingEdit} onClick={() => { setSavingEdit(true); void onUpdate(dispatchUser.id, { name: editName, email: editEmail, phone: editPhone }).then(() => setEditing(false)).catch(() => undefined).finally(() => setSavingEdit(false)); }}>Save</button><button className="slds-button" type="button" onClick={() => setEditing(false)}>Cancel</button></> : <button className="slds-button" type="button" onClick={() => setEditing(true)}>Edit</button>}
        <button type="button" className="slds-button danger" onClick={() => void onDelete(dispatchUser)}>Delete</button>
      </div><ResetPasswordButton userId={dispatchUser.id} userName={dispatchUser.name} /></td>
      {showCompanyManager ? <td className="company-access-modal-cell"><div className="company-access-backdrop" onMouseDown={() => !savingCompanies && setShowCompanyManager(false)}><section className="company-access-modal" role="dialog" aria-modal="true" aria-label={`Manage companies for ${dispatchUser.name}`} onMouseDown={(event) => event.stopPropagation()}>
        <header><div><span className="company-access-icon">▦</span><div><h2>Manage Company Access</h2><p>{dispatchUser.name}</p></div></div><button className="slds-button" type="button" aria-label="Close" onClick={() => setShowCompanyManager(false)}>×</button></header>
        <div className="company-access-body"><input value={companySearch} onChange={(event) => setCompanySearch(event.target.value)} placeholder="Search companies" aria-label="Search companies" /><div className="company-access-count">{draftCompanyIds.length} of {companies.length} selected</div><div className="company-access-options">{filteredCompanies.map((company) => { const checked = draftCompanyIds.includes(company.id); return <label key={company.id} className={checked ? "selected" : ""}><input type="checkbox" checked={checked} onChange={() => setDraftCompanyIds((current) => checked ? current.filter((id) => id !== company.id) : [...current, company.id])} /><span><strong>{company.name}</strong><small>{checked ? "Access enabled" : "No access"}</small></span></label>; })}</div></div>
        <footer><button className="slds-button" type="button" onClick={() => setShowCompanyManager(false)}>Cancel</button><button type="button" className="slds-button primary" disabled={savingCompanies} onClick={() => void saveCompanyAccess()}>{savingCompanies ? "Saving..." : "Save Changes"}</button></footer>
      </section></div></td> : null}
    </tr>
  );
}

const sectionHeader: React.CSSProperties = {
  margin: "0 0 10px",
  fontSize: 13,
  fontWeight: 700,
  textTransform: "uppercase",
  letterSpacing: "0.05em",
  color: "#3e3e3c",
};

const fieldLabel: React.CSSProperties = {
  display: "grid",
  alignContent: "start",
  alignSelf: "start",
  gap: 5,
  fontSize: 13,
  fontWeight: 600,
  color: "#3e3e3c",
};

const inputStyle: React.CSSProperties = {
  border: "1px solid #dddbda",
  borderRadius: 4,
  padding: "8px 10px",
  background: "#fff",
  fontSize: 13,
};

const th: React.CSSProperties = {
  padding: "9px 12px",
  textAlign: "left",
  fontSize: 11,
  fontWeight: 700,
  color: "#3e3e3c",
  borderBottom: "2px solid #dddbda",
  whiteSpace: "nowrap",
  background: "#f3f2f2",
  textTransform: "uppercase",
  letterSpacing: "0.04em",
};

const td: React.CSSProperties = {
  padding: "10px 12px",
  fontSize: 13,
  color: "#111827",
  verticalAlign: "top",
};

const weekdayLabels = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const calendarNavBtn: React.CSSProperties = {
  border: "1px solid #cbd5e1",
  background: "#fff",
  color: "#0f172a",
  borderRadius: 4,
  width: 28,
  height: 28,
  cursor: "pointer",
  fontSize: 12,
};

const calendarBlankCell: React.CSSProperties = {
  minHeight: 90,
  border: "1px dashed #e2e8f0",
  borderRadius: 4,
  background: "#fafcff",
};

const calendarDayCell: React.CSSProperties = {
  minHeight: 90,
  border: "1px solid #e2e8f0",
  borderRadius: 4,
  background: "#fff",
  padding: 6,
  boxSizing: "border-box",
};

const calendarActionIconBtn: React.CSSProperties = {
  border: "1px solid #cbd5e1",
  background: "#fff",
  color: "#334155",
  borderRadius: 6,
  width: 24,
  height: 24,
  display: "inline-flex",
  alignItems: "center",
  justifyContent: "center",
  padding: 0,
  cursor: "pointer",
};
