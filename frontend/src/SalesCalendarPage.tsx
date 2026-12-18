import CalendarDateRange from "./CalendarDateRange";
import RangeDays from "./aurora/RangeDays";
import { dayKey, rangeDays, rangeLabel } from "./aurora/dateRange";
import { getUiMode } from "./aurora/uiMode";
import { isDarkTheme, useIsDarkTheme } from "./aurora/theme";
import { Link, useLocation } from "react-router-dom";
import { useEffect, useMemo, useRef, useState } from "react";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";
import { ExcelButton, type ExcelFile, type ExcelSheet } from "./excelDownload";

type SalesCalendarJob = {
  id: string;
  lead_id: string;
  company_id: string;
  company_name: string;
  company_color: string;
  job_order: number;
  full_name: string;
  move_date: string;
  booked_move_date: string;
  pickup_zip: string;
  delivery_zip: string;
  price: number | null;
  estimatedTotal?: EstimatedTotal | null;
  payments?: LeadPayment[];
  thirdPartyPayout?: ThirdPartyPayout;
  status: string;
  assigned_to: string;
  assigned_to_name: string;
  assigned_to_role: string;
};

type EstimatedTotal = {
  subtotal: number;
  taxableAmount: number;
  tax: number;
  discountAmount?: number;
  finalTotal: number;
};

type LeadPayment = {
  amount: number;
  takenByUser: string;
  repPaid?: boolean;
  repPaidAt?: string;
  repCommissionPercent?: number | null;
  repCommissionAmount?: number | null;
};

// The lead's one third-party payout.
type ThirdPartyPayout = {
  thirdPartyCommissionAmount: number;
  thirdPartyCommissionPaid: boolean;
};

type SalesSearchResult = {
  id: string;
  lead_id: string;
  full_name: string;
  move_date: string;
  booked_move_date: string;
  pickup_zip: string;
  delivery_zip: string;
  status: string;
  price: number | null;
  company_id: string;
  company_name: string;
  company_color: string;
  leadgen_id: string;
};

type AssigneeOption = {
  key: string;
  id: string;
  name: string;
  role: string;
};

type CompanyOption = {
  companyId: string;
  companyName: string;
  companyColor?: string;
};

type CompanyTone = {
  tint: string;
  border: string;
  text: string;
};

type CommissionSettingsResponse = {
  default_percent?: number;
  items?: Array<{
    user_id: string;
    percent?: number | null;
    effective_percent?: number;
  }>;
};
const weekdayLabels = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const UNASSIGNED_KEY = "__unassigned__";
const DEFAULT_COMPANY_TONE: CompanyTone = Object.freeze({ tint: "#e0f2fe", border: "#7dd3fc", text: "#0c4a6e" });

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

function toneForRepName(repName?: string): CompanyTone {
  return toneForCompanyColor(undefined, repName || "unassigned");
}

function monthKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function parseCalendarDate(raw: string): Date | null {
  const value = (raw || "").trim();
  if (!value) return null;
  const ymd = value.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (ymd) {
    const year = Number(ymd[1]);
    const month = Number(ymd[2]);
    const day = Number(ymd[3]);
    const date = new Date(year, month - 1, day);
    if (Number.isNaN(date.getTime())) return null;
    return date;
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

function assigneeKey(job: SalesCalendarJob): string {
  return String(job.assigned_to || "").trim() || UNASSIGNED_KEY;
}

function roleLabel(role: string): string {
  if (role === "admin") return "Admin";
  if (role === "sales_rep") return "Rep";
  return "";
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

function repPaidCommissionAmount(paymentAmount: number, commissionPercent: number, thirdPartyAmount = 0, overrideAmount?: number | null): number {
  if (overrideAmount != null && Number.isFinite(Number(overrideAmount))) return Number(overrideAmount);
  const commissionableAmount = Math.max(0, paymentAmount - Math.max(0, thirdPartyAmount));
  return commissionableAmount * (commissionPercent / 100);
}

function processingFeeAmount(paymentsTotal: number): number {
  return paymentsTotal * 0.035;
}

function leadRepCommissionStatus(job: SalesCalendarJob): { label: string; background: string; border: string; text: string } | null {
  if ((job.assigned_to_role || "") !== "sales_rep") {
    return null;
  }

  const payments = job.payments || [];
  if (payments.length === 0) {
    return { label: "Unpaid", background: "#fff1f2", border: "#fecdd3", text: "#be123c" };
  }

  const allPaid = payments.every((payment) => payment.repPaid);
  if (allPaid) {
    return { label: "Paid", background: "#f0fdf4", border: "#bbf7d0", text: "#15803d" };
  }
  return { label: "Unpaid", background: "#fff1f2", border: "#fecdd3", text: "#be123c" };
}

function parseEstimatedTotal(raw: unknown): EstimatedTotal | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>;
  const hasEstimatedKeys = ["subtotal", "taxableAmount", "tax", "discountAmount", "finalTotal"].some((key) => Object.prototype.hasOwnProperty.call(value, key));
  if (!hasEstimatedKeys) return null;
  return {
    subtotal: Number(value.subtotal || 0),
    taxableAmount: Number(value.taxableAmount || 0),
    tax: Number(value.tax || 0),
    discountAmount: Number(value.discountAmount || 0),
    finalTotal: Number(value.finalTotal || 0),
  };
}

function leadDisplayAmount(job: SalesCalendarJob): number | null {
  if (job.estimatedTotal) {
    return Number(job.estimatedTotal.finalTotal || 0);
  }
  return job.price;
}

function parsePayments(raw: unknown): LeadPayment[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    const value = (item && typeof item === "object") ? item as Record<string, unknown> : {};
    return {
      amount: Number(value.amount || 0),
      takenByUser: String(value.takenByUser || ""),
      repPaid: Boolean(value.repPaid || false),
      repPaidAt: String(value.repPaidAt || ""),
      repCommissionPercent: value.repCommissionPercent == null ? null : Number(value.repCommissionPercent),
      repCommissionAmount: value.repCommissionAmount == null ? null : Number(value.repCommissionAmount),
    };
  });
}

function parseThirdPartyPayout(raw: unknown): ThirdPartyPayout {
  const value = (raw && typeof raw === "object") ? raw as Record<string, unknown> : {};
  return {
    thirdPartyCommissionAmount: Number(value.thirdPartyCommissionAmount || 0),
    thirdPartyCommissionPaid: Boolean(value.thirdPartyCommissionPaid || false),
  };
}

export default function SalesCalendarPage() {
  const location = useLocation();
  useIsDarkTheme(); // company tints are computed per theme
  const { token, user } = useAuth();

  const [viewMonth, setViewMonth] = useState(() => {
    const d = new Date();
    return new Date(d.getFullYear(), d.getMonth(), 1);
  });
  const [mobileSelectedDay, setMobileSelectedDay] = useState(() => new Date().getDate());
  const [dateRange, setDateRange] = useState<{ from: string; to: string } | null>(null);
  const [mobileMonthExpanded, setMobileMonthExpanded] = useState(false);
  const mobileDateRailRef = useRef<HTMLDivElement | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [jobs, setJobs] = useState<SalesCalendarJob[]>([]);
  // The days dispatch marked full (date and company), as the sales calendar request brings them.
  const [fullDays, setFullDays] = useState<{ date: string; company_name: string }[]>([]);
  const [selectedAssigneeKeys, setSelectedAssigneeKeys] = useState<string[]>([]);
  const [selectedCompanyIds, setSelectedCompanyIds] = useState<string[]>([]);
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
  const [dayPanelDay, setDayPanelDay] = useState<number | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SalesSearchResult[]>([]);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [defaultCommissionPercent, setDefaultCommissionPercent] = useState<number>(((1 - 0.035) / 3) * 100);
  const [commissionPercentByUserId, setCommissionPercentByUserId] = useState<Map<string, number>>(new Map());
  const searchRef = useRef<HTMLDivElement | null>(null);
  const previousCompanyOptionIdsRef = useRef<string[]>([]);

  const isAdmin = user?.role === "admin";

  const assigneeOptions = useMemo(() => {
    const map = new Map<string, AssigneeOption>();
    let hasUnassigned = false;

    for (const job of jobs) {
      const key = assigneeKey(job);
      if (key === UNASSIGNED_KEY) {
        hasUnassigned = true;
        continue;
      }
      if (!map.has(key)) {
        map.set(key, {
          key,
          id: job.assigned_to,
          name: job.assigned_to_name || "Unknown",
          role: job.assigned_to_role || "",
        });
      }
    }

    const options = Array.from(map.values()).sort((a, b) => a.name.localeCompare(b.name));
    if (isAdmin && hasUnassigned) {
      options.push({ key: UNASSIGNED_KEY, id: "", name: "Unassigned", role: "" });
    }

    if (!isAdmin && user?.id) {
      const own = options.find((o) => o.id === user.id);
      if (own) return [own];
      return [{ key: user.id, id: user.id, name: user.name || "Me", role: user.role || "sales_rep" }];
    }

    return options;
  }, [jobs, isAdmin, user?.id, user?.name, user?.role]);

  useEffect(() => {
    if (!assigneeOptions.length) {
      setSelectedAssigneeKeys([]);
      return;
    }

    setSelectedAssigneeKeys(assigneeOptions.map((opt) => opt.key));
  }, [assigneeOptions, isAdmin, user?.id]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/users/sales-rep-commission-settings`, { headers: authHeaders(token) });
        if (!res.ok) return;
        const payload = (await res.json()) as CommissionSettingsResponse;
        const fallbackDefault = typeof payload.default_percent === "number"
          ? payload.default_percent
          : ((1 - 0.035) / 3) * 100;
        const nextMap = new Map<string, number>();
        for (const item of payload.items || []) {
          if (!item || !item.user_id) continue;
          const effective = typeof item.effective_percent === "number" ? item.effective_percent : fallbackDefault;
          nextMap.set(item.user_id, effective);
        }
        if (!cancelled) {
          setDefaultCommissionPercent(fallbackDefault);
          setCommissionPercentByUserId(nextMap);
        }
      } catch {
        if (!cancelled) {
          setDefaultCommissionPercent(((1 - 0.035) / 3) * 100);
          setCommissionPercentByUserId(new Map());
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [token]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");

    void (async () => {
      try {
        const params = new URLSearchParams({ move_month: monthKey(viewMonth) });
        if (dateRange) {
          params.set("date_from", dateRange.from);
          params.set("date_to", dateRange.to);
        }
        const res = await fetch(`${API_BASE}/api/sales-calendar?${params.toString()}`, { headers: authHeaders(token) });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const payload = (await res.json()) as { items?: Array<Record<string, unknown>>; full_days?: { date: string; company_name: string }[] };
        if (!cancelled) setFullDays(Array.isArray(payload.full_days) ? payload.full_days : []);
        const rows = Array.isArray(payload.items) ? payload.items : [];
        const mapped: SalesCalendarJob[] = rows.map((item) => ({
          id: String(item.id || ""),
          lead_id: String(item.lead_id || ""),
          company_id: String(item.company_id || ""),
          company_name: String(item.company_name || ""),
          company_color: String(item.company_color || ""),
          job_order: Number(item.job_order || 0),
          full_name: String(item.full_name || "Unnamed"),
          move_date: String(item.move_date || ""),
          booked_move_date: String(item.booked_move_date || ""),
          pickup_zip: String(item.pickup_zip || ""),
          delivery_zip: String(item.delivery_zip || ""),
          price: item.price == null ? null : Number(item.price),
          estimatedTotal: parseEstimatedTotal(item.estimatedTotal),
          payments: parsePayments(item.payments),
          thirdPartyPayout: parseThirdPartyPayout(item.thirdPartyPayout),
          status: String(item.status || ""),
          assigned_to: String(item.assigned_to || ""),
          assigned_to_name: String(item.assigned_to_name || ""),
          assigned_to_role: String(item.assigned_to_role || ""),
        }));
        if (!cancelled) setJobs(mapped);
      } catch (err: unknown) {
        if (!cancelled) {
          setJobs([]);
          setFullDays([]);
          setError(err instanceof Error ? err.message : "Failed to load sales calendar");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [token, viewMonth, dateRange]);

  function commissionPercentForJob(job: SalesCalendarJob): number {
    if ((job.assigned_to_role || "") !== "sales_rep") return 0;
    const assignedTo = String(job.assigned_to || "").trim();
    if (!assignedTo) return defaultCommissionPercent;
    return commissionPercentByUserId.get(assignedTo) ?? defaultCommissionPercent;
  }

  const monthlyCountByAssignee = useMemo(() => {
    const counts = new Map<string, number>();
    for (const job of jobs) {
      const key = assigneeKey(job);
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    return counts;
  }, [jobs]);

  const monthlyEstimatedByAssignee = useMemo(() => {
    const totals = new Map<string, number>();
    const seenLeadKeysByAssignee = new Map<string, Set<string>>();

    for (const job of jobs) {
      const key = assigneeKey(job);
      const leadKey = String(job.lead_id || job.id || "");
      if (!leadKey) continue;

      let seenLeadKeys = seenLeadKeysByAssignee.get(key);
      if (!seenLeadKeys) {
        seenLeadKeys = new Set<string>();
        seenLeadKeysByAssignee.set(key, seenLeadKeys);
      }
      if (seenLeadKeys.has(leadKey)) continue;
      seenLeadKeys.add(leadKey);

      totals.set(key, (totals.get(key) || 0) + Number(job.estimatedTotal?.finalTotal || 0));
    }

    return totals;
  }, [jobs]);

  const monthlyEstimatedAllAssignees = useMemo(() => {
    const seenLeadKeys = new Set<string>();
    let total = 0;
    for (const job of jobs) {
      const leadKey = String(job.lead_id || job.id || "");
      if (!leadKey || seenLeadKeys.has(leadKey)) continue;
      seenLeadKeys.add(leadKey);
      total += Number(job.estimatedTotal?.finalTotal || 0);
    }
    return total;
  }, [jobs]);

  const repFilteredJobs = useMemo(() => {
    if (selectedAssigneeKeys.length === 0) return [];
    const selected = new Set(selectedAssigneeKeys);
    return jobs.filter((job) => selected.has(assigneeKey(job)));
  }, [jobs, selectedAssigneeKeys]);

  const companyOptions = useMemo(() => {
    const map = new Map<string, CompanyOption>();
    for (const job of repFilteredJobs) {
      const companyId = String(job.company_id || "");
      if (!companyId || map.has(companyId)) continue;
      map.set(companyId, {
        companyId,
        companyName: String(job.company_name || "Unknown company"),
        companyColor: job.company_color,
      });
    }
    return Array.from(map.values()).sort((left, right) => left.companyName.localeCompare(right.companyName));
  }, [repFilteredJobs, commissionPercentByUserId, defaultCommissionPercent]);

  useEffect(() => {
    const allCompanyIds = companyOptions.map((company) => company.companyId);
    const previousIds = previousCompanyOptionIdsRef.current;
    previousCompanyOptionIdsRef.current = allCompanyIds;

    if (!allCompanyIds.length) {
      setSelectedCompanyIds([]);
      return;
    }

    setSelectedCompanyIds((prev) => {
      const valid = prev.filter((id) => allCompanyIds.includes(id));
      const previousWasAllSelected = previousIds.length > 0 && prev.length === previousIds.length && previousIds.every((id) => prev.includes(id));
      if (!prev.length || previousWasAllSelected) return allCompanyIds;
      if (valid.length > 0) return valid;
      return allCompanyIds;
    });
  }, [companyOptions]);

  const filteredJobs = useMemo(() => {
    if (selectedCompanyIds.length === 0) return [];
    const selectedCompanies = new Set(selectedCompanyIds);
    return repFilteredJobs.filter((job) => selectedCompanies.has(String(job.company_id || "")));
  }, [repFilteredJobs, selectedCompanyIds]);

  const totalLeadCount = useMemo(() => {
    return new Set(jobs.map((job) => String(job.lead_id || "")).filter(Boolean)).size;
  }, [jobs]);

  const filteredLeadCount = useMemo(() => {
    return new Set(filteredJobs.map((job) => String(job.lead_id || "")).filter(Boolean)).size;
  }, [filteredJobs]);

  const breakdownCompanies = useMemo(() => {
    const companyBuckets = new Map<string, {
      companyId: string;
      companyName: string;
      companyColor?: string;
      leads: Map<string, SalesCalendarJob>;
    }>();

    for (const job of repFilteredJobs) {
      if (!job.lead_id) continue;
      const companyId = String(job.company_id || "");
      if (!companyId) continue;
      let bucket = companyBuckets.get(companyId);
      if (!bucket) {
        bucket = {
          companyId,
          companyName: String(job.company_name || "Unknown company"),
          companyColor: job.company_color,
          leads: new Map<string, SalesCalendarJob>(),
        };
        companyBuckets.set(companyId, bucket);
      }
      if (!bucket.leads.has(job.lead_id)) {
        bucket.leads.set(job.lead_id, job);
      }
    }

    function summarizeJobs(items: Iterable<SalesCalendarJob>) {
      let estimatedTotal = 0;
      let paymentsTotal = 0;
      let repCommissionPaid = 0;
      let repCommissionTotal = 0;
      let thirdPartyPayoutPaid = 0;
      let thirdPartyPayoutTotal = 0;
      let leadCount = 0;
      for (const job of items) {
        leadCount += 1;
        estimatedTotal += Number(job.estimatedTotal?.finalTotal || 0);
        // One payout per lead; each payment's rep commission is figured after its share of it.
        const jobPayments = (job.payments || []).reduce((sum, payment) => sum + Number(payment.amount || 0), 0);
        const payout = Number(job.thirdPartyPayout?.thirdPartyCommissionAmount || 0);
        paymentsTotal += jobPayments;
        thirdPartyPayoutTotal += payout;
        if (job.thirdPartyPayout?.thirdPartyCommissionPaid) thirdPartyPayoutPaid += payout;
        if ((job.assigned_to_role || "") === "sales_rep") {
          const commissionPercent = commissionPercentForJob(job);
          for (const payment of job.payments || []) {
            const paymentAmount = Number(payment.amount || 0);
            const thirdPartyAmount = jobPayments > 0 ? payout * paymentAmount / jobPayments : 0;
            const effectivePercent = payment.repCommissionPercent ?? commissionPercent;
            repCommissionTotal += repPaidCommissionAmount(paymentAmount, effectivePercent, thirdPartyAmount, payment.repCommissionAmount);
            if (payment.repPaid) {
              repCommissionPaid += repPaidCommissionAmount(paymentAmount, effectivePercent, thirdPartyAmount, payment.repCommissionAmount);
            }
          }
        }
      }
      const remainingTotal = estimatedTotal - paymentsTotal;
      const paymentsPercent = estimatedTotal > 0 ? (paymentsTotal / estimatedTotal) * 100 : 0;
      const remainingPercent = estimatedTotal > 0 ? (remainingTotal / estimatedTotal) * 100 : 0;
      const repCommissionRemaining = Math.max(0, repCommissionTotal - repCommissionPaid);
      const thirdPartyPayoutRemaining = Math.max(0, thirdPartyPayoutTotal - thirdPartyPayoutPaid);
      const companyIncome = paymentsTotal - processingFeeAmount(paymentsTotal) - repCommissionTotal - thirdPartyPayoutTotal;
      return {
        estimatedTotal,
        paymentsTotal,
        remainingTotal,
        paymentsPercent,
        remainingPercent,
        repCommissionTotal,
        repCommissionPaid,
        repCommissionRemaining,
        thirdPartyPayoutTotal,
        thirdPartyPayoutPaid,
        thirdPartyPayoutRemaining,
        companyIncome,
        leadCount,
      };
    }

    return Array.from(companyBuckets.values())
      .map((bucket) => ({
        companyId: bucket.companyId,
        companyName: bucket.companyName,
        companyColor: bucket.companyColor,
        ...summarizeJobs(bucket.leads.values()),
      }))
      .sort((left, right) => left.companyName.localeCompare(right.companyName));
  }, [repFilteredJobs]);

  const salesMoneySummary = useMemo(() => {
    const uniqueLeads = new Map<string, SalesCalendarJob>();
    const companyBuckets = new Map<string, {
      companyId: string;
      companyName: string;
      companyColor?: string;
      leads: Map<string, SalesCalendarJob>;
    }>();

    for (const job of filteredJobs) {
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
          leads: new Map<string, SalesCalendarJob>(),
        };
        companyBuckets.set(companyId, bucket);
      }
      if (!bucket.leads.has(job.lead_id)) {
        bucket.leads.set(job.lead_id, job);
      }
    }

    function summarizeJobs(items: Iterable<SalesCalendarJob>) {
      let estimatedTotal = 0;
      let paymentsTotal = 0;
      let repCommissionPaid = 0;
      let repCommissionTotal = 0;
      let thirdPartyPayoutPaid = 0;
      let thirdPartyPayoutTotal = 0;
      let leadCount = 0;
      for (const job of items) {
        leadCount += 1;
        estimatedTotal += Number(job.estimatedTotal?.finalTotal || 0);
        // One payout per lead; each payment's rep commission is figured after its share of it.
        const jobPayments = (job.payments || []).reduce((sum, payment) => sum + Number(payment.amount || 0), 0);
        const payout = Number(job.thirdPartyPayout?.thirdPartyCommissionAmount || 0);
        paymentsTotal += jobPayments;
        thirdPartyPayoutTotal += payout;
        if (job.thirdPartyPayout?.thirdPartyCommissionPaid) thirdPartyPayoutPaid += payout;
        if ((job.assigned_to_role || "") === "sales_rep") {
          const commissionPercent = commissionPercentForJob(job);
          for (const payment of job.payments || []) {
            const paymentAmount = Number(payment.amount || 0);
            const thirdPartyAmount = jobPayments > 0 ? payout * paymentAmount / jobPayments : 0;
            const effectivePercent = payment.repCommissionPercent ?? commissionPercent;
            repCommissionTotal += repPaidCommissionAmount(paymentAmount, effectivePercent, thirdPartyAmount, payment.repCommissionAmount);
            if (payment.repPaid) {
              repCommissionPaid += repPaidCommissionAmount(paymentAmount, effectivePercent, thirdPartyAmount, payment.repCommissionAmount);
            }
          }
        }
      }
      const remainingTotal = estimatedTotal - paymentsTotal;
      const paymentsPercent = estimatedTotal > 0 ? (paymentsTotal / estimatedTotal) * 100 : 0;
      const remainingPercent = estimatedTotal > 0 ? (remainingTotal / estimatedTotal) * 100 : 0;
      const repCommissionRemaining = Math.max(0, repCommissionTotal - repCommissionPaid);
      const thirdPartyPayoutRemaining = Math.max(0, thirdPartyPayoutTotal - thirdPartyPayoutPaid);
      const companyIncome = paymentsTotal - processingFeeAmount(paymentsTotal) - repCommissionTotal - thirdPartyPayoutTotal;
      return {
        estimatedTotal,
        paymentsTotal,
        remainingTotal,
        paymentsPercent,
        remainingPercent,
        repCommissionTotal,
        repCommissionPaid,
        repCommissionRemaining,
        thirdPartyPayoutTotal,
        thirdPartyPayoutPaid,
        thirdPartyPayoutRemaining,
        companyIncome,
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
  }, [filteredJobs]);

  const year = viewMonth.getFullYear();
  const month = viewMonth.getMonth();
  const firstWeekday = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const monthLabel = viewMonth.toLocaleString(undefined, { month: "long", year: "numeric" });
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

  // Per day of the month shown, the companies that marked it full.
  const fullByDay = useMemo(() => {
    const map = new Map<number, string[]>();
    for (const row of fullDays) {
      const [y, m, d] = row.date.split("-").map(Number);
      if (y !== year || m - 1 !== month) continue;
      map.set(d, [...(map.get(d) || []), row.company_name]);
    }
    return map;
  }, [fullDays, year, month]);

  const jobsByDay = useMemo(() => {
    const map = new Map<number, SalesCalendarJob[]>();
    for (const job of filteredJobs) {
      const parsed = parseCalendarDate(job.booked_move_date || job.move_date);
      if (!parsed) continue;
      if (parsed.getFullYear() !== year || parsed.getMonth() !== month) continue;
      const day = parsed.getDate();
      const bucket = map.get(day) || [];
      bucket.push(job);
      map.set(day, bucket);
    }
    return map;
  }, [filteredJobs, year, month]);

  const panelDayJobs = useMemo(() => {
    const base = dayPanelDay == null ? [] : (jobsByDay.get(dayPanelDay) || []);
    return [...base].sort((left, right) => {
      const leftCompany = (left.company_name || "").trim().toLowerCase() || "zzz";
      const rightCompany = (right.company_name || "").trim().toLowerCase() || "zzz";
      if (leftCompany !== rightCompany) return leftCompany.localeCompare(rightCompany);

      const leftRep = (left.assigned_to_name || "").trim().toLowerCase() || "zzz";
      const rightRep = (right.assigned_to_name || "").trim().toLowerCase() || "zzz";
      if (leftRep !== rightRep) return leftRep.localeCompare(rightRep);

      const leftName = (left.full_name || "").toLowerCase();
      const rightName = (right.full_name || "").toLowerCase();
      if (leftName !== rightName) return leftName.localeCompare(rightName);

      return String(left.id || "").localeCompare(String(right.id || ""));
    });
  }, [dayPanelDay, jobsByDay]);
  const panelDayCompanyGroups = useMemo(() => {
    const map = new Map<string, SalesCalendarJob[]>();
    for (const job of panelDayJobs) {
      const key = String(job.company_name || "Unknown company").trim() || "Unknown company";
      const bucket = map.get(key) || [];
      bucket.push(job);
      map.set(key, bucket);
    }
    return [...map.entries()].map(([companyName, jobs]) => ({ companyName, jobs }));
  }, [panelDayJobs]);
  const panelDayTotal = useMemo(
    () => panelDayJobs.reduce((sum, job) => sum + Number(leadDisplayAmount(job) || 0), 0),
    [panelDayJobs]
  );
  const panelDayPayments = useMemo(
    () => panelDayJobs.reduce((sum, job) => sum + (job.payments || []).reduce((pSum, payment) => pSum + Number(payment.amount || 0), 0), 0),
    [panelDayJobs]
  );

  function shiftSalesDayPanel(deltaDays: number) {
    if (dayPanelDay == null) return;
    const nextDate = new Date(year, month, dayPanelDay + deltaDays);
    setViewMonth(new Date(nextDate.getFullYear(), nextDate.getMonth(), 1));
    setDayPanelDay(nextDate.getDate());
  }

  useEffect(() => {
    function onDocMouseDown(event: MouseEvent) {
      if (!searchRef.current) return;
      const target = event.target as Node;
      if (!searchRef.current.contains(target)) {
        setSearchOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocMouseDown);
    return () => document.removeEventListener("mousedown", onDocMouseDown);
  }, []);

  useEffect(() => {
    const q = searchQuery.trim();
    if (q.length < 2) {
      setSearchResults([]);
      setSearchLoading(false);
      setSearchError("");
      return;
    }

    const timeout = setTimeout(() => {
      void (async () => {
        setSearchLoading(true);
        setSearchError("");
        try {
          const params = new URLSearchParams({ query: q, limit: "10" });
          const res = await fetch(`${API_BASE}/api/dispatch-job-search?${params.toString()}`, { headers: authHeaders(token) });
          if (!res.ok) throw new Error(`Search HTTP ${res.status}`);
          const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
          const items = Array.isArray(data.items) ? data.items : [];
          setSearchResults(
            items.map((item) => ({
              id: String(item.id || ""),
              lead_id: String(item.lead_id || ""),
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
          setSearchOpen(true);
        } catch (err: unknown) {
          setSearchError(err instanceof Error ? err.message : "Failed to search leads");
          setSearchResults([]);
        } finally {
          setSearchLoading(false);
        }
      })();
    }, 250);

    return () => clearTimeout(timeout);
  }, [searchQuery, token]);

  const backState = useMemo(
    () => ({
      backTo: `${location.pathname}${location.search}`,
      backLabel: "← Back to Sales Calendar",
      backOrigin: "sales-calendar",
    }),
    [location.pathname, location.search]
  );

  const salesJobChip = (job: SalesCalendarJob) => {
    const repTone = toneForRepName(job.assigned_to_name || "Unassigned");
    const commissionStatus = leadRepCommissionStatus(job);
    return (
      <Link
        key={job.id}
        to={`/leads/${job.lead_id || job.id}?job_id=${encodeURIComponent(job.id)}`}
        state={backState}
        style={{
          display: "block",
          fontSize: 11,
          color: repTone.text,
          textDecoration: "none",
          background: repTone.tint,
          border: `1px solid ${repTone.border}`,
          borderRadius: 4,
          padding: "4px 5px",
          overflow: "hidden",
        }}
        onClick={(e) => e.stopPropagation()}
        title={`${job.full_name} • ${job.pickup_zip || "?"} -> ${job.delivery_zip || "?"} • ${job.status}`}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
          <strong style={{ fontSize: 13, color: "#0f172a", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {job.full_name || "Unnamed"}
          </strong>
          <span style={{ fontSize: 11, color: repTone.text, fontWeight: 700, flexShrink: 0 }}>
            {job.assigned_to_name || "Unassigned"}
          </span>
        </div>
        <div style={{ fontSize: 12, color: repTone.text, fontWeight: 700, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {job.company_name || "Unknown company"}
        </div>
        <div style={{ fontSize: 12, color: "#334155", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {job.pickup_zip || "?"} {" -> "} {job.delivery_zip || "?"}
        </div>
        <div style={{ fontSize: 11, color: repTone.text, fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {job.status || "booked"}
        </div>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
          {leadDisplayAmount(job) != null ? (
            <div style={{ fontSize: 11, color: "#0f766e", fontWeight: 700, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {formatMoney(leadDisplayAmount(job) || 0)}
            </div>
          ) : <span />}
          {commissionStatus ? (
            <span style={{ fontSize: 10, fontWeight: 700, color: commissionStatus.text, background: commissionStatus.background, border: `1px solid ${commissionStatus.border}`, borderRadius: 999, padding: "1px 6px", whiteSpace: "nowrap" }}>
              {commissionStatus.label}
            </span>
          ) : null}
        </div>
      </Link>
    );
  };

  // New look: Today / Next 7 days show only those days instead of the whole month.
  const shortRange = getUiMode() === "aurora" ? rangeDays(dateRange) : null;
  const jobsByDate = useMemo(() => {
    const map = new Map<string, SalesCalendarJob[]>();
    for (const job of filteredJobs) {
      const parsed = parseCalendarDate(job.booked_move_date || job.move_date);
      if (!parsed) continue;
      const key = dayKey(parsed);
      map.set(key, [...(map.get(key) || []), job]);
    }
    return map;
  }, [filteredJobs]);

  // The jobs the calendar shows, day by day, with the same filters, as on their cards.
  function calendarFile(): ExcelFile {
    const days = shortRange
      ? shortRange.map((key) => [key, jobsByDate.get(key) || []] as const)
      : Array.from({ length: daysInMonth }, (_, index) => [dayKey(new Date(year, month, index + 1)), jobsByDay.get(index + 1) || []] as const);
    // The amount and payments are the lead's: on its first job's row only, so a lead with two jobs is counted once.
    const counted = new Set<string>();
    const totals = { amount: 0, payments: 0 };
    const rows = days.flatMap(([day, dayJobs]) => dayJobs.map((job) => {
      const first = !counted.has(job.lead_id || job.id);
      counted.add(job.lead_id || job.id);
      const amount = leadDisplayAmount(job);
      const payments = (job.payments || []).reduce((sum, payment) => sum + Number(payment.amount || 0), 0);
      if (first) { totals.amount += amount || 0; totals.payments += payments; }
      return [
        day, job.full_name || "Unnamed", job.assigned_to_name || "Unassigned", job.company_name || "Unknown company",
        job.pickup_zip, job.delivery_zip, job.status || "booked",
        first ? amount : null, first ? cents(payments) : null, first ? cents((amount || 0) - payments) : null,
        leadRepCommissionStatus(job)?.label || "",
      ];
    }));
    // The summary cards and the company breakdown, as the page shows them, and the filters they are for.
    const summaryRow = (name: string, item: typeof salesMoneySummary) => [
      name, item.leadCount, cents(item.estimatedTotal), cents(item.paymentsTotal), item.paymentsPercent / 100,
      cents(item.remainingTotal), item.remainingPercent / 100, cents(item.repCommissionPaid), cents(item.repCommissionTotal),
      cents(item.repCommissionRemaining), cents(item.thirdPartyPayoutPaid), cents(item.thirdPartyPayoutTotal),
      cents(item.thirdPartyPayoutRemaining), cents(item.companyIncome),
    ];
    const chosen = (all: number, names: string[]) => names.length === all ? "All" : names.join(", ") || "None";
    const summary: ExcelSheet = {
      title: "Summary",
      columns: [
        { header: "Company" }, { header: "Leads", kind: "number", width: 8 }, { header: "Estimated total", kind: "money", width: 16 },
        { header: "Payments", kind: "money", width: 14 }, { header: "Payments %", kind: "percent", width: 12 },
        { header: "Remaining", kind: "money", width: 14 }, { header: "Remaining %", kind: "percent", width: 12 },
        { header: "Rep paid", kind: "money", width: 14 }, { header: "Rep commission", kind: "money", width: 16 },
        { header: "Rep remaining", kind: "money", width: 15 }, { header: "Third-party paid", kind: "money", width: 16 },
        { header: "Third-party payout", kind: "money", width: 18 }, { header: "Third-party unpaid", kind: "money", width: 18 },
        { header: "Company income", kind: "money", width: 16 },
      ],
      rows: salesMoneySummary.companies.map((company) => summaryRow(company.companyName, { ...company, companies: [] })),
      totals: summaryRow("Total", salesMoneySummary),
      notes: [
        dateRange ? `Dates: ${dateRange.from} to ${dateRange.to}` : `Month: ${monthLabel}`,
        `Assignees: ${chosen(assigneeOptions.length, assigneeOptions.filter((option) => selectedAssigneeKeys.includes(option.key)).map((option) => option.name))}`,
        `Companies: ${chosen(companyOptions.length, companyOptions.filter((company) => selectedCompanyIds.includes(company.companyId)).map((company) => company.companyName))}`,
        "Company income: payments - 3.5% - rep commissions - third-party payouts.",
      ],
    };
    return { fileName: `sales-calendar-${shortRange ? `${shortRange[0]}-to-${shortRange[shortRange.length - 1]}` : monthKey(viewMonth)}.xlsx`, sheets: [summary, { title: "Jobs", columns: [
      { header: "Move date", kind: "date", width: 12 }, { header: "Client" }, { header: "Assigned to" }, { header: "Company" },
      { header: "Pickup" }, { header: "Delivery" }, { header: "Status" }, { header: "Amount", kind: "money", width: 14 },
      { header: "Payments", kind: "money", width: 14 }, { header: "Remaining", kind: "money", width: 14 }, { header: "Rep commission" },
    ], rows, totals: ["Total", `${counted.size} lead${counted.size === 1 ? "" : "s"}`, "", "", "", "", "",
      cents(totals.amount), cents(totals.payments), cents(totals.amount - totals.payments), ""] }] };
  }

  return (
    <div style={{ padding: "20px 24px", overflow: "auto", height: "calc(100vh - 52px)", boxSizing: "border-box" }}>
      <h1 style={{ fontSize: 20, color: "#032d60", fontWeight: 700, marginBottom: 4 }}>Sales Calendar</h1>
      <p style={{ marginTop: 4, marginBottom: 16, color: "#706e6b" }}>
        Leads grouped by the first booked move date and assignee for the selected dates.
      </p>
      <CalendarDateRange key={`${monthKey(viewMonth)}:${dateRange?.from || ""}:${dateRange?.to || ""}`} value={dateRange} month={viewMonth} onChange={range => {
        setDateRange(range);
        if (range) setViewMonth(new Date(`${range.from.slice(0, 7)}-01T00:00:00`));
      }} />

      {error ? <p style={{ marginBottom: 10, color: "#ba0517", fontSize: 13 }}>{error}</p> : null}

      {!loading ? (
        <div style={{ marginBottom: 12, display: "grid", gap: 8 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
            <div style={{ fontSize: 12, color: "#475569", fontWeight: 700 }}>Assignees</div>
            <div style={{ fontSize: 12, color: "#334155", fontWeight: 600 }}>
              Total leads {dateRange ? "in date range" : "this month"}: {totalLeadCount}
              {selectedAssigneeKeys.length > 0 && selectedAssigneeKeys.length !== assigneeOptions.length
                ? ` • Showing ${filteredLeadCount} leads`
                : ""}
            </div>
          </div>

          <div className="mobile-filter-rail" style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            <button
              className="slds-button mobile-filter-pill"
              type="button"
              onClick={() => {
                const allKeys = assigneeOptions.map((a) => a.key);
                const isAllSelected = selectedAssigneeKeys.length > 0 && selectedAssigneeKeys.length === assigneeOptions.length;
                setSelectedAssigneeKeys(isAllSelected ? [] : allKeys);
              }}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                border: selectedAssigneeKeys.length > 0 && selectedAssigneeKeys.length === assigneeOptions.length
                  ? "1px solid #0f766e"
                  : "1px solid #cbd5e1",
                background: selectedAssigneeKeys.length > 0 && selectedAssigneeKeys.length === assigneeOptions.length
                  ? "#ccfbf1"
                  : "#fff",
                color: selectedAssigneeKeys.length > 0 && selectedAssigneeKeys.length === assigneeOptions.length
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
                <span>All ({totalLeadCount})</span>
                <span className="mobile-filter-secondary" style={{ fontSize: 11, fontWeight: 700 }}>{formatMoney(monthlyEstimatedAllAssignees)}</span>
              </span>
            </button>

            {assigneeOptions.map((assignee) => {
              const checked = selectedAssigneeKeys.includes(assignee.key);
              const count = monthlyCountByAssignee.get(assignee.key) || 0;
              const estimatedTotal = monthlyEstimatedByAssignee.get(assignee.key) || 0;
              const role = roleLabel(assignee.role);
              const repTone = toneForRepName(assignee.name);
              return (
                <button
                  className="slds-button mobile-filter-pill"
                  key={assignee.key}
                  type="button"
                  onClick={() => {
                    setSelectedAssigneeKeys((prev) => checked ? prev.filter((key) => key !== assignee.key) : [...prev, assignee.key]);
                  }}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 6,
                    border: checked ? `1px solid ${repTone.border}` : "1px solid #cbd5e1",
                    background: checked ? repTone.tint : "#fff",
                    color: checked ? repTone.text : "#334155",
                    borderRadius: 999,
                    padding: "5px 10px",
                    fontSize: 12,
                    fontWeight: checked ? 700 : 600,
                    cursor: "pointer",
                  }}
                >
                  <span style={{ width: 8, height: 8, borderRadius: 999, background: checked ? repTone.border : "#94a3b8", display: "inline-block" }} />
                  <span style={{ display: "grid", lineHeight: 1.15, textAlign: "left" }}>
                    <span style={{ color: repTone.text, fontWeight: 700 }}>{assignee.name}</span>{role ? ` (${role})` : ""} ({count})
                    <span className="mobile-filter-secondary" style={{ fontSize: 11, fontWeight: 700, color: repTone.text }}>{formatMoney(estimatedTotal)}</span>
                  </span>
                </button>
              );
            })}
          </div>

          <div ref={searchRef} style={{ marginTop: 6, maxWidth: 520, position: "relative" }}>
            <label style={{ display: "grid", gap: 4, fontSize: 12, color: "#475569", fontWeight: 600 }}>
              Search leads
              <input
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  setSearchOpen(true);
                }}
                onFocus={() => setSearchOpen(true)}
                placeholder="Search by name, lead id, zip, or SmartMoving id..."
                style={{ border: "1px solid #cbd5e1", borderRadius: 6, padding: "8px 10px", fontSize: 13, background: "#fff" }}
              />
            </label>
            {searchLoading ? <div style={{ marginTop: 4, fontSize: 12, color: "#64748b" }}>Searching...</div> : null}
            {searchError ? <div style={{ marginTop: 4, fontSize: 12, color: "#ba0517" }}>{searchError}</div> : null}
            {searchOpen && searchQuery.trim().length >= 2 ? (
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
                {searchResults.length === 0 && !searchLoading ? (
                  <div style={{ padding: 10, fontSize: 13, color: "#64748b" }}>No leads found.</div>
                ) : null}
                {searchResults.map((item) => (
                  <Link
                    key={item.id}
                    to={`/leads/${item.lead_id || item.id}?job_id=${encodeURIComponent(item.id)}`}
                    state={backState}
                    onClick={() => setSearchOpen(false)}
                    style={{
                      width: "100%",
                      display: "grid",
                      gap: 2,
                      textAlign: "left",
                      textDecoration: "none",
                      background: "#fff",
                      padding: "10px 12px",
                      borderBottom: "1px solid #e2e8f0",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                      <strong style={{ fontSize: 13, color: "#0f172a" }}>{item.full_name || "Unnamed"}</strong>
                      <span style={{ fontSize: 11, color: "#475569", fontWeight: 600 }}>{item.move_date}</span>
                    </div>
                    <div style={{ fontSize: 12, color: "#334155" }}>
                      {item.company_name || "Company"} • {item.pickup_zip || "?"} → {item.delivery_zip || "?"}
                    </div>
                    <div style={{ fontSize: 11, color: "#64748b" }}>
                      {item.leadgen_id ? `Lead ${item.leadgen_id} • ` : ""}{item.status || "booked"}
                    </div>
                  </Link>
                ))}
              </div>
            ) : null}
          </div>

          <button
            type="button"
            className="slds-button mobile-totals-toggle"
            aria-expanded={mobileSummaryExpanded}
            onClick={() => setMobileSummaryExpanded((expanded) => !expanded)}
          >
            <span className="mobile-totals-summary">
              <strong>Totals</strong>
              <span>{salesMoneySummary.leadCount} leads · {formatMoney(salesMoneySummary.estimatedTotal)}</span>
            </span>
            <span>{mobileSummaryExpanded ? "Hide ▴" : "Show ▾"}</span>
          </button>
          <div className={`calendar-summary-totals${mobileSummaryExpanded ? " mobile-summary-visible" : ""}`} style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: 10, marginTop: 4 }}>
            <div style={{ border: "1px solid #cbd5e1", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #f8fafc 0%, #ffffff 100%)" }}>
              <div style={{ fontSize: 11, fontWeight: 800, color: "#334155", textTransform: "uppercase", letterSpacing: "0.05em" }}>Total Leads</div>
              <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{salesMoneySummary.leadCount}</div>
              <div style={{ marginTop: 4, fontSize: 12, color: "#64748b" }}>visible in current filters</div>
            </div>
            <div style={{ border: "1px solid #93c5fd", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #eff6ff 0%, #ffffff 100%)" }}>
              <div style={{ fontSize: 11, fontWeight: 800, color: "#1d4ed8", textTransform: "uppercase", letterSpacing: "0.05em" }}>Estimated Total</div>
              <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(salesMoneySummary.estimatedTotal)}</div>
              <div style={{ marginTop: 4, fontSize: 12, color: "#475569" }}>quoted job value</div>
            </div>
            <div style={{ border: "1px solid #86efac", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #f0fdf4 0%, #ffffff 100%)" }}>
              <div style={{ fontSize: 11, fontWeight: 800, color: "#15803d", textTransform: "uppercase", letterSpacing: "0.05em" }}>Payments</div>
              <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(salesMoneySummary.paymentsTotal)}</div>
              <div style={{ marginTop: 4, fontSize: 12, color: "#166534" }}>{formatPercent(salesMoneySummary.paymentsPercent)} collected</div>
            </div>
            <div style={{ border: "1px solid #fcd34d", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #fffbeb 0%, #ffffff 100%)" }}>
              <div style={{ fontSize: 11, fontWeight: 800, color: "#b45309", textTransform: "uppercase", letterSpacing: "0.05em" }}>Remaining</div>
              <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(salesMoneySummary.remainingTotal)}</div>
              <div style={{ marginTop: 4, fontSize: 12, color: "#92400e" }}>{formatPercent(salesMoneySummary.remainingPercent)} pending</div>
            </div>
            <div style={{ border: "1px solid #c4b5fd", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #eef2ff 0%, #ffffff 100%)" }}>
              <div style={{ fontSize: 11, fontWeight: 800, color: "#4338ca", textTransform: "uppercase", letterSpacing: "0.05em" }}>Rep Paid</div>
              <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(salesMoneySummary.repCommissionPaid)}</div>
              <div style={{ marginTop: 4, fontSize: 12, color: "#4f46e5" }}>of {formatMoney(salesMoneySummary.repCommissionTotal)}</div>
            </div>
            <div style={{ border: "1px solid #fda4af", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #fff1f2 0%, #ffffff 100%)" }}>
              <div style={{ fontSize: 11, fontWeight: 800, color: "#be123c", textTransform: "uppercase", letterSpacing: "0.05em" }}>Rep Remaining</div>
              <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(salesMoneySummary.repCommissionRemaining)}</div>
              <div style={{ marginTop: 4, fontSize: 12, color: "#be123c" }}>unpaid to reps</div>
            </div>
            <div style={{ border: "1px solid #fe9339", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #fff7e6 0%, #ffffff 100%)" }}>
              <div style={{ fontSize: 11, fontWeight: 800, color: "#8c4b02", textTransform: "uppercase", letterSpacing: "0.05em" }}>Third-party Unpaid</div>
              <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(salesMoneySummary.thirdPartyPayoutRemaining)}</div>
              <div style={{ marginTop: 4, fontSize: 12, color: "#8c4b02" }}>
                {formatMoney(salesMoneySummary.thirdPartyPayoutPaid)} paid of {formatMoney(salesMoneySummary.thirdPartyPayoutTotal)}
              </div>
            </div>
            {isAdmin ? (
              <div style={{ border: "1px solid #6ee7b7", borderRadius: 14, padding: "12px 14px", background: "linear-gradient(145deg, #ecfdf5 0%, #ffffff 100%)" }}>
                <div style={{ fontSize: 11, fontWeight: 800, color: "#047857", textTransform: "uppercase", letterSpacing: "0.05em" }}>Company Income</div>
                <div style={{ marginTop: 6, fontSize: 24, fontWeight: 800, color: "#0f172a" }}>{formatMoney(salesMoneySummary.companyIncome)}</div>
                <div style={{ marginTop: 4, fontSize: 12, color: "#047857" }}>payments - 3.5% - rep commissions - third-party payouts</div>
              </div>
            ) : null}
          </div>

          <div style={{ border: "1px solid #dbe4ef", borderRadius: 14, background: "#fff", overflow: "hidden" }}>
            <button className="slds-button"
              type="button"
              onClick={() => setTotalsExpanded((prev) => !prev)}
              style={{ width: "100%", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, border: "none", background: "#f8fafc", padding: "12px 14px", cursor: "pointer", textAlign: "left" }}
            >
              <div>
                <div style={{ fontSize: 12, fontWeight: 800, color: "#0f172a" }}>Company Breakdown</div>
                <div style={{ fontSize: 11, color: "#64748b" }}>Totals for currently selected assignees. Click rows to filter companies.</div>
              </div>
              <div style={{ fontSize: 12, fontWeight: 700, color: "#334155" }}>{totalsExpanded ? "Hide" : "Show"}</div>
            </button>
            {totalsExpanded ? (
              <div style={{ padding: 12, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 10 }}>
                {breakdownCompanies.length === 0 ? (
                  <div style={{ fontSize: 12, color: "#64748b" }}>No companies selected.</div>
                ) : breakdownCompanies.map((company) => {
                  const tone = toneForCompanyColor(company.companyColor, company.companyName);
                  const checked = selectedCompanyIds.includes(company.companyId);
                  return (
                    <label key={company.companyId} style={{ border: `1px solid ${checked ? tone.border : "#dbe4ef"}`, background: checked ? tone.tint : "#f8fafc", borderRadius: 14, padding: 12, display: "grid", gap: 8, cursor: "pointer", boxShadow: checked ? "0 8px 20px rgba(15,23,42,.08)" : "none", opacity: checked ? 1 : 0.72 }}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => {
                              setSelectedCompanyIds((prev) => checked ? prev.filter((id) => id !== company.companyId) : [...prev, company.companyId]);
                            }}
                            onClick={(e) => e.stopPropagation()}
                          />
                          <div style={{ fontSize: 13, fontWeight: 800, color: tone.text }}>{company.companyName}</div>
                        </div>
                        <div style={{ fontSize: 11, color: tone.text }}>{company.leadCount} lead{company.leadCount === 1 ? "" : "s"}</div>
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 8 }}>
                        <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px" }}>
                          <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Estimated</div>
                          <div style={{ fontSize: 14, color: "#0f172a", fontWeight: 800 }}>{formatMoney(company.estimatedTotal)}</div>
                        </div>
                        <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px" }}>
                          <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Payments</div>
                          <div style={{ fontSize: 14, color: "#166534", fontWeight: 800 }}>{formatMoney(company.paymentsTotal)}</div>
                          <div style={{ fontSize: 11, color: "#166534" }}>{formatPercent(company.paymentsPercent)}</div>
                        </div>
                        <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px" }}>
                          <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Remaining</div>
                          <div style={{ fontSize: 14, color: "#92400e", fontWeight: 800 }}>{formatMoney(company.remainingTotal)}</div>
                          <div style={{ fontSize: 11, color: "#92400e" }}>{formatPercent(company.remainingPercent)}</div>
                        </div>
                        <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px" }}>
                          <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Rep Paid</div>
                          <div style={{ fontSize: 14, color: "#4338ca", fontWeight: 800 }}>{formatMoney(company.repCommissionPaid)}</div>
                          <div style={{ fontSize: 11, color: "#4f46e5" }}>of {formatMoney(company.repCommissionTotal)}</div>
                        </div>
                        <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px" }}>
                          <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Rep Remaining</div>
                          <div style={{ fontSize: 14, color: "#be123c", fontWeight: 800 }}>{formatMoney(company.repCommissionRemaining)}</div>
                        </div>
                        <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px" }}>
                          <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Third-party Unpaid</div>
                          <div style={{ fontSize: 14, color: "#8c4b02", fontWeight: 800 }}>{formatMoney(company.thirdPartyPayoutRemaining)}</div>
                          <div style={{ fontSize: 11, color: "#8c4b02" }}>of {formatMoney(company.thirdPartyPayoutTotal)}</div>
                        </div>
                        <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px" }}>
                          <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Total</div>
                          <div style={{ fontSize: 14, color: "#0f172a", fontWeight: 800 }}>{formatMoney(company.paymentsTotal + company.remainingTotal)}</div>
                        </div>
                        {isAdmin ? (
                          <div style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 10, padding: "7px 8px", gridColumn: "1 / -1" }}>
                            <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", fontWeight: 700, letterSpacing: "0.04em" }}>Company Income</div>
                            <div style={{ fontSize: 14, color: "#047857", fontWeight: 800 }}>{formatMoney(company.companyIncome)}</div>
                          </div>
                        ) : null}
                      </div>
                    </label>
                  );
                })}
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      <section className={shortRange ? "aur-range-mode" : undefined} style={{ border: "1px solid #dddbda", borderRadius: 4, background: "#fff", boxShadow: "0 1px 2px rgba(0,0,0,.06)", marginBottom: 14 }}>
        <div style={{ padding: "10px 14px", borderBottom: "1px solid #dddbda", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
          <div style={{ marginRight: "auto" }}>
            <h2 style={{ margin: 0, fontSize: 15, color: "#032d60" }}>Sales Jobs</h2>
            <p style={{ margin: "2px 0 0", fontSize: 12, color: "#64748b" }}>Filtered by first booked move date</p>
          </div>
          <ExcelButton file={calendarFile} disabled={loading} />
          {shortRange ? <strong className="aur-range-title">{rangeLabel(shortRange)}</strong> : (
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <button className="slds-button" type="button" onClick={() => setViewMonth((d) => new Date(d.getFullYear(), d.getMonth() - 1, 1))} style={calendarNavBtn}>◀</button>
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
            <button className="slds-button" type="button" onClick={() => setViewMonth((d) => new Date(d.getFullYear(), d.getMonth() + 1, 1))} style={calendarNavBtn}>▶</button>
          </div>
          )}
        </div>

        {loading ? <p style={{ padding: 10, color: "#3e3e3c", fontSize: 13 }}>Loading calendar...</p> : null}

        {shortRange ? <RangeDays days={shortRange} jobsByDate={jobsByDate} renderJob={salesJobChip} /> : null}

        <div className={`calendar-scroll desktop-calendar${mobileMonthExpanded ? " mobile-month-visible" : ""}`} style={{ padding: 10 }}>
          <div className="calendar-week-grid" style={{ display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))", gap: 6, marginBottom: 6 }}>
            {weekdayLabels.map((label) => (
              <div key={label} style={{ fontSize: 11, color: "#64748b", fontWeight: 700, textTransform: "uppercase", textAlign: "center" }}>
                {label}
              </div>
            ))}
          </div>

          <div className="calendar-week-grid" style={{ display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))", gap: 6 }}>
            {Array.from({ length: firstWeekday }).map((_, i) => (
              <div key={`blank-${i}`} style={calendarBlankCell} />
            ))}

            {Array.from({ length: daysInMonth }).map((_, i) => {
              const day = i + 1;
              const dayJobs = jobsByDay.get(day) || [];
              const visibleJobs = dayJobs.slice(0, 3);
              const overflowCount = Math.max(dayJobs.length - visibleJobs.length, 0);
              const fullFor = fullByDay.get(day);
              return (
                <div key={day} style={{ ...calendarDayCell, cursor: "pointer", ...(fullFor ? { background: "#fff7ed" } : {}) }} onClick={() => setDayPanelDay(day)}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 6 }}>
                    <div style={{ fontSize: 12, fontWeight: 700, color: "#1e293b" }}>{day}</div>
                    {fullFor ? <span style={fullFlag} title={`Marked full: ${fullFor.join(", ")}`}>Full</span> : null}
                    {dayJobs.length > 0 ? <span style={{ fontSize: 10, color: "#475569", fontWeight: 700 }}>{dayJobs.length}</span> : null}
                  </div>
                  {fullFor ? <div style={{ fontSize: 10, color: "#9a4a00", marginBottom: 6 }}>{fullFor.join(", ")}</div> : null}
                  {dayJobs.length > 0 ? (
                    <div style={{ display: "grid", gap: 6 }}>
                      {visibleJobs.map((job) => salesJobChip(job))}
                      {overflowCount > 0 ? (
                        <button className="slds-button"
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setDayPanelDay(day);
                          }}
                          style={{ border: "1px solid #cbd5e1", background: "#f8fafc", borderRadius: 4, color: "#0f172a", fontSize: 11, fontWeight: 700, padding: "4px 6px", textAlign: "left", display: "block", width: "100%", cursor: "pointer" }}
                        >
                          More +{overflowCount}
                        </button>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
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
                  {fullByDay.has(day) ? <span style={fullFlag} title={`Marked full: ${fullByDay.get(day)!.join(", ")}`}>Full</span> : null}
                </button>
              );
            })}
          </div>

          <div style={{ borderTop: "1px solid #dddbda", paddingTop: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 8 }}>
              <strong style={{ color: "#032d60", fontSize: 14 }}>
                {new Date(year, month, mobileSelectedDay).toLocaleDateString(undefined, {
                  weekday: "long",
                  month: "long",
                  day: "numeric",
                })}
              </strong>
              <span style={{ color: "#706e6b", fontSize: 12 }}>
                {(jobsByDay.get(mobileSelectedDay) || []).length} jobs
              </span>
            </div>
            {(jobsByDay.get(mobileSelectedDay) || []).length === 0 ? (
              <div style={{ border: "1px dashed #c9c7c5", borderRadius: 4, padding: 18, textAlign: "center", color: "#706e6b" }}>
                No jobs scheduled
              </div>
            ) : (
              <div style={{ display: "grid", gap: 8 }}>
                {(jobsByDay.get(mobileSelectedDay) || []).map((job) => {
                  const repTone = toneForRepName(job.assigned_to_name || "Unassigned");
                  const commissionStatus = leadRepCommissionStatus(job);
                  return (
                    <Link
                      key={job.id}
                      to={`/leads/${job.lead_id || job.id}?job_id=${encodeURIComponent(job.id)}`}
                      state={backState}
                      style={{
                        display: "grid",
                        gap: 5,
                        padding: 12,
                        border: `1px solid ${repTone.border}`,
                        borderLeft: `4px solid ${repTone.border}`,
                        borderRadius: 4,
                        background: repTone.tint,
                        color: "#181818",
                        textDecoration: "none",
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
                        <strong style={{ fontSize: 14 }}>{job.full_name || "Unnamed"}</strong>
                        <span style={{ color: repTone.text, fontSize: 11, fontWeight: 700 }}>{job.assigned_to_name || "Unassigned"}</span>
                      </div>
                      <div style={{ color: repTone.text, fontSize: 12, fontWeight: 700 }}>{job.company_name || "Unknown company"}</div>
                      <div style={{ color: "#3e3e3c", fontSize: 12 }}>{job.pickup_zip || "?"} → {job.delivery_zip || "?"}</div>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                        <span style={{ color: "#0f766e", fontSize: 12, fontWeight: 800 }}>
                          {leadDisplayAmount(job) == null ? "" : formatMoney(leadDisplayAmount(job) || 0)}
                        </span>
                        {commissionStatus ? (
                          <span style={{ fontSize: 10, fontWeight: 700, color: commissionStatus.text, background: commissionStatus.background, border: `1px solid ${commissionStatus.border}`, borderRadius: 999, padding: "2px 7px" }}>
                            {commissionStatus.label}
                          </span>
                        ) : null}
                      </div>
                    </Link>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </section>

      {dayPanelDay != null ? (
        <div
          role="presentation"
          onClick={() => setDayPanelDay(null)}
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
                <button className="slds-button" type="button" onClick={() => shiftSalesDayPanel(-1)} style={calendarNavBtn} aria-label="Previous day">
                  ◀
                </button>
                <div>
                  <div style={{ fontSize: 14, fontWeight: 700, color: "#0f172a" }}>Day Panel • {`${year}-${String(month + 1).padStart(2, "0")}-${String(dayPanelDay).padStart(2, "0")}`}</div>
                  <div style={{ fontSize: 12, color: "#64748b" }}>{panelDayJobs.length} lead{panelDayJobs.length === 1 ? "" : "s"} • Total {formatMoney(panelDayTotal)} • Payments {formatMoney(panelDayPayments)}</div>
                </div>
                <button className="slds-button" type="button" onClick={() => shiftSalesDayPanel(1)} style={calendarNavBtn} aria-label="Next day">
                  ▶
                </button>
              </div>
              <button className="slds-button" type="button" onClick={() => setDayPanelDay(null)} style={calendarNavBtn} aria-label="Close day panel">
                ✕
              </button>
            </div>
            <div style={{ padding: 12, overflowY: "auto", display: "grid", gap: 10 }}>
              {panelDayCompanyGroups.map((group) => (
                <div key={group.companyName} style={{ display: "grid", gap: 8 }}>
                  <div style={{ fontSize: 12, fontWeight: 800, color: "#0f172a", padding: "2px 2px", borderBottom: "1px solid #e2e8f0" }}>
                    {group.companyName}
                  </div>
                  {group.jobs.map((job) => {
                    const repTone = toneForRepName(job.assigned_to_name || "Unassigned");
                    const commissionStatus = leadRepCommissionStatus(job);
                    return (
                      <Link
                        key={job.id}
                        to={`/leads/${job.lead_id || job.id}?job_id=${encodeURIComponent(job.id)}`}
                        state={backState}
                        onClick={() => setDayPanelDay(null)}
                        style={{
                          display: "grid",
                          gap: 3,
                          textDecoration: "none",
                          color: repTone.text,
                          border: `1px solid ${repTone.border}`,
                          background: repTone.tint,
                          borderRadius: 8,
                          padding: 10,
                        }}
                        title={`${job.full_name} • ${job.pickup_zip || "?"} -> ${job.delivery_zip || "?"} • ${job.status}`}
                      >
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                          <strong style={{ fontSize: 13, color: "#0f172a" }}>{job.full_name || "Unnamed"}</strong>
                          <span style={{ fontSize: 11, color: repTone.text, fontWeight: 700 }}>{job.assigned_to_name || "Unassigned"}</span>
                        </div>
                        <div style={{ fontSize: 12, color: "#334155" }}>{job.pickup_zip || "?"} {" -> "} {job.delivery_zip || "?"}</div>
                        <div style={{ fontSize: 11, color: repTone.text, fontWeight: 600 }}>{job.status || "booked"}</div>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                          {leadDisplayAmount(job) != null ? <div style={{ fontSize: 11, color: "#0f766e", fontWeight: 700 }}>{formatMoney(leadDisplayAmount(job) || 0)}</div> : <span />}
                          {commissionStatus ? (
                            <span style={{ fontSize: 10, fontWeight: 700, color: commissionStatus.text, background: commissionStatus.background, border: `1px solid ${commissionStatus.border}`, borderRadius: 999, padding: "1px 6px", whiteSpace: "nowrap" }}>
                              {commissionStatus.label}
                            </span>
                          ) : null}
                        </div>
                      </Link>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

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

// A day dispatch marked full, as the dispatch calendar flags it.
const fullFlag: React.CSSProperties = { padding: "2px 8px", borderRadius: 99, background: "#FFF1E0", color: "#9A4A00", fontSize: 10, fontWeight: 700 };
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
