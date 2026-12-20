import LeadMeasurements from "./LeadMeasurements";
import { setPageTitle } from "./pageTitle";
import "./LeadHeader.css";
import { forgetRecentLead, rememberRecentLead } from "./recentLeads";
import LeadSidePanel, { type LeadSideAction } from './LeadSidePanel';
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useParams, useNavigate, useLocation } from "react-router-dom";
import { Lead, PRIORITY_LABELS, formatLabel, formatValue } from "./leadUtils";
import StopTypesEditor from "./StopTypesEditor";
import LiveSwitchPanel from "./LiveSwitchPanel";
import JobDatePicker from "./JobDatePicker";
import ChatMessages from "./ChatMessages";
import type { LeadFile } from "./EmailComposer";
import TasksPanel from "./TasksPanel";
import LeadLogsPanel from "./LeadLogsPanel";
import { API_BASE } from "./apiConfig";
import { useAuth, authHeaders } from "./AuthContext";
import { getUiMode } from "./aurora/uiMode";
import AuroraLeadRail from "./aurora/AuroraLeadRail";

const HIDDEN_FIELDS = new Set(["entry_id", "inbox_url", "estimatedTotal", "estimated_total", "payments", "instagram_user_id"]);

type CompanyOption = {
  id: string;
  name: string;
  timezone: string;
};

function JobActionIcon({ kind }: { kind: "calendar" | "save" }) {
  return <svg className="lead-job-action-icon" viewBox="0 0 24 24" aria-hidden="true">
    {kind === "calendar" ? <><rect x="4" y="5" width="16" height="15" rx="2" /><path d="M8 3v4M16 3v4M4 9h16" /></> : <><path d="M5 4h11l3 3v13H5z" /><path d="M8 4v6h8V4M8 20v-6h8v6" /></>}
  </svg>;
}

type UserOption = {
  id: string;
  name: string;
  role: string;
};

type CommissionSettingsResponse = {
  default_percent?: number;
  items?: Array<{
    user_id: string;
    percent?: number | null;
    effective_percent?: number;
  }>;
};

type LeadAttachment = {
  id: string;
  job_id: string;
  file_name: string;
  content_type: string;
  file_size: number;
  created_at: string;
  external_url?: string;
  is_external_link?: boolean;
  external_source?: string;
  uploaded_by_name?: string;
  // A customer page document (signed estimate, Bill of Lading, work order, invoice): opened and downloaded, never renamed, moved or deleted.
  document?: boolean;
  // An earlier signing's estimate or Bill of Lading: under the job files' History.
  history?: boolean;
};

type LeadJobItem = {
  pricing_error?: string;
  id: string;
  lead_id: string;
  company_id: string;
  company_name: string;
  dispatch_company_id: string;
  dispatch_company_name: string;
  job_order: number;
  // The job's number: its lead's number and its place among the lead's jobs, such as 48213075526-1.
  number: string;
  foreman_id: string;
  foreman_name: string;
  notes: string;
  customer_notes: string;
  foreman_notes: string;
  crew_size: number | null;
  trucks: number | null;
  start_time: string;
  estimated_hours: number | null;
  travel_hours: number | null;
  estimated_materials: LeadJobMaterialItem[];
  pickup_zip: string;
  delivery_zip: string;
  stops: string[];
  move_date: string;
  // The pickup window's last day; empty: the move date alone.
  pickup_window_end: string;
  booked_move_date: string;
  price: number | null;
  // SmartMoving's total, as its sync last sent it; shown here only.
  smartmoving_price: number | null;
  charges: LeadJobChargeItem[];
};

type LeadJobChargeItem = {
  id: string;
  job_id: string;
  name: string;
  description: string;
  sort_order: number;
  subtotal: number;
  discount_amount: number;
  total_cost: number;
  // "smartmoving": synced from SmartMoving; shown here only, never on the customer page.
  source: string;
};
type CopyConflict = { id: string; name: string; phone: string; email: string; company: string; smartmoving_id: string; matched_fields: string[] };
type CopyLeadResult = {
  crmLeadId: string;
  smartMovingId: string;
  assignmentAttempted: boolean;
  assignmentOk: boolean;
  assignmentError: string;
  smartMovingAssignmentAttempted: boolean;
  smartMovingAssignmentOk: boolean;
  smartMovingAssignmentError: string;
  notificationAttempted: boolean;
  notificationOk: boolean;
  notificationError: string;
  webhookAttempted: boolean;
  webhookOk: boolean;
  webhookError: string;
};

type LeadJobMaterialItem = {
  id: string;
  name: string;
  description: string;
  quantity: number;
  rate: number;
};

type ThirdPartyPayout = {
  thirdPartyCommissionTo: string;
  thirdPartyCommissionAmount: number;
  thirdPartyCommissionPaid: boolean;
  thirdPartyCommissionPaidAt: string;
};

function RepCommissionEditor({
  commissionableAmount,
  percent,
  amount,
  overridden,
  saving,
  onSave,
}: {
  commissionableAmount: number;
  percent: number;
  amount: number;
  overridden: boolean;
  saving: boolean;
  onSave: (percent: number | null, amount: number | null) => Promise<void>;
}) {
  const [percentValue, setPercentValue] = useState(percent.toFixed(6));
  const [amountValue, setAmountValue] = useState(amount.toFixed(2));

  useEffect(() => {
    setPercentValue(percent.toFixed(6));
    setAmountValue(amount.toFixed(2));
  }, [percent, amount]);

  const parsedPercent = Number(percentValue);
  const parsedAmount = Number(amountValue);
  const invalid = !Number.isFinite(parsedPercent) || parsedPercent < 0 || parsedPercent > 100
    || !Number.isFinite(parsedAmount) || parsedAmount < 0 || parsedAmount > commissionableAmount;

  return (
    <div style={{ display: "flex", alignItems: "end", gap: 8, flexWrap: "wrap", marginTop: 4 }}>
      <label style={{ display: "grid", gap: 3, color: "#475569", fontSize: 10, fontWeight: 700 }}>
        Rep paid %
        <input type="number" min={0} max={100} step="0.000001" value={percentValue} onChange={(event) => {
          const next = event.target.value;
          setPercentValue(next);
          const number = Number(next);
          if (Number.isFinite(number)) setAmountValue((commissionableAmount * number / 100).toFixed(2));
        }} style={{ width: 105, border: `1px solid ${invalid ? "#ea001e" : "#c9c7c5"}`, borderRadius: 4, padding: "6px 8px" }} />
      </label>
      <label style={{ display: "grid", gap: 3, color: "#475569", fontSize: 10, fontWeight: 700 }}>
        Rep paid amount
        <input type="number" min={0} max={commissionableAmount} step="0.01" value={amountValue} onChange={(event) => {
          const next = event.target.value;
          setAmountValue(next);
          const number = Number(next);
          if (Number.isFinite(number)) setPercentValue(commissionableAmount > 0 ? (number / commissionableAmount * 100).toFixed(6) : "0.000000");
        }} style={{ width: 115, border: `1px solid ${invalid ? "#ea001e" : "#c9c7c5"}`, borderRadius: 4, padding: "6px 8px" }} />
      </label>
      <button className="slds-button" type="button" disabled={saving || invalid} onClick={() => void onSave(parsedPercent, parsedAmount)} style={{ border: 0, borderRadius: 4, padding: "7px 11px", background: "#0176d3", color: "#fff", fontSize: 11, fontWeight: 700 }}>
        {saving ? "Saving…" : "Save"}
      </button>
      {overridden ? <button className="slds-button" type="button" disabled={saving} onClick={() => void onSave(null, null)} style={{ border: "1px solid #c9c7c5", borderRadius: 4, padding: "6px 10px", background: "#fff", color: "#475569", fontSize: 11 }}>Use rep default</button> : null}
    </div>
  );
}

type PaymentDraft = { index: number; amount: string; takenByUser: string; paidAt: string; method: string };

const PAYMENT_METHODS = ["Credit card", "Cash", "Check", "Zelle", "Bank transfer", "Other"];

function PaymentForm({ draft, saving, onChange, onCancel, onSave }: {
  draft: PaymentDraft;
  saving: boolean;
  onChange: (draft: PaymentDraft) => void;
  onCancel: () => void;
  onSave: (amount: number, takenByUser: string, paidAt: string, method: string) => void;
}) {
  const amount = Number(draft.amount);
  const invalid = draft.amount.trim() === "" || !Number.isFinite(amount) || amount < 0 || !draft.paidAt;
  return (
    <form className="lead-payment-form" onSubmit={(event) => { event.preventDefault(); if (!invalid) onSave(amount, draft.takenByUser.trim(), draft.paidAt, draft.method); }}>
      <div className="lead-payment-form-rep">Taken by
        <strong>{draft.takenByUser || "No rep assigned"}</strong>
      </div>
      <label>Date
        <input type="date" value={draft.paidAt} onChange={(event) => onChange({ ...draft, paidAt: event.target.value })} />
      </label>
      <label>Method
        <select value={draft.method} onChange={(event) => onChange({ ...draft, method: event.target.value })}>
          <option value="">Not set</option>
          {[...new Set([...PAYMENT_METHODS, ...(draft.method ? [draft.method] : [])])].map((method) => <option key={method} value={method}>{method}</option>)}
        </select>
      </label>
      <label>Amount
        <input type="number" min={0} step="0.01" value={draft.amount} placeholder="0.00" autoFocus onChange={(event) => onChange({ ...draft, amount: event.target.value })} />
      </label>
      <div className="lead-payment-form-buttons">
        <button type="button" onClick={onCancel} disabled={saving}>Cancel</button>
        <button type="submit" className="is-primary" disabled={saving || invalid}>{saving ? "Saving..." : "Save payment"}</button>
      </div>
    </form>
  );
}

function ThirdPartyPayoutEditor({
  payout,
  paymentAmount,
  saving,
  onSave,
}: {
  payout: ThirdPartyPayout;
  paymentAmount: number;
  saving: boolean;
  onSave: (changes: Partial<ThirdPartyPayout>) => Promise<void>;
}) {
  const [recipient, setRecipient] = useState(payout.thirdPartyCommissionTo);
  const [amount, setAmount] = useState(payout.thirdPartyCommissionAmount ? String(payout.thirdPartyCommissionAmount) : "");

  useEffect(() => {
    setRecipient(payout.thirdPartyCommissionTo);
    setAmount(payout.thirdPartyCommissionAmount ? String(payout.thirdPartyCommissionAmount) : "");
  }, [payout.thirdPartyCommissionTo, payout.thirdPartyCommissionAmount]);

  const parsedAmount = Number(amount || 0);
  const invalid = !Number.isFinite(parsedAmount) || parsedAmount < 0 || parsedAmount > paymentAmount;
  const hasPayout = payout.thirdPartyCommissionAmount > 0;

  return (
    <div style={{ marginTop: 4, border: "1px solid #dddbda", borderLeft: `4px solid ${payout.thirdPartyCommissionPaid ? "#2e844a" : "#fe9339"}`, borderRadius: 4, background: "#ffffff", padding: 12, display: "grid", gap: 10, boxShadow: "0 1px 2px rgba(0,0,0,.06)" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
        <div>
          <div style={{ color: "#181818", fontSize: 13, fontWeight: 700 }}>Third-Party Payout</div>
          <div style={{ color: "#706e6b", fontSize: 11, marginTop: 2 }}>Deducted from company income</div>
        </div>
        {hasPayout ? (
          <span style={{ borderRadius: 999, padding: "3px 9px", fontSize: 10, fontWeight: 700, color: payout.thirdPartyCommissionPaid ? "#194e31" : "#181818", background: payout.thirdPartyCommissionPaid ? "#cdefc4" : "#fe9339" }}>
            {payout.thirdPartyCommissionPaid ? "PAID" : "UNPAID"}
          </span>
        ) : null}
      </div>
      <div className="lead-payout-fields" style={{ display: "grid", gridTemplateColumns: "minmax(180px, 1fr) minmax(120px, .45fr)", gap: 8 }}>
        <label style={{ display: "grid", gap: 4, color: "#3e3e3c", fontSize: 12, fontWeight: 600 }}>
          Recipient
          <input value={recipient} onChange={(event) => setRecipient(event.target.value)} placeholder="Person or company" style={{ border: "1px solid #c9c7c5", borderRadius: 4, padding: "8px 12px", background: "#fff", color: "#181818", boxShadow: "inset 0 1px 2px rgba(0,0,0,.05)" }} />
        </label>
        <label style={{ display: "grid", gap: 4, color: "#3e3e3c", fontSize: 12, fontWeight: 600 }}>
          Amount
          <div style={{ position: "relative" }}>
            <span style={{ position: "absolute", left: 12, top: 8, color: "#706e6b" }}>$</span>
            <input type="number" min={0} max={paymentAmount} step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} placeholder="0.00" style={{ width: "100%", boxSizing: "border-box", border: `1px solid ${invalid ? "#ea001e" : "#c9c7c5"}`, borderRadius: 4, padding: "8px 12px 8px 25px", background: "#fff", color: "#181818", boxShadow: "inset 0 1px 2px rgba(0,0,0,.05)" }} />
          </div>
        </label>
      </div>
      {invalid ? <div style={{ color: "#ba0517", fontSize: 11 }}>Amount must be between $0 and ${paymentAmount.toFixed(2)}.</div> : null}
      <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
        <button className="slds-button" type="button" disabled={saving || invalid} onClick={() => void onSave({
          thirdPartyCommissionTo: recipient.trim(),
          thirdPartyCommissionAmount: parsedAmount,
          ...(parsedAmount === 0 ? { thirdPartyCommissionPaid: false, thirdPartyCommissionPaidAt: "" } : {}),
        })} style={{ border: "1px solid #0176d3", borderRadius: 4, padding: "7px 12px", background: "#0176d3", color: "#fff", fontSize: 12, fontWeight: 700 }}>
          {saving ? "Saving…" : "Save payout"}
        </button>
        {hasPayout ? (
          <>
            <button className="slds-button" type="button" disabled={saving} onClick={() => void onSave({ thirdPartyCommissionPaid: !payout.thirdPartyCommissionPaid, thirdPartyCommissionPaidAt: !payout.thirdPartyCommissionPaid ? new Date().toISOString() : "" })} style={{ border: "1px solid #c9c7c5", borderRadius: 4, padding: "7px 12px", background: "#fff", color: "#0176d3", fontSize: 12, fontWeight: 700 }}>
              Mark {payout.thirdPartyCommissionPaid ? "unpaid" : "paid"}
            </button>
            <button className="slds-button" type="button" disabled={saving} onClick={() => void onSave({ thirdPartyCommissionTo: "", thirdPartyCommissionAmount: 0, thirdPartyCommissionPaid: false, thirdPartyCommissionPaidAt: "" })} style={{ border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff", color: "#ba0517", padding: "7px 12px", fontSize: 12, fontWeight: 700 }}>
              Remove
            </button>
          </>
        ) : null}
        {payout.thirdPartyCommissionPaidAt ? <span style={{ marginLeft: "auto", color: "#64748b", fontSize: 10 }}>Paid {new Date(payout.thirdPartyCommissionPaidAt).toLocaleString()}</span> : null}
      </div>
    </div>
  );
}

type LeadJobDraft = {
  company_id: string;
  pickup_zip: string;
  delivery_zip: string;
  stops: string[];
  move_date: string;
  pickup_window_end: string;
  booked_move_date: string;
  price: string;
  notes: string;
  customer_notes: string;
  foreman_notes: string;
};

type CrewDraft = { crew_size: string; trucks: string; start_time: string; estimated_hours: string; travel_hours: string };

type ForemanOption = { id: string; name: string; companies?: Array<{ id: string; name: string }> };

class ErrorWithDetails extends Error {
  details: string[];

  constructor(message: string, details: string[]) {
    super(message);
    this.name = "ErrorWithDetails";
    this.details = details;
  }
}

function formatErrorDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (!detail || typeof detail !== "object") return String(detail || "Unknown validation error");
  const row = detail as { loc?: unknown; msg?: unknown };
  const message = typeof row.msg === "string" && row.msg.trim() ? row.msg.trim() : "Validation error";
  const loc = Array.isArray(row.loc)
    ? row.loc.map((part) => String(part)).filter((part) => part && part !== "body").join(".")
    : "";
  return loc ? `${loc}: ${message}` : message;
}

async function throwApiError(response: Response, fallback: string): Promise<never> {
  const httpError = `HTTP ${response.status}`;
  const body = await response.json().catch(() => null) as { detail?: unknown; message?: unknown; error?: unknown } | null;
  if (body) {
    if (typeof body.detail === "string" && body.detail.trim()) {
      throw new Error(body.detail.trim());
    }
    if (Array.isArray(body.detail) && body.detail.length) {
      throw new ErrorWithDetails(httpError, body.detail.map(formatErrorDetail));
    }
    const message = typeof body.message === "string" ? body.message : typeof body.error === "string" ? body.error : "";
    if (message.trim()) {
      throw new Error(message.trim());
    }
  }
  throw new Error(fallback || httpError);
}

type LeadDetailNavigationState = {
  backTo?: string;
  backLabel?: string;
  backOrigin?: string;
};

const USER_FIELDS = ["full_name", "phone_number", "email"];
const MOVE_FIELDS = [
  "pickup_zip",
  "delivery_zip",
  "move_size",
  "when_is_the_move?",
  "are_you_moving_within_the_state_or_out_of_state?",
];
const META_FIELDS = ["quote_number", "leadgen_id", "created_time", "created_at", "page_id", "form_id", "adgroup_id", "ad_id"];
const LEAD_STATUS_OPTIONS = [
  "new",
  "contacted",
  "quoted",
  "booked",
  "scheduled",
  "completed",
  "lost",
  "cancelled",
];

type SignedPdf = { id: string; job_id: string; kind: string; title: string; spot: number | null; signer_name: string; signed_at: string };

export default function LeadDetail() {
  const { leadId } = useParams<{ leadId: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const { token, user } = useAuth();
  const [lead, setLead] = useState<Lead | null>(null);
  // The tab's title: the client's name once the lead is loaded.
  const leadName = String(lead?.full_name || "").trim();
  useEffect(() => { if (leadName) setPageTitle(leadName); }, [leadName]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  // The side panel a link asks to open: Tasks (#tasks), or the chat (?chat=..., a new message's notice).
  const requestedPanel = location.hash === "#tasks" ? "tasks" : new URLSearchParams(location.search).has("chat") ? "chat" : undefined;
  const [activeTab, setActiveTab] = useState<"conversations" | "activity" | "logs">(() => requestedPanel === "tasks" ? 'activity' : 'conversations');
  const tasksSection = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (location.hash === '#tasks') setActiveTab('activity');
  }, [location.hash, leadId]);
  const [editingUser, setEditingUser] = useState(false);
  const [editName, setEditName] = useState("");
  const [editPhone, setEditPhone] = useState("");
  const [editEmail, setEditEmail] = useState("");
  // Extra phones and emails beside the main ones, edited with them.
  const [editContacts, setEditContacts] = useState<{ kind: "phone" | "email"; value: string }[]>([]);
  const [editMoveSize, setEditMoveSize] = useState("");
  const [editingMoveSize, setEditingMoveSize] = useState(false);
  const [savingUser, setSavingUser] = useState(false);
  const [refreshingSmartmoving, setRefreshingSmartmoving] = useState(false);
  const [changingSmartMovingLink, setChangingSmartMovingLink] = useState(false);
  const [companies, setCompanies] = useState<CompanyOption[]>([]);
  const [users, setUsers] = useState<UserOption[]>([]);
  const [companiesError, setCompaniesError] = useState("");
  const [editCompanyId, setEditCompanyId] = useState("");
  const [savingCompany, setSavingCompany] = useState(false);
  const [savingAssignedTo, setSavingAssignedTo] = useState(false);
  const [companyMenuOpen, setCompanyMenuOpen] = useState(false);
  const companyMenuRef = useRef<HTMLDivElement | null>(null);
  const [assignMenuOpen, setAssignMenuOpen] = useState(false);
  const assignMenuRef = useRef<HTMLDivElement | null>(null);
  const statusMenuRef = useRef<HTMLDivElement | null>(null);
  const statusMenuPopoverRef = useRef<HTMLDivElement | null>(null);
  const statusButtonRef = useRef<HTMLButtonElement | null>(null);
  const [attachments, setAttachments] = useState<LeadAttachment[]>([]);
  const [attachmentsLoading, setAttachmentsLoading] = useState(true);
  const [attachmentsError, setAttachmentsError] = useState("");
  const [uploadingCount, setUploadingCount] = useState(0);
  const [attachmentsQuery, setAttachmentsQuery] = useState("");
  const [attachmentsSort, setAttachmentsSort] = useState<"newest" | "name" | "size">("newest");
  const [selectedAttachmentIds, setSelectedAttachmentIds] = useState<string[]>([]);
  const [downloadingAttachments, setDownloadingAttachments] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [liveSwitchOpen, setLiveSwitchOpen] = useState(false);
  const [filesModalOpen, setFilesModalOpen] = useState(false);
  const [groupedAttachments, setGroupedAttachments] = useState<Record<string, LeadAttachment[]>>({});
  const [groupedAttachmentsLoading, setGroupedAttachmentsLoading] = useState(false);
  // The archived copies of signed PDFs, by job: shown with the job's files, read-only.
  const [signedPdfs, setSignedPdfs] = useState<Record<string, SignedPdf[]>>({});
  const [previewTitle, setPreviewTitle] = useState("");
  const [previewType, setPreviewType] = useState<"image" | "pdf" | "text" | "none">("none");
  const [previewText, setPreviewText] = useState("");
  const [previewUrl, setPreviewUrl] = useState("");
  const [renamingId, setRenamingId] = useState("");
  const [renameValue, setRenameValue] = useState("");
  const [savingStatus, setSavingStatus] = useState(false);
  const [savingPriority, setSavingPriority] = useState(false);
  const [priorityError, setPriorityError] = useState("");
  const [taskRevision, setTaskRevision] = useState(0);
  const [savingRepPaymentIndex, setSavingRepPaymentIndex] = useState<number | null>(null);
  // The payment being added (index -1) or edited.
  const [paymentDraft, setPaymentDraft] = useState<PaymentDraft | null>(null);
  const [savingPayout, setSavingPayout] = useState(false);
  const [statusMenuOpen, setStatusMenuOpen] = useState(false);
  const [statusMenuRect, setStatusMenuRect] = useState<{ top: number; left: number; width: number; height: number } | null>(null);
  const [deletingLead, setDeletingLead] = useState(false);
  const [copyModalOpen, setCopyModalOpen] = useState(false);
  const [copyCompanyId, setCopyCompanyId] = useState("");
  const [copyReferralSource, setCopyReferralSource] = useState("");
  const [copyReferralEdited, setCopyReferralEdited] = useState(false);
  const [copyAssignedTo, setCopyAssignedTo] = useState("");
  const [copyConflicts, setCopyConflicts] = useState<CopyConflict[]>([]);
  const [checkingCopyConflicts, setCheckingCopyConflicts] = useState(false);
  const [copyingLead, setCopyingLead] = useState(false);
  const [copyLeadError, setCopyLeadError] = useState("");
  const [copyLeadResult, setCopyLeadResult] = useState<CopyLeadResult | null>(null);
  const [defaultCommissionPercent, setDefaultCommissionPercent] = useState<number>(((1 - 0.035) / 3) * 100);
  const [commissionPercentByUserId, setCommissionPercentByUserId] = useState<Map<string, number>>(new Map());
  const [leadJobs, setLeadJobs] = useState<LeadJobItem[]>([]);
  const [foremen, setForemen] = useState<ForemanOption[]>([]);
  const [savingForemanJobId, setSavingForemanJobId] = useState("");
  const [jobsLoading, setJobsLoading] = useState(true);
  const [jobsError, setJobsError] = useState("");
  const [jobsErrorDetails, setJobsErrorDetails] = useState<string[]>([]);
  const [jobDrafts, setJobDrafts] = useState<Record<string, LeadJobDraft>>({});
  const [newJobDraft, setNewJobDraft] = useState<LeadJobDraft>({
    company_id: "",
    pickup_zip: "",
    delivery_zip: "",
    stops: [],
    move_date: "",
    pickup_window_end: "",
    booked_move_date: "",
    price: "",
    notes: "",
    customer_notes: "",
    foreman_notes: "",
  });
  const [addingJob, setAddingJob] = useState(false);
  const [savingJobId, setSavingJobId] = useState("");
  const [savingNoteJobId, setSavingNoteJobId] = useState("");
  const [crewDrafts, setCrewDrafts] = useState<Record<string, CrewDraft>>({});
  const [savingCrewJobId, setSavingCrewJobId] = useState("");
  const [deletingJobId, setDeletingJobId] = useState("");
  const [activeJobTabId, setActiveJobTabId] = useState("");
  // The job number just copied from its tab, for a moment's "Copied" feedback.
  const [noteTabByJob, setNoteTabByJob] = useState<Record<string, "customer_notes" | "notes" | "foreman_notes">>({});
  const [expandedMaterials, setExpandedMaterials] = useState<Record<string, boolean>>({});
  const consumedRouteJobRef = useRef("");
  const routeJobId = useMemo(() => {
    const params = new URLSearchParams(location.search);
    return (params.get("job_id") || "").trim();
  }, [location.search]);
  const navigationState = (location.state as LeadDetailNavigationState | null) || null;
  const backTo = navigationState?.backTo || (["dispatch", "foreman"].includes(user?.role || "") ? "/dispatch" : "/");
  const backLabel = navigationState?.backLabel || (user?.role === "dispatch" ? "← Back to Dispatch" : "← Back to Leads");

  function clearJobsError() {
    setJobsError("");
    setJobsErrorDetails([]);
  }

  function setJobsErrorFromReason(reason: unknown, fallback: string) {
    if (reason instanceof ErrorWithDetails) {
      setJobsError(reason.message);
      setJobsErrorDetails(reason.details);
      return;
    }
    setJobsError(reason instanceof Error ? reason.message : fallback);
    setJobsErrorDetails([]);
  }

  async function loadLead() {
    const res = await fetch(`${API_BASE}/api/leads/${leadId}`, { headers: authHeaders(token) });
    if (res.status === 404 && leadId) forgetRecentLead(user?.id, leadId);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    setLead(data);
    setEditCompanyId(String(data?.company_id || ""));
    rememberRecentLead(user?.id, data);
  }

  useEffect(() => {
    loadLead()
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [leadId, token]);

  useEffect(() => {
    if (!user || !["admin", "sales_rep"].includes(user.role)) {
      setCommissionPercentByUserId(new Map());
      return;
    }
    let cancelled = false;
    fetch(`${API_BASE}/api/users/sales-rep-commission-settings`, { headers: authHeaders(token) })
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data: CommissionSettingsResponse) => {
        const fallbackDefault = typeof data.default_percent === "number"
          ? data.default_percent
          : ((1 - 0.035) / 3) * 100;
        const nextMap = new Map<string, number>();
        for (const item of data.items || []) {
          if (!item || !item.user_id) continue;
          const effective = typeof item.effective_percent === "number" ? item.effective_percent : fallbackDefault;
          nextMap.set(item.user_id, effective);
        }
        if (!cancelled) {
          setDefaultCommissionPercent(fallbackDefault);
          setCommissionPercentByUserId(nextMap);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setDefaultCommissionPercent(((1 - 0.035) / 3) * 100);
          setCommissionPercentByUserId(new Map());
        }
      });

    return () => {
      cancelled = true;
    };
  }, [token, user?.role]);

  useEffect(() => {
    fetch(`${API_BASE}/api/companies/mine`, { headers: authHeaders(token) })
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data: unknown) => {
        const rows = Array.isArray(data) ? data : [];
        const nextCompanies = rows
          .map((row) => {
            const item = row as Record<string, unknown>;
            return {
              id: String(item.id || ""),
              name: String(item.name || ""),
              timezone: String(item.timezone || ""),
            };
          })
          .filter((c) => c.id);
        setCompanies(nextCompanies);
        setCompaniesError("");
      })
      .catch((err) => setCompaniesError(err.message));
  }, [token]);

  useEffect(() => {
    if (user?.role !== "admin") return;
    fetch(`${API_BASE}/api/users`, { headers: authHeaders(token) })
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data: unknown) => {
        const rows = Array.isArray(data) ? data : [];
        setUsers(
          rows
            .map((row) => {
              const item = row as Record<string, unknown>;
              return {
                id: String(item.id || ""),
                name: String(item.name || ""),
                role: String(item.role || ""),
              };
            })
            .filter((item) => item.id)
            .sort((a, b) => a.name.localeCompare(b.name))
        );
      })
      .catch(() => setUsers([]));
  }, [token, user?.role]);

  async function loadAttachments(jobId?: string) {
    const targetJobId = jobId ?? activeJobTabId;
    if (!targetJobId || targetJobId === "__new__") {
      setAttachments([]);
      setAttachmentsLoading(false);
      return;
    }
    setAttachmentsLoading(true);
    setAttachmentsError("");
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${targetJobId}/attachments`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
      const rows = Array.isArray(data.items) ? data.items : [];
      setAttachments(rows.map((row) => ({
        id: String(row.id || ""),
        job_id: String(row.job_id || targetJobId),
        file_name: String(row.file_name || ""),
        content_type: String(row.content_type || "application/octet-stream"),
        file_size: Number(row.file_size || 0),
        created_at: String(row.created_at || ""),
        external_url: String(row.external_url || ""),
        is_external_link: Boolean(row.is_external_link),
        external_source: String(row.external_source || ""),
        uploaded_by_name: String(row.uploaded_by_name || ""),
        document: Boolean(row.document),
      })));
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to load attachments");
      setAttachments([]);
    } finally {
      setAttachmentsLoading(false);
    }
  }

  function draftFromJob(item: LeadJobItem): LeadJobDraft {
    return {
      company_id: item.company_id || "",
      pickup_zip: item.pickup_zip || "",
      delivery_zip: item.delivery_zip || "",
      stops: [...item.stops],
      move_date: item.move_date || "",
      pickup_window_end: item.pickup_window_end || "",
      booked_move_date: item.booked_move_date || "",
      price: item.price == null ? "" : String(item.price),
      notes: item.notes || "",
      customer_notes: item.customer_notes || "",
      foreman_notes: item.foreman_notes || "",
    };
  }

  async function loadLeadJobs() {
    setJobsLoading(true);
    clearJobsError();
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/jobs`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
      const rows = Array.isArray(data.items) ? data.items : [];
      const parseStops = (raw: unknown): string[] => {
        const source = Array.isArray(raw) ? raw : [];
        return source
          .map((entry) => {
            if (typeof entry === "string") return entry.trim();
            if (entry && typeof entry === "object") return String((entry as Record<string, unknown>).address || "").trim();
            return "";
          })
          .filter((value) => value);
      };
      const parsed: LeadJobItem[] = rows.map((item) => ({
        id: String(item.id || ""),
        lead_id: String(item.lead_id || ""),
        company_id: String(item.company_id || ""),
        company_name: String(item.company_name || ""),
        dispatch_company_id: String(item.dispatch_company_id || ""),
        dispatch_company_name: String(item.dispatch_company_name || ""),
        job_order: Number(item.job_order || 0),
        number: String(item.number || ""),
        foreman_id: String(item.foreman_id || ""),
        foreman_name: String(item.foreman_name || ""),
        notes: String(item.notes || ""),
        customer_notes: String(item.customer_notes || ""),
        foreman_notes: String(item.foreman_notes || ""),
        crew_size: item.crew_size == null ? null : Number(item.crew_size),
        trucks: item.trucks == null ? null : Number(item.trucks),
        start_time: String(item.start_time || ""),
        estimated_hours: item.estimated_hours == null ? null : Number(item.estimated_hours),
        travel_hours: item.travel_hours == null ? null : Number(item.travel_hours),
        estimated_materials: Array.isArray(item.estimated_materials)
          ? item.estimated_materials.map((material) => {
              const row = material as Record<string, unknown>;
              return {
                id: String(row.id || ""),
                name: String(row.name || ""),
                description: String(row.description || ""),
                quantity: Number(row.materialsQuantity || 0),
                rate: Number(row.materialsRate || 0),
              };
            })
          : [],
        pickup_zip: String(item.pickup_zip || ""),
        delivery_zip: String(item.delivery_zip || ""),
        stops: parseStops(item.stops),
        move_date: String(item.move_date || ""),
        pickup_window_end: String(item.pickup_window_end || ""),
        booked_move_date: String(item.booked_move_date || ""),
        price: item.price == null ? null : Number(item.price),
        smartmoving_price: item.smartmoving_price == null ? null : Number(item.smartmoving_price),
        charges: Array.isArray(item.charges)
          ? item.charges.map((charge) => {
              const row = charge as Record<string, unknown>;
              return {
                id: String(row.id || ""),
                job_id: String(row.job_id || ""),
                name: String(row.name || ""),
                description: String(row.description || ""),
                sort_order: Number(row.sort_order || 0),
                subtotal: Number(row.subtotal || 0),
                discount_amount: Number(row.discount_amount || 0),
                total_cost: Number(row.total_cost || 0),
                source: String(row.source || ""),
              };
            })
          : [],
      }));
      setLeadJobs(parsed);
      setJobDrafts(Object.fromEntries(parsed.map((item) => [item.id, draftFromJob(item)])));
      setCrewDrafts(Object.fromEntries(parsed.map((item) => [item.id, crewDraftFromJob(item)])));
      setNewJobDraft((prev) => ({ ...prev, company_id: prev.company_id || String(lead?.company_id || "") }));
    } catch (err: unknown) {
      setJobsErrorFromReason(err, "Failed to load jobs");
      setLeadJobs([]);
      setJobDrafts({});
    } finally {
      setJobsLoading(false);
    }
  }

  useEffect(() => {
    void loadAttachments();
  }, [leadId, token]);

  useEffect(() => {
    if (!activeJobTabId || activeJobTabId === "__new__") {
      setAttachments([]);
      return;
    }
    void loadAttachments(activeJobTabId);
  }, [activeJobTabId]);

  useEffect(() => {
    void loadLeadJobs();
  }, [leadId, token]);

  useEffect(() => {
    if (!user || !["admin", "dispatch"].includes(user.role)) return;
    fetch(`${API_BASE}/api/users/foremen`, { headers: authHeaders(token) })
      .then((response) => response.ok ? response.json() : Promise.reject(new Error(`HTTP ${response.status}`)))
      .then((rows: ForemanOption[]) => setForemen(Array.isArray(rows) ? rows : []))
      .catch(() => setForemen([]));
  }, [token, user?.role]);

  async function assignJobForeman(jobId: string, foremanId: string) {
    if (!user || !["admin", "dispatch"].includes(user.role)) return;
    setSavingForemanJobId(jobId);
    clearJobsError();
    try {
      const response = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${jobId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ foreman_id: foremanId || null }),
      });
      if (!response.ok) await throwApiError(response, "Could not assign foreman");
      await loadLeadJobs();
    } catch (reason) {
      setJobsErrorFromReason(reason, "Could not assign foreman");
    } finally {
      setSavingForemanJobId("");
    }
  }

  useEffect(() => {
    setNewJobDraft((prev) => ({ ...prev, company_id: prev.company_id || String(lead?.company_id || "") }));
  }, [lead?.company_id]);

  useEffect(() => {
    if (leadJobs.length === 0) {
      setActiveJobTabId("");
      return;
    }
    if (activeJobTabId === "__new__") return;
    if (
      routeJobId &&
      consumedRouteJobRef.current !== routeJobId &&
      leadJobs.some((job) => job.id === routeJobId)
    ) {
      consumedRouteJobRef.current = routeJobId;
      setActiveJobTabId(routeJobId);
      return;
    }
    if (!activeJobTabId || !leadJobs.some((job) => job.id === activeJobTabId)) {
      setActiveJobTabId(leadJobs[0].id);
    }
  }, [leadJobs, activeJobTabId, routeJobId]);

  async function saveJob(jobId: string) {
    if (user?.role === "dispatch") {
      setJobsError("Dispatch users are read-only");
      setJobsErrorDetails([]);
      return;
    }
    const draft = jobDrafts[jobId];
    if (!draft) return;
    setSavingJobId(jobId);
    clearJobsError();
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${jobId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({
          company_id: draft.company_id,
          pickup_zip: draft.pickup_zip,
          delivery_zip: draft.delivery_zip,
          stops: draft.stops,
          move_date: draft.move_date,
          pickup_window_end: draft.pickup_window_end,
          booked_move_date: draft.booked_move_date,
          price: draft.price.trim() === "" ? null : Number(draft.price),
          notes: draft.notes,
          customer_notes: draft.customer_notes,
          foreman_notes: draft.foreman_notes,
        }),
      });
      if (!res.ok) await throwApiError(res, "Failed to save job");
      await Promise.all([loadLeadJobs(), loadLead()]);
    } catch (err: unknown) {
      setJobsErrorFromReason(err, "Failed to save job");
    } finally {
      setSavingJobId("");
    }
  }

  async function addJob() {
    if (user?.role === "dispatch") {
      setJobsError("Dispatch users are read-only");
      setJobsErrorDetails([]);
      return;
    }
    setAddingJob(true);
    clearJobsError();
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/jobs`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({
          company_id: newJobDraft.company_id || String(lead?.company_id || ""),
          pickup_zip: newJobDraft.pickup_zip,
          delivery_zip: newJobDraft.delivery_zip,
          stops: newJobDraft.stops,
          move_date: newJobDraft.move_date,
          booked_move_date: newJobDraft.booked_move_date,
          price: newJobDraft.price.trim() === "" ? null : Number(newJobDraft.price),
          notes: newJobDraft.notes,
          customer_notes: newJobDraft.customer_notes,
          foreman_notes: newJobDraft.foreman_notes,
        }),
      });
      if (!res.ok) await throwApiError(res, "Failed to add job");
      setNewJobDraft({
        company_id: String(lead?.company_id || ""),
        pickup_zip: "",
        delivery_zip: "",
        stops: [],
        move_date: "",
        pickup_window_end: "",
        booked_move_date: "",
        price: "",
        notes: "",
        customer_notes: "",
        foreman_notes: "",
      });
      await loadLeadJobs();
    } catch (err: unknown) {
      setJobsErrorFromReason(err, "Failed to add job");
    } finally {
      setAddingJob(false);
    }
  }

  async function deleteJob(jobId: string) {
    if (user?.role === "dispatch") {
      setJobsError("Dispatch users are read-only");
      setJobsErrorDetails([]);
      return;
    }
    setDeletingJobId(jobId);
    clearJobsError();
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${jobId}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!res.ok) await throwApiError(res, "Failed to delete job");
      await loadLeadJobs();
    } catch (err: unknown) {
      setJobsErrorFromReason(err, "Failed to delete job");
    } finally {
      setDeletingJobId("");
    }
  }

  async function uploadAttachments(files: File[], jobId = activeJobTabId) {
    if (files.length === 0) return;
    if (!jobId || jobId === "__new__") {
      setAttachmentsError("Please select a job before uploading files.");
      return;
    }
    setUploadingCount(files.length);
    setAttachmentsError("");
    try {
      for (const file of files) {
        const form = new FormData();
        form.append("file", file);
        const uploadUrl = jobId === "__general__"
          ? `${API_BASE}/api/leads/${leadId}/attachments`
          : `${API_BASE}/api/leads/${leadId}/jobs/${jobId}/attachments`;
        const res = await fetch(uploadUrl, {
          method: "POST",
          headers: authHeaders(token),
          body: form,
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
          throw new Error(String((err as { detail?: unknown }).detail || `HTTP ${res.status}`));
        }
        setUploadingCount((v) => Math.max(0, v - 1));
      }
      if (jobId !== "__general__") await loadAttachments(jobId);
      if (filesModalOpen) await loadAllJobAttachments();
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to upload attachment");
    } finally {
      setUploadingCount(0);
    }
  }

  async function downloadAttachment(attachmentId: string, fileName: string, jobId = activeJobTabId) {
    setAttachmentsError("");
    try {
      const downloadUrl = jobId === "__general__"
        ? `${API_BASE}/api/leads/${leadId}/attachments/${attachmentId}/download`
        : `${API_BASE}/api/leads/${leadId}/jobs/${jobId}/attachments/${attachmentId}/download`;
      const res = await fetch(downloadUrl, {
        headers: authHeaders(token),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = fileName || "attachment";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(objectUrl);
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to download attachment");
    }
  }

  async function deleteAttachment(attachmentId: string, jobId = activeJobTabId) {
    setAttachmentsError("");
    try {
      const deleteUrl = jobId === "__general__"
        ? `${API_BASE}/api/leads/${leadId}/attachments/${attachmentId}`
        : `${API_BASE}/api/leads/${leadId}/jobs/${jobId}/attachments/${attachmentId}`;
      const res = await fetch(deleteUrl, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (jobId !== "__general__") await loadAttachments(jobId);
      if (filesModalOpen) await loadAllJobAttachments();
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to delete attachment");
    }
  }

  async function renameAttachment(attachmentId: string, fileName: string, jobId = activeJobTabId) {
    const nextName = fileName.trim();
    if (!nextName) return;
    setAttachmentsError("");
    try {
      const renameUrl = jobId === "__general__"
        ? `${API_BASE}/api/leads/${leadId}/attachments/${attachmentId}`
        : `${API_BASE}/api/leads/${leadId}/jobs/${jobId}/attachments/${attachmentId}`;
      const res = await fetch(renameUrl, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ file_name: nextName }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (jobId !== "__general__") await loadAttachments(jobId);
      if (filesModalOpen) await loadAllJobAttachments();
      setRenamingId("");
      setRenameValue("");
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to rename attachment");
    }
  }

  async function openPreview(attachmentId: string, fileName: string, contentType: string, jobId = activeJobTabId) {
    setAttachmentsError("");
    try {
      const previewEndpoint = jobId === "__general__"
        ? `${API_BASE}/api/leads/${leadId}/attachments/${attachmentId}/download`
        : `${API_BASE}/api/leads/${leadId}/jobs/${jobId}/attachments/${attachmentId}/download`;
      const res = await fetch(previewEndpoint, {
        headers: authHeaders(token),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);

      if (previewUrl) URL.revokeObjectURL(previewUrl);
      setPreviewUrl(objectUrl);
      setPreviewTitle(fileName || "Preview");

      const lowerName = (fileName || "").toLowerCase();
      const type = (contentType || blob.type || "").toLowerCase();
      const signature = await blob.slice(0, 5).text();
      const isImage = type.startsWith("image/") || /\.(png|jpg|jpeg|gif|webp|bmp|svg)$/.test(lowerName);
      const isPdf = type.includes("pdf") || lowerName.endsWith(".pdf") || signature === "%PDF-";
      const isText = type.startsWith("text/") || /\.(txt|md|csv|json|log|xml)$/.test(lowerName);

      if (isImage) {
        setPreviewType("image");
        setPreviewText("");
      } else if (isPdf) {
        setPreviewType("pdf");
        setPreviewText("");
      } else if (isText) {
        setPreviewType("text");
        setPreviewText(await blob.text());
      } else {
        // Fallback for opaque binary responses from external systems.
        window.open(objectUrl, "_blank", "noopener,noreferrer");
        setPreviewType("none");
        setPreviewText("");
        return;
      }
      setPreviewOpen(true);
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to preview attachment");
    }
  }

  function closePreview() {
    setPreviewOpen(false);
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      setPreviewUrl("");
    }
    setPreviewType("none");
    setPreviewText("");
    setPreviewTitle("");
  }

  function fileIcon(name: string) {
    const lower = name.toLowerCase();
    if (/(\.png|\.jpg|\.jpeg|\.gif|\.webp|\.bmp|\.svg)$/.test(lower)) return "IMG";
    if (lower.endsWith(".pdf")) return "PDF";
    if (/(\.doc|\.docx)$/.test(lower)) return "DOC";
    if (/(\.xls|\.xlsx|\.csv)$/.test(lower)) return "XLS";
    if (/(\.zip|\.rar|\.7z)$/.test(lower)) return "ZIP";
    return "FILE";
  }

  const filteredAttachments = useMemo(() => {
    const q = attachmentsQuery.trim().toLowerCase();
    let rows = attachments.filter((a) => {
      if (!q) return true;
      return a.file_name.toLowerCase().includes(q) || (a.uploaded_by_name || "").toLowerCase().includes(q);
    });
    rows = [...rows];
    if (attachmentsSort === "name") rows.sort((a, b) => a.file_name.localeCompare(b.file_name));
    if (attachmentsSort === "size") rows.sort((a, b) => (b.file_size || 0) - (a.file_size || 0));
    if (attachmentsSort === "newest") rows.sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""));
    return rows;
  }, [attachments, attachmentsQuery, attachmentsSort]);

  const quickAttachments = useMemo(() => {
    return [...attachments]
      .sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""))
      .slice(0, 6);
  }, [attachments]);

  const groupedFilesForDisplay = useMemo(() => {
    const q = attachmentsQuery.trim().toLowerCase();
    return leadJobs.map((job) => {
      let rows = [...(groupedAttachments[job.id] || [])].filter((attachment) => {
        if (!q) return true;
        return attachment.file_name.toLowerCase().includes(q)
          || (attachment.uploaded_by_name || "").toLowerCase().includes(q);
      });
      if (attachmentsSort === "name") rows.sort((a, b) => a.file_name.localeCompare(b.file_name));
      if (attachmentsSort === "size") rows.sort((a, b) => (b.file_size || 0) - (a.file_size || 0));
      if (attachmentsSort === "newest") rows.sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""));
      return { job, attachments: rows };
    });
  }, [attachmentsQuery, attachmentsSort, groupedAttachments, leadJobs]);

  const generalFilesForDisplay = useMemo(() => {
    const q = attachmentsQuery.trim().toLowerCase();
    const rows = [...(groupedAttachments.__general__ || [])].filter((attachment) => {
      if (!q) return true;
      return attachment.file_name.toLowerCase().includes(q)
        || (attachment.uploaded_by_name || "").toLowerCase().includes(q);
    });
    if (attachmentsSort === "name") rows.sort((a, b) => a.file_name.localeCompare(b.file_name));
    if (attachmentsSort === "size") rows.sort((a, b) => (b.file_size || 0) - (a.file_size || 0));
    if (attachmentsSort === "newest") rows.sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""));
    return rows;
  }, [attachmentsQuery, attachmentsSort, groupedAttachments]);

  const allModalAttachments = useMemo(
    () => Object.values(groupedAttachments).flat(),
    [groupedAttachments],
  );

  useEffect(() => {
    function onDocMouseDown(event: MouseEvent) {
      const target = event.target as Node;
      if (companyMenuRef.current && !companyMenuRef.current.contains(target)) {
        setCompanyMenuOpen(false);
      }
      if (assignMenuRef.current && !assignMenuRef.current.contains(target)) {
        setAssignMenuOpen(false);
      }
      if (
        statusMenuRef.current
        && !statusMenuRef.current.contains(target)
        && !statusMenuPopoverRef.current?.contains(target)
      ) {
        setStatusMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocMouseDown);
    return () => document.removeEventListener("mousedown", onDocMouseDown);
  }, []);

  useEffect(() => {
    if (!statusMenuOpen) return;

    function updateStatusMenuRect() {
      const node = statusButtonRef.current;
      if (!node) return;
      const rect = node.getBoundingClientRect();
      setStatusMenuRect({ top: rect.bottom + 8, left: rect.left, width: rect.width, height: rect.height });
    }

    updateStatusMenuRect();
    window.addEventListener("resize", updateStatusMenuRect);
    window.addEventListener("scroll", updateStatusMenuRect, true);
    return () => {
      window.removeEventListener("resize", updateStatusMenuRect);
      window.removeEventListener("scroll", updateStatusMenuRect, true);
    };
  }, [statusMenuOpen]);

  if (loading) return <p style={{ padding: 24 }}>Loading…</p>;
  if (error)
    return <p style={{ padding: 24, color: "#ba0517" }}>Error: {error}</p>;
  if (!lead) return <p style={{ padding: 24 }}>Lead not found.</p>;
  const canEditCompany = user?.role === "admin";
  const isDispatchUser = user?.role === "dispatch";
  const isForemanUser = user?.role === "foreman";
  const canViewLeadCommunications = user?.role === "admin" || user?.role === "sales_rep";
  // The new look shows chat, tasks and log in a right-hand column instead of the floating drawer.
  const aurora = getUiMode() === "aurora";
  const canRefreshSmartMoving = user?.role === "admin" || user?.role === "sales_rep" || user?.role === "dispatch";
  const canEditLead = !isDispatchUser && !isForemanUser;
  const canEditJobs = !isDispatchUser && !isForemanUser;

  // The lead's chat: its Facebook ID (facebook_user_id). The saved inbox_url is not used.
  const inboxUrl = lead.inbox_url ? String(lead.inbox_url) : "";
  const chatUserId = lead.user_id ? String(lead.user_id) : "";
  const instagramUserId = lead.instagram_user_id ? String(lead.instagram_user_id) : "";

  const allKeys = Object.keys(lead).filter((k) => !HIDDEN_FIELDS.has(k));
  const categorized = new Set([...USER_FIELDS, ...MOVE_FIELDS, ...META_FIELDS]);
  const otherFields = allKeys.filter((k) => !categorized.has(k));

  const sectionStyle: React.CSSProperties = {
    marginBottom: 16,
    border: "1px solid #dddbda",
    borderRadius: 4,
    overflow: "hidden",
    background: "#fff",
    boxShadow: "0 1px 2px rgba(0,0,0,.06)",
  };
  const sectionHeader: React.CSSProperties = {
    padding: "10px 16px",
    background: "#f3f2f2",
    fontWeight: 700,
    fontSize: 12,
    borderBottom: "1px solid #dddbda",
    color: "#3e3e3c",
    textTransform: "uppercase",
    letterSpacing: "0.05em",
  };
  const cellLabel: React.CSSProperties = {
    padding: "9px 16px",
    borderBottom: "1px solid #f3f2f2",
    fontWeight: 600,
    width: 190,
    color: "#706e6b",
    verticalAlign: "top",
    fontSize: 13,
  };
  const cellValue: React.CSSProperties = {
    padding: "9px 16px",
    borderBottom: "1px solid #f3f2f2",
    wordBreak: "break-word",
    userSelect: "text",
    fontSize: 13,
    color: "#181818",
  };

  const estimatedTotalData = (() => {
    // The total of all the lead's jobs, added up from their prices and charges as they are now. Tax, which only
    // SmartMoving sends, is kept from the lead's saved total.
    if (jobsLoading || jobsError) return null;
    const raw = lead.estimatedTotal ?? lead.estimated_total;
    const saved = raw && typeof raw === "object" ? raw as Record<string, unknown> : {};
    const tax = Number(saved.tax ?? 0) || 0;
    const taxableAmount = Number(saved.taxableAmount ?? saved.taxable_amount ?? 0) || 0;
    const pricedJobs = leadJobs.filter(job => job.price != null || job.charges.length > 0);
    if (!pricedJobs.length) return null;
    const cents = (value: number) => Math.round(value * 100);
    // The same lines as each job's Charges box; the saved price only for a job without lines.
    const finalCents = pricedJobs.reduce((sum, job) => sum + (job.charges.length || job.price == null
      ? job.charges.reduce((total, charge) => total + cents(charge.total_cost), 0)
      : cents(job.price)), 0);
    const discountCents = pricedJobs.reduce((sum, job) => sum + job.charges.reduce((total, charge) => total + cents(charge.discount_amount), 0), 0);
    if (finalCents <= 0) return null;
    return { subtotal: (finalCents + discountCents) / 100, taxableAmount, tax, finalTotal: (finalCents + cents(tax)) / 100 };
  })();

  const estimatedDiscountAmount = estimatedTotalData
    ? Math.max(0, estimatedTotalData.subtotal - estimatedTotalData.finalTotal)
    : 0;
  const showEstimatedDiscount = Boolean(estimatedTotalData && estimatedDiscountAmount > 0);
  const estimatedDiscountPercent = showEstimatedDiscount && estimatedTotalData && estimatedTotalData.subtotal > 0
    ? (estimatedDiscountAmount / estimatedTotalData.subtotal) * 100
    : 0;

  const paymentsData = (() => {
    const raw = lead.payments;
    if (!Array.isArray(raw)) return [];
    return raw
      .map((row) => {
        if (!row || typeof row !== "object") return null;
        const item = row as Record<string, unknown>;
        const amount = Number(item.amount ?? 0);
        if (!Number.isFinite(amount)) return null;
        return {
          id: String(item.id ?? ""),
          source: String(item.source ?? ""),
          amount,
          takenByUser: String(item.takenByUser ?? "").trim(),
          paidAt: String(item.paidAt ?? ""),
          method: String(item.method ?? ""),
          confirmationNumber: String(item.confirmationNumber ?? ""),
          repPaid: Boolean(item.repPaid ?? false),
          repPaidAt: String(item.repPaidAt ?? "").trim(),
          repCommissionPercent: item.repCommissionPercent == null ? null : Number(item.repCommissionPercent),
          repCommissionAmount: item.repCommissionAmount == null ? null : Number(item.repCommissionAmount),
        };
      })
      .filter((row): row is {
        id: string;
        source: string;
        amount: number;
        takenByUser: string;
        paidAt: string;
        method: string;
        confirmationNumber: string;
        repPaid: boolean;
        repPaidAt: string;
        repCommissionPercent: number | null;
        repCommissionAmount: number | null;
      } => row !== null);
  })();
  const paymentsTotal = paymentsData.reduce((sum, payment) => sum + payment.amount, 0);
  // The lead's one third-party payout. Each payment's rep commission is figured after its share of it.
  const thirdPartyPayout: ThirdPartyPayout = (() => {
    const item = (lead.thirdPartyPayout && typeof lead.thirdPartyPayout === "object" ? lead.thirdPartyPayout : {}) as Record<string, unknown>;
    return {
      thirdPartyCommissionTo: String(item.thirdPartyCommissionTo ?? ""),
      thirdPartyCommissionAmount: Number(item.thirdPartyCommissionAmount ?? 0),
      thirdPartyCommissionPaid: Boolean(item.thirdPartyCommissionPaid ?? false),
      thirdPartyCommissionPaidAt: String(item.thirdPartyCommissionPaidAt ?? ""),
    };
  })();
  const payoutShare = (amount: number) => paymentsTotal > 0 ? thirdPartyPayout.thirdPartyCommissionAmount * amount / paymentsTotal : 0;
  const assignedToRole = String(
    lead.assigned_to_role
    || users.find((item) => item.id === String(lead.assigned_to || ""))?.role
    || "",
  );
  const hasRepCommission = assignedToRole === "sales_rep";
  const isAssignedSalesRep = user?.role === "sales_rep"
    && String(user.id || "") === String(lead.assigned_to || "");
  const canViewRepCommission = hasRepCommission && (user?.role === "admin" || isAssignedSalesRep);
  const canManageRepPayments = hasRepCommission && user?.role === "admin";
  const canEditPayments = user?.role === "admin" || user?.role === "sales_rep";

  function formatMoney(value: number): string {
    return `$${value.toFixed(2)}`;
  }

  function repPaidCommissionAmount(paymentAmount: number, thirdPartyAmount = 0, overrideAmount: number | null = null): number {
    if (!hasRepCommission) return 0;
    if (overrideAmount != null && Number.isFinite(overrideAmount)) return overrideAmount;
    const assignedTo = String(lead?.assigned_to || "").trim();
    const commissionPercent = assignedTo
      ? (commissionPercentByUserId.get(assignedTo) ?? defaultCommissionPercent)
      : defaultCommissionPercent;
    const commissionableAmount = Math.max(0, paymentAmount - Math.max(0, thirdPartyAmount));
    return commissionableAmount * (commissionPercent / 100);
  }

  function repPaidCommissionRatePercent(overridePercent: number | null = null): number {
    if (!hasRepCommission) return 0;
    if (overridePercent != null && Number.isFinite(overridePercent)) return overridePercent;
    const assignedTo = String(lead?.assigned_to || "").trim();
    if (!assignedTo) return defaultCommissionPercent;
    return commissionPercentByUserId.get(assignedTo) ?? defaultCommissionPercent;
  }

  // Disconnect keeps the SmartMoving id aside; Reconnect puts the same id back (not after a signed estimate).
  async function changeSmartMovingLink(action: "disconnect" | "reconnect") {
    const question = action === "disconnect"
      ? `Disconnect this lead from SmartMoving? SmartMoving's updates will no longer change it. Its jobs, prices and files stay as they are, and ${user?.role === "admin" ? "you" : "an admin"} can reconnect it later.`
      : `Reconnect this lead to SmartMoving opportunity ${String(lead?.smartmoving_reconnect_id || "")}? SmartMoving's updates will change it again from the next one.`;
    if (!window.confirm(question)) return;
    setChangingSmartMovingLink(true);
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/smartmoving/${action}`, { method: "POST", headers: authHeaders(token) });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(body?.detail || `HTTP ${res.status}`));
      setLead(body);
    } catch (e) {
      alert(`Failed to ${action}: ${e instanceof Error ? e.message : "error"}`);
    } finally {
      setChangingSmartMovingLink(false);
    }
  }

  function renderRow(key: string) {
    // Priority and referral source are in the lead header.
    if (key === "meta_platform" || key === "priority" || key === "referral_source") return null;
    const isQuoteNumber = key === "quote_number";
    const val = lead![key];
    if (key === "leadgen_id" && lead?.smartmoving_id) return null;
    const isCreationTime = key === "created_time" || key === "created_at";
    const isSmartMovingId = key === "smartmoving_id";
    // A disconnected lead that can take its SmartMoving id back keeps the row, to reconnect it.
    const reconnectId = isSmartMovingId && user?.role === "admin" ? String(lead?.smartmoving_reconnect_id || "") : "";
    if ((val == null || val === "") && !isCreationTime && !isQuoteNumber && !reconnectId) return null;
    const isInbox = key === "inbox_url";
    if (isInbox && !String(val).trim().startsWith("http")) return null;
    return (
      <tr key={key}>
        <td style={cellLabel}>{key === "user_id" ? "Meta ID" : isQuoteNumber ? "SmartMoving Quote Number" : formatLabel(key)}</td>
        <td style={cellValue}>
          {isInbox ? (
            <a href={String(val)} target="_blank" rel="noopener noreferrer">
              Open Inbox
            </a>
          ) : isSmartMovingId ? (
            <span style={{ display: "inline-flex", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
              {val ? <a href={`https://app.smartmoving.com/opportunities/${encodeURIComponent(String(val))}/sales`} target="_blank" rel="noopener noreferrer" style={{ color: "#0176d3" }}>
                {String(val)}
              </a> : <span style={{ color: "#64748b" }}>Disconnected ({reconnectId})</span>}
              {(user?.role === "admin" && (val || reconnectId)) || (user?.role === "sales_rep" && val) ? <button type="button" className="slds-button" disabled={changingSmartMovingLink}
                onClick={() => void changeSmartMovingLink(val ? "disconnect" : "reconnect")}
                style={{ padding: "3px 10px", border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff", color: val ? "#b91c1c" : "#0b5cab", fontSize: 12, fontWeight: 600, cursor: "pointer" }}>
                {changingSmartMovingLink ? (val ? "Disconnecting..." : "Reconnecting...") : val ? "Disconnect" : "Reconnect"}
              </button> : null}
            </span>
          ) : (
            (isCreationTime || isQuoteNumber) && (val == null || val === "") ? "—" : formatValue(key, val)
          )}
        </td>
      </tr>
    );
  }

  function renderSection(title: string, keys: string[]) {
    const present = keys.filter((k) => k === "quote_number" || allKeys.includes(k));
    if (present.length === 0) return null;
    return (
      <div style={sectionStyle}>
        <div style={sectionHeader}>{title}</div>
        <table style={{ width: "100%", borderCollapse: "collapse" }}>
          <tbody>{present.map(renderRow)}</tbody>
        </table>
      </div>
    );
  }

  async function deleteLead() {
    if (!leadId) return;
    if (!window.confirm("Delete this lead and all related records? This cannot be undone.")) return;
    setDeletingLead(true);
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(String((err as { detail?: unknown }).detail || `HTTP ${res.status}`));
      }
      navigate(backTo);
    } catch (e) {
      alert(`Failed to delete lead: ${e instanceof Error ? e.message : "error"}`);
    } finally {
      setDeletingLead(false);
    }
  }

  // Saves one payment's changed fields and puts the saved payment back in its place.
  async function savePayment(paymentIndex: number, changes: Record<string, unknown>) {
    const payment = paymentsData[paymentIndex];
    if (!leadId || !payment) return false;
    setSavingRepPaymentIndex(paymentIndex);
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/payments/${encodeURIComponent(payment.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify(changes),
      });
      const saved = await res.json().catch(() => null);
      if (!res.ok) throw new Error(saved?.detail || `HTTP ${res.status}`);
      setLead((current) => current ? { ...current, payments: paymentsData.map((row, index) => index === paymentIndex ? saved : row) } : current);
      return true;
    } catch (e) {
      alert(`Failed to update payment: ${e instanceof Error ? e.message : "error"}`);
      return false;
    } finally {
      setSavingRepPaymentIndex(null);
    }
  }

  async function addPayment(amount: number, takenByUser: string, paidAt: string, method: string) {
    if (!leadId) return false;
    setSavingRepPaymentIndex(paymentsData.length);
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/payments`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ amount, takenByUser, paidAt, method }),
      });
      const saved = await res.json().catch(() => null);
      if (!res.ok) throw new Error(saved?.detail || `HTTP ${res.status}`);
      setLead((current) => current ? { ...current, payments: [...paymentsData, saved] } : current);
      return true;
    } catch (e) {
      alert(`Failed to add payment: ${e instanceof Error ? e.message : "error"}`);
      return false;
    } finally {
      setSavingRepPaymentIndex(null);
    }
  }

  async function deletePayment(paymentIndex: number) {
    const payment = paymentsData[paymentIndex];
    if (!leadId || !payment || !window.confirm(`Delete the ${formatMoney(payment.amount)} payment?`)) return;
    setSavingRepPaymentIndex(paymentIndex);
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/payments/${encodeURIComponent(payment.id)}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      const body = await res.json().catch(() => null);
      if (!res.ok) throw new Error(body?.detail || `HTTP ${res.status}`);
      setLead((current) => current ? { ...current, payments: paymentsData.filter((_, index) => index !== paymentIndex) } : current);
    } catch (e) {
      alert(`Failed to delete payment: ${e instanceof Error ? e.message : "error"}`);
    } finally {
      setSavingRepPaymentIndex(null);
    }
  }

  async function setRepPaymentPaid(paymentIndex: number, nextPaid: boolean) {
    if (!canManageRepPayments) return;
    const payment = paymentsData[paymentIndex];
    if (!payment) return;
    await savePayment(paymentIndex, { repPaid: nextPaid, repPaidAt: nextPaid ? (payment.repPaidAt || new Date().toISOString()) : "" });
  }

  async function downloadAttachments(attachmentIds?: string[]) {
    setAttachmentsError("");
    setDownloadingAttachments(true);
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/attachments/download`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ attachment_ids: attachmentIds?.length ? attachmentIds : null }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = `${lead?.full_name || "lead"}-files.zip`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(objectUrl);
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to download files");
    } finally {
      setDownloadingAttachments(false);
    }
  }

  function toggleAttachmentSelection(attachmentId: string) {
    setSelectedAttachmentIds((current) => current.includes(attachmentId)
      ? current.filter((id) => id !== attachmentId)
      : [...current, attachmentId]);
  }

  async function updateRepCommissionOverride(paymentIndex: number, percent: number | null, amount: number | null) {
    if (!canManageRepPayments) return;
    await savePayment(paymentIndex, { repCommissionPercent: percent, repCommissionAmount: amount });
  }

  async function moveAttachmentToJob(attachmentId: string, targetJobId: string) {
    if (user?.role !== "admin" || !attachmentId || !targetJobId) return;
    setAttachmentsError("");
    try {
      const response = await fetch(`${API_BASE}/api/leads/${leadId}/attachments/${attachmentId}/job`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ job_id: targetJobId === "__general__" ? null : targetJobId }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(body?.detail || `HTTP ${response.status}`);
      await loadAllJobAttachments();
      if (activeJobTabId && activeJobTabId !== "__new__") await loadAttachments(activeJobTabId);
    } catch (reason) {
      setAttachmentsError(reason instanceof Error ? reason.message : "Failed to move file");
    }
  }

  function startAttachmentDrag(event: React.DragEvent, attachmentId: string) {
    if (user?.role !== "admin") return;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("application/x-moving-crm-attachment", attachmentId);
  }

  function dropAttachment(event: React.DragEvent, targetJobId: string) {
    if (user?.role !== "admin") return;
    event.preventDefault();
    const attachmentId = event.dataTransfer.getData("application/x-moving-crm-attachment");
    if (attachmentId) void moveAttachmentToJob(attachmentId, targetJobId);
  }

  async function saveDispatchCompany(jobId: string, companyId: string) {
    setSavingJobId(jobId);
    clearJobsError();
    try {
      const response = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${jobId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ dispatch_company_id: companyId || null }),
      });
      if (!response.ok) await throwApiError(response, "Failed to save subcontractor");
      const updated = await response.json() as LeadJobItem;
      setLeadJobs((current) => current.map((job) => job.id === jobId ? {
        ...job, dispatch_company_id: updated.dispatch_company_id,
        dispatch_company_name: updated.dispatch_company_name,
      } : job));
    } catch (reason) {
      setJobsErrorFromReason(reason, "Failed to save subcontractor");
    } finally {
      setSavingJobId("");
    }
  }

  function crewDraftFromJob(item: LeadJobItem): CrewDraft {
    const text = (value: number | null) => value == null ? "" : String(value);
    return { crew_size: text(item.crew_size), trucks: text(item.trucks), start_time: item.start_time,
      estimated_hours: text(item.estimated_hours), travel_hours: text(item.travel_hours) };
  }

  async function saveJobCrew(jobId: string) {
    const draft = crewDrafts[jobId];
    if (!draft) return;
    const number = (value: string) => value.trim() === "" ? null : Number(value);
    const changes = {
      crew_size: number(draft.crew_size), trucks: number(draft.trucks), start_time: draft.start_time.trim(),
      estimated_hours: number(draft.estimated_hours), travel_hours: number(draft.travel_hours),
    };
    setSavingCrewJobId(jobId);
    clearJobsError();
    try {
      const response = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${jobId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify(changes),
      });
      if (!response.ok) await throwApiError(response, "Failed to save crew and schedule");
      setLeadJobs((current) => current.map((job) => job.id === jobId ? { ...job, ...changes } : job));
    } catch (reason) {
      setJobsErrorFromReason(reason, "Failed to save crew and schedule");
    } finally {
      setSavingCrewJobId("");
    }
  }

  async function saveJobNotes(jobId: string, field: "customer_notes" | "notes" | "foreman_notes") {
    const draft = jobDrafts[jobId];
    if (!draft) return;
    setSavingNoteJobId(jobId);
    clearJobsError();
    try {
      const response = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${jobId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ [field]: draft[field] }),
      });
      if (!response.ok) await throwApiError(response, "Failed to save job notes");
      await loadLeadJobs();
    } catch (reason) {
      setJobsErrorFromReason(reason, "Failed to save job notes");
    } finally {
      setSavingNoteJobId("");
    }
  }

  async function loadAllJobAttachments() {
    setGroupedAttachmentsLoading(true);
    setAttachmentsError("");
    try {
      const entries = await Promise.all(leadJobs.map(async (job) => {
        const res = await fetch(`${API_BASE}/api/leads/${leadId}/jobs/${job.id}/attachments`, { headers: authHeaders(token) });
        if (!res.ok) throw new Error(`Could not load files for Job ${job.job_order}`);
        const data = (await res.json()) as { items?: Array<Record<string, unknown>> };
        const rows = Array.isArray(data.items) ? data.items : [];
        return [job.id, rows.map((row) => ({
          id: String(row.id || ""),
          job_id: job.id,
          file_name: String(row.file_name || ""),
          content_type: String(row.content_type || "application/octet-stream"),
          file_size: Number(row.file_size || 0),
          created_at: String(row.created_at || ""),
          external_url: String(row.external_url || ""),
          is_external_link: Boolean(row.is_external_link),
          external_source: String(row.external_source || ""),
          uploaded_by_name: String(row.uploaded_by_name || ""),
          document: Boolean(row.document),
        }))] as const;
      }));
      const generalResponse = await fetch(`${API_BASE}/api/leads/${leadId}/attachments`, { headers: authHeaders(token) });
      if (!generalResponse.ok) throw new Error("Could not load general files");
      const generalData = (await generalResponse.json()) as { items?: Array<Record<string, unknown>> };
      const generalRows = (Array.isArray(generalData.items) ? generalData.items : [])
        .filter((row) => !String(row.job_id || "").trim())
        .map((row) => ({
          id: String(row.id || ""),
          job_id: "",
          file_name: String(row.file_name || ""),
          content_type: String(row.content_type || "application/octet-stream"),
          file_size: Number(row.file_size || 0),
          created_at: String(row.created_at || ""),
          external_url: String(row.external_url || ""),
          is_external_link: Boolean(row.is_external_link),
          external_source: String(row.external_source || ""),
          uploaded_by_name: String(row.uploaded_by_name || ""),
        }));
      setGroupedAttachments({ ...Object.fromEntries(entries), __general__: generalRows });
      const signedResponse = await fetch(`${API_BASE}/api/leads/${leadId}/signed-pdfs`, { headers: authHeaders(token) });
      if (!signedResponse.ok) throw new Error("Could not load signed PDFs");
      const signedData = (await signedResponse.json()) as { items: SignedPdf[] };
      const byJob: Record<string, SignedPdf[]> = {};
      for (const item of signedData.items) (byJob[item.job_id] ||= []).push(item);
      setSignedPdfs(byJob);
    } catch (err: unknown) {
      setAttachmentsError(err instanceof Error ? err.message : "Failed to load files");
    } finally {
      setGroupedAttachmentsLoading(false);
    }
  }

  async function openSignedPdf(archiveId: string) {
    // Opened before the request so the browser does not block it as a pop-up.
    const viewer = window.open("", "_blank");
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/signed-pdfs/${encodeURIComponent(archiveId)}/url`, { headers: authHeaders(token) });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || "Could not open the signed PDF");
      if (viewer) viewer.location.href = body.url;
      else window.location.href = body.url;
    } catch (err: unknown) {
      viewer?.close();
      setAttachmentsError(err instanceof Error ? err.message : "Could not open the signed PDF");
    }
  }

  async function updateThirdPartyPayout(changes: Partial<ThirdPartyPayout>) {
    if (!leadId || user?.role !== "admin") return;
    setSavingPayout(true);
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/third-party-payout`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify(changes),
      });
      const saved = await res.json().catch(() => null);
      if (!res.ok) throw new Error(saved?.detail || `HTTP ${res.status}`);
      setLead((current) => current ? { ...current, thirdPartyPayout: saved } : current);
    } catch (e) {
      alert(`Failed to update third-party payout: ${e instanceof Error ? e.message : "error"}`);
    } finally {
      setSavingPayout(false);
    }
  }

  async function copyLead() {
    if (!leadId || !copyCompanyId || !copyReferralSource.trim() || user?.role !== "admin") return;
    setCopyingLead(true);
    setCopyLeadError("");
    try {
      const res = await fetch(`${API_BASE}/api/leads/${leadId}/copy`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ company_id: copyCompanyId, referral_source: copyReferralSource.trim(), assigned_to: copyAssignedTo }),
      });
      const responseBody = await res.json().catch(() => null);
      if (!res.ok) throw new Error(responseBody?.detail || `HTTP ${res.status}`);
      const copiedLeadId = String(responseBody?.lead?.id || "");
      if (!copiedLeadId) throw new Error("The lead was copied, but no CRM lead id was returned");
      const smartMovingId = String(responseBody?.lead?.smartmoving_id || "");
      const assignment = responseBody?.creation?.rep_assignment || {};
      const smartMovingAssignment = assignment.smartmoving || {};
      const notification = assignment.notification || {};
      const webhook = assignment.webhook || {};
      setCopyLeadResult({
        crmLeadId: copiedLeadId,
        smartMovingId,
        assignmentAttempted: Boolean(assignment.attempted),
        assignmentOk: Boolean(assignment.ok),
        assignmentError: String(assignment.error || ""),
        smartMovingAssignmentAttempted: Boolean(smartMovingAssignment.attempted),
        smartMovingAssignmentOk: Boolean(smartMovingAssignment.ok),
        smartMovingAssignmentError: String(smartMovingAssignment.error || ""),
        notificationAttempted: Boolean(notification.attempted),
        notificationOk: Boolean(notification.ok),
        notificationError: String(notification.detail || notification.error || ""),
        webhookAttempted: Boolean(webhook.attempted),
        webhookOk: Boolean(webhook.ok),
        webhookError: String(webhook.error || ""),
      });
    } catch (err: unknown) {
      setCopyLeadError(err instanceof Error ? err.message : "Failed to copy lead");
    } finally {
      setCopyingLead(false);
    }
  }

  async function selectCopyAssignee(repId: string) {
    setCopyAssignedTo(repId);
    setCopyConflicts([]);
    setCopyLeadError("");
    if (!repId || !leadId) return;
    setCheckingCopyConflicts(true);
    try {
      const response = await fetch(`${API_BASE}/api/leads/${leadId}/copy-conflicts?assigned_to=${encodeURIComponent(repId)}`, { headers: authHeaders(token) });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || "Could not check existing leads");
      setCopyConflicts(Array.isArray(body.items) ? body.items : []);
    } catch (reason) {
      setCopyLeadError(reason instanceof Error ? reason.message : "Could not check existing leads");
    } finally {
      setCheckingCopyConflicts(false);
    }
  }

  const sideActions: LeadSideAction[] = [
    {
      key: "estimate",
      label: "Estimate",
      title: "Start a LiveSwitch video estimate",
      icon: <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m22 8-6 4 6 4V8Z" /><rect x="2" y="6" width="14" height="12" rx="2" /></svg>,
      open: () => setLiveSwitchOpen(true),
      close: () => setLiveSwitchOpen(false),
      panelSelector: ".ls-panel",
    },
    {
      key: "files",
      label: "Files",
      title: "Files grouped by job",
      icon: <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m21.4 11.1-9.2 9.2a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7l-9.2 9.2a2 2 0 0 1-2.8-2.8l8.5-8.5" /></svg>,
      open: () => {
        setFilesModalOpen(true);
        void loadAllJobAttachments();
      },
      close: () => setFilesModalOpen(false),
      panelSelector: ".lead-files-panel",
    },
  ];
  // The lead's files an email can attach, as its Files show them: each job's documents, files and signing history,
  // then the lead's own files. A link to a page (not a stored file) can't be attached.
  const attachable = (file: LeadAttachment) => !file.is_external_link || Boolean(file.external_source?.endsWith("_s3")) || file.external_source === "smartmoving";
  const emailLeadFiles: LeadFile[] = [
    ...leadJobs.flatMap((job) => [
      ...(groupedAttachments[job.id] || []).filter(attachable).map((file) => ({
        ref: file.document ? `document:${job.id}:${file.id}` : `attachment:${file.id}`,
        name: file.history ? `${file.file_name} (earlier signing)` : file.file_name,
        group: `Job ${job.job_order} Files`,
        content_type: file.content_type,
      })),
      ...(signedPdfs[job.id] || []).map((pdf) => ({
        ref: `signed:${pdf.id}`,
        name: `Signed ${pdf.title}${pdf.spot ? ` (signature ${pdf.spot})` : ""} - ${pdf.signer_name}, ${new Date(pdf.signed_at).toLocaleDateString()}`,
        group: `Job ${job.job_order} Files`,
        content_type: "application/pdf",
      })),
    ]),
    ...(groupedAttachments.__general__ || []).filter(attachable).map((file) => ({ ref: `attachment:${file.id}`, name: file.file_name, group: "Lead Files", content_type: file.content_type })),
  ];
  const conversationPanel = (
    user?.role === "admin" || chatUserId || instagramUserId || lead.phone_number ? (
      <ChatMessages
        key={leadId}
        leadId={leadId!}
        userId={chatUserId}
        instagramUserId={instagramUserId}
        userName={String(lead.full_name || "Client")}
        phoneNumber={lead.phone_number ? String(lead.phone_number) : ""}
        inboxUrl={inboxUrl}
        aircallNumberId={lead.aircall_number_id ? String(lead.aircall_number_id) : ""}
        repAircallNumberId={lead.assigned_rep_aircall_number_id ? String(lead.assigned_rep_aircall_number_id) : ""}
        companyPhone={lead.company_phone ? String(lead.company_phone) : ""}
        repPhone={lead.assigned_rep_phone ? String(lead.assigned_rep_phone) : ""}
        companyName={lead.company_name ? String(lead.company_name) : ""}
        emailCount={Number(lead.email_count) || 0}
        leadEmail={lead.email ? String(lead.email) : ""}
        leadFiles={emailLeadFiles}
        leadFilesLoading={groupedAttachmentsLoading}
        onLoadLeadFiles={() => void loadAllJobAttachments()}
        messengerChatEnabled={lead.messenger_chat_enabled !== false}
      />
    ) : (
      <p style={{ color: "#706e6b", fontSize: 13 }}>No conversation available for this lead.</p>
    )
  );
  const tasksPanel = (
    <div id="tasks" ref={tasksSection} style={{ scrollMarginTop: 80 }}>
      <TasksPanel key={`${leadId}:${taskRevision}`} leadId={leadId!} token={token} selectedTaskId={new URLSearchParams(location.search).get('task') || undefined}
        timeZone={companies.find((company) => company.id === lead?.company_id)?.timezone} />
    </div>
  );

  return (
    <div className="lead-detail-page" style={{ width: "100%", height: "calc(100vh - 52px)", overflowY: "auto", overflowX: "hidden", boxSizing: "border-box", padding: "24px clamp(16px, 3vw, 28px) 40px", background: "#f6f8fb", fontFamily: "inherit" }}>
      <div className={aurora ? "aur-lead-layout" : undefined} style={{ width: "100%", maxWidth: 1120, margin: "0 auto" }}>
      <div className="lead-detail-main">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 14 }}>
        <button className="slds-button"
          onClick={() => navigate(backTo)}
          style={{
            padding: "5px 14px",
            cursor: "pointer",
            border: "1px solid #dddbda",
            borderRadius: 4,
            background: "#fff",
            fontSize: 13,
            color: "#0176d3",
            fontWeight: 500,
          }}
        >
          {backLabel}
        </button>
      </div>

      {previewOpen ? (
        <div
          className="lead-files-backdrop"
          role="presentation"
          onClick={closePreview}
          style={{ position: "fixed", inset: 0, background: "rgba(15, 23, 42, 0.55)", zIndex: 95, display: "flex", alignItems: "center", justifyContent: "center", padding: 16 }}
        >
          <div
            className="lead-files-drawer"
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
            style={{ width: "min(900px, 100%)", maxHeight: "90vh", overflow: "auto", background: "#fff", borderRadius: 8, border: "1px solid #cbd5e1" }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 14px", borderBottom: "1px solid #e2e8f0" }}>
              <strong style={{ fontSize: 13, color: "#0f172a" }}>{previewTitle}</strong>
              <button className="slds-button" type="button" onClick={closePreview} style={{ border: "1px solid #cbd5e1", background: "#fff", color: "#334155", borderRadius: 4, padding: "4px 8px", fontSize: 12 }}>Close</button>
            </div>
            <div style={{ padding: 12 }}>
              {previewType === "image" ? <img src={previewUrl} alt={previewTitle} style={{ maxWidth: "100%", height: "auto", borderRadius: 6 }} /> : null}
              {previewType === "pdf" ? <iframe src={previewUrl} title={previewTitle} style={{ width: "100%", height: 650, border: "none" }} /> : null}
              {previewType === "text" ? <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontSize: 12, color: "#334155", background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 6, padding: 10 }}>{previewText}</pre> : null}
              {previewType === "none" ? <p style={{ margin: 0, fontSize: 12, color: "#64748b" }}>{previewText}</p> : null}
            </div>
          </div>
        </div>
      ) : null}

      {copyModalOpen && user?.role === "admin" ? (
        <div className="copy-lead-backdrop" role="presentation" onClick={() => !copyingLead && setCopyModalOpen(false)}>
          <section className="copy-lead-modal" role="dialog" aria-modal="true" aria-labelledby="copy-lead-title" onClick={(event) => event.stopPropagation()}>
            <header>
              <div>
                <span className="copy-lead-icon" aria-hidden="true">⧉</span>
                <div>
                  <h2 id="copy-lead-title">Copy Lead</h2>
                  <p>Create a new lead in Moving CRM and SmartMoving.</p>
                </div>
              </div>
              <button className="slds-button" type="button" aria-label="Close" disabled={copyingLead} onClick={() => setCopyModalOpen(false)}>×</button>
            </header>
            <div className="copy-lead-body">
              <div className="copy-lead-summary">
                <strong>{String(lead?.full_name || "Lead")}</strong>
                <span>{String(lead?.phone_number || "No phone")} · {String(lead?.email || "No email")}</span>
                <small>Copies name, phone, email, move size, pickup, delivery, and move date.</small>
              </div>
              <div style={{ display: copyLeadResult ? "none" : "contents" }}>
              <label>
                Copy to company
                <select value={copyCompanyId} onChange={(event) => {
                  const companyId = event.target.value;
                  setCopyCompanyId(companyId);
                  if (!copyReferralEdited) {
                    const company = companies.find((item) => item.id === companyId);
                    setCopyReferralSource(company ? `Facebook-${company.name}-HHG` : "");
                  }
                  setCopyLeadError("");
                }} autoFocus>
                  <option value="">Select a company</option>
                  {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
                </select>
              </label>
              <label>
                Referral Source
                <input
                  value={copyReferralSource}
                  onChange={(event) => {
                    setCopyReferralSource(event.target.value);
                    setCopyReferralEdited(true);
                    setCopyLeadError("");
                  }}
                  placeholder="Facebook-Company-HHG"
                />
              </label>
              <label>
                Assign to
                <select value={copyAssignedTo} onChange={(event) => void selectCopyAssignee(event.target.value)}>
                  <option value="">Unassigned</option>
                  {users.filter((option) => !["dispatch", "foreman"].includes(option.role)).map((option) => <option key={option.id} value={option.id}>{option.name}</option>)}
                </select>
              </label>
              {checkingCopyConflicts ? <div style={{ padding: "10px 12px", borderRadius: 6, background: "#f8fafc", color: "#475569", fontSize: 12 }}>Checking this rep’s existing leads…</div> : null}
              {!checkingCopyConflicts && copyConflicts.length ? <div role="alert" style={{ padding: "12px 14px", border: "1px solid #fe9339", borderLeft: "4px solid #fe9339", borderRadius: 6, background: "#fff7ed", color: "#7c2d12", fontSize: 12 }}>
                <strong style={{ display: "block", marginBottom: 7 }}>This rep already has {copyConflicts.length} matching lead{copyConflicts.length === 1 ? "" : "s"}. You can copy anyway.</strong>
                <div style={{ display: "grid", gap: 7 }}>{copyConflicts.map((match) => <div key={match.id}>
                  <a href={`/leads/${match.id}`} target="_blank" rel="noreferrer" style={{ color: "#0b5cab", fontWeight: 700 }}>{match.name || "Unnamed lead"}</a>
                  <span> · {match.company || "No company"} · matched by {match.matched_fields.join(", ")}</span>
                  <div style={{ color: "#9a3412", marginTop: 2 }}>{[match.phone, match.email].filter(Boolean).join(" · ")}{match.smartmoving_id ? <> · <a href={`https://app.smartmoving.com/opportunities/${encodeURIComponent(match.smartmoving_id)}/sales`} target="_blank" rel="noreferrer" style={{ color: "#0b5cab" }}>SmartMoving</a></> : null}</div>
                </div>)}</div>
              </div> : null}
              {copyLeadError ? <div className="copy-lead-error">{copyLeadError}</div> : null}
              </div>
              {copyLeadResult ? <div role="status" style={{ padding: "14px", border: `1px solid ${copyLeadResult.assignmentAttempted && !copyLeadResult.assignmentOk ? "#fe9339" : "#91db8b"}`, borderLeftWidth: 4, borderRadius: 6, background: copyLeadResult.assignmentAttempted && !copyLeadResult.assignmentOk ? "#fff7ed" : "#f3fcf2", color: "#16325c" }}>
                <strong style={{ display: "block", marginBottom: 8 }}>Lead created successfully.</strong>
                {copyLeadResult.assignmentAttempted ? (
                  copyLeadResult.assignmentOk
                    ? <div style={{ color: "#2e844a", marginBottom: 10 }}>The rep was assigned in Moving CRM.</div>
                    : <div role="alert" style={{ color: "#ba0517", marginBottom: 10 }}>CRM assignment failed: {copyLeadResult.assignmentError || "Unknown error"}.</div>
                ) : <div style={{ marginBottom: 10 }}>No CRM rep assignment was requested.</div>}
                {copyLeadResult.assignmentAttempted && copyLeadResult.assignmentOk ? (
                  copyLeadResult.smartMovingAssignmentOk
                    ? <div style={{ color: "#2e844a", marginBottom: 10 }}>The rep was assigned in SmartMoving.</div>
                    : <div role="alert" style={{ color: "#ba0517", marginBottom: 10 }}>SmartMoving assignment failed: {copyLeadResult.smartMovingAssignmentError || (copyLeadResult.smartMovingAssignmentAttempted ? "Unknown SmartMoving error" : "The rep does not have a SmartMoving rep ID")}. Assign it manually using the link below.</div>
                ) : null}
                {copyLeadResult.assignmentAttempted && copyLeadResult.assignmentOk ? (
                  copyLeadResult.notificationOk
                    ? <div style={{ color: "#2e844a", marginBottom: 10 }}>The rep was notified by SMS.</div>
                    : <div role="alert" style={{ color: "#ba0517", marginBottom: 10 }}>Rep SMS was not sent: {copyLeadResult.notificationError || (copyLeadResult.notificationAttempted ? "Unknown Aircall error" : "The required phone configuration is missing")}</div>
                ) : null}
                {copyLeadResult.assignmentAttempted && copyLeadResult.assignmentOk ? (
                  copyLeadResult.webhookOk
                    ? <div style={{ color: "#2e844a", marginBottom: 10 }}>The assignment event was sent.</div>
                    : <div role="alert" style={{ color: "#ba0517", marginBottom: 10 }}>Assignment event was not sent: {copyLeadResult.webhookError || (copyLeadResult.webhookAttempted ? "Unknown webhook error" : "META_WEBHOOK_URL is not configured")}</div>
                ) : null}
                <div style={{ display: "flex", gap: 14, flexWrap: "wrap" }}>
                  {copyLeadResult.smartMovingId ? <a href={`https://app.smartmoving.com/opportunities/${encodeURIComponent(copyLeadResult.smartMovingId)}/sales`} target="_blank" rel="noreferrer" style={{ color: "#0b5cab", fontWeight: 700 }}>Open in SmartMoving ↗</a> : <span style={{ color: "#ba0517" }}>SmartMoving link unavailable</span>}
                  <a href={`/leads/${copyLeadResult.crmLeadId}`} target="_blank" rel="noreferrer" style={{ color: "#0b5cab", fontWeight: 700 }}>Open CRM lead ↗</a>
                </div>
              </div> : null}
            </div>
            <footer>
              {copyLeadResult ? <button type="button" className="slds-button copy-lead-submit" onClick={() => setCopyModalOpen(false)}>Done</button> : <>
                <button className="slds-button" type="button" disabled={copyingLead} onClick={() => setCopyModalOpen(false)}>Cancel</button>
                <button type="button" className="slds-button copy-lead-submit" disabled={copyingLead || checkingCopyConflicts || !copyCompanyId || !copyReferralSource.trim()} onClick={() => void copyLead()}>
                  {copyingLead ? "Creating in SmartMoving…" : "Copy Lead"}
                </button>
              </>}
            </footer>
          </section>
        </div>
      ) : null}

      {filesModalOpen ? (
        <div
          role="presentation"
          onClick={() => setFilesModalOpen(false)}
          style={{ position: "fixed", inset: 0, zIndex: 85 }}
        >
          <div
            className="lead-files-panel"
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
            style={{
              position: "fixed",
              top: 0,
              right: 0,
              bottom: 0,
              width: "min(480px, 100vw)",
              background: "#fff",
              borderLeft: "1px solid #cbd5e1",
              boxShadow: "-8px 0 32px rgba(15,23,42,.14)",
              display: "flex",
              flexDirection: "column",
              zIndex: 86,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "12px 14px", borderBottom: "1px solid #e2e8f0", flexShrink: 0 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <span aria-hidden="true" style={{ width: 30, height: 30, borderRadius: 6, display: "grid", placeItems: "center", background: "#0176d3", color: "#fff" }}>📎</span>
                <div><strong style={{ display: "block", fontSize: 14, color: "#032d60" }}>Files</strong><small style={{ color: "#706e6b", fontSize: 11 }}>Lead and job files</small></div>
              </div>
              <button className="slds-button" type="button" onClick={() => setFilesModalOpen(false)} style={{ border: "1px solid #cbd5e1", background: "#fff", color: "#334155", borderRadius: 4, padding: "4px 8px", fontSize: 12 }}>Close</button>
            </div>
            <div style={{ padding: 12, overflowY: "auto", flex: 1 }}>
              <div style={{ display: "grid", gridTemplateColumns: "minmax(220px, 1fr) auto", gap: 8, marginBottom: 12 }}>
                <input
                  value={attachmentsQuery}
                  onChange={(e) => setAttachmentsQuery(e.target.value)}
                  placeholder="Search files..."
                  style={{ border: "1px solid #d8dde6", borderRadius: 6, padding: "8px 10px", width: "100%", minWidth: 0, fontSize: 12, boxSizing: "border-box" }}
                />
                <select
                  value={attachmentsSort}
                  onChange={(e) => setAttachmentsSort(e.target.value as "newest" | "name" | "size")}
                  style={{ border: "1px solid #d8dde6", borderRadius: 6, padding: "8px 10px", fontSize: 12, background: "#fff", minWidth: 110 }}
                >
                  <option value="newest">Newest</option>
                  <option value="name">Name</option>
                  <option value="size">Size</option>
                </select>
              </div>

              <div className="lead-files-toolbar">
                <button className="slds-button"
                  type="button"
                  disabled={allModalAttachments.length === 0}
                  onClick={() => setSelectedAttachmentIds(
                    selectedAttachmentIds.length === allModalAttachments.length
                      ? []
                      : allModalAttachments.map((attachment) => attachment.id),
                  )}
                >
                  {selectedAttachmentIds.length === allModalAttachments.length && allModalAttachments.length > 0 ? "Clear selection" : "Select all"}
                </button>
                <button className="slds-button"
                  type="button"
                  disabled={selectedAttachmentIds.length === 0 || downloadingAttachments}
                  onClick={() => void downloadAttachments(selectedAttachmentIds)}
                >
                  Download selected ({selectedAttachmentIds.length})
                </button>
                <button className="slds-button"
                  type="button"
                  disabled={allModalAttachments.length === 0 || downloadingAttachments}
                  onClick={() => void downloadAttachments()}
                >
                  {downloadingAttachments ? "Preparing…" : `Download all (${allModalAttachments.length})`}
                </button>
              </div>

              {attachmentsError ? <p style={{ margin: "0 0 10px", fontSize: 12, color: "#ba0517" }}>{attachmentsError}</p> : null}
              {groupedAttachmentsLoading ? <p style={{ margin: 0, fontSize: 12, color: "#706e6b" }}>Loading files...</p> : null}
              {!groupedAttachmentsLoading ? (
                <div className="lead-files-groups">
                  <section
                    className="lead-files-job-group lead-files-general-group"
                    onDragOver={(event) => { if (user?.role === "admin") event.preventDefault(); }}
                    onDrop={(event) => dropAttachment(event, "__general__")}
                  >
                    <header>
                      <div>
                        <span className="lead-files-job-icon" aria-hidden="true">📁</span>
                        <div><strong>Lead Files</strong><small>{generalFilesForDisplay.length} file{generalFilesForDisplay.length === 1 ? "" : "s"} attached to the lead</small></div>
                      </div>
                      <label className="lead-files-upload">
                        <input type="file" multiple disabled={uploadingCount > 0} onChange={(event) => {
                          const files = Array.from(event.target.files || []);
                          event.target.value = "";
                          void uploadAttachments(files, "__general__");
                        }} />
                        {uploadingCount > 0 ? "Uploading…" : "Upload files"}
                      </label>
                    </header>
                    {generalFilesForDisplay.length === 0 ? <div className="lead-files-empty">No files attached directly to this lead.{user?.role === "admin" ? " Drag a job file here to move it." : ""}</div> : (
                      <div className="lead-files-list">
                        {generalFilesForDisplay.map((attachment) => (
                          <article key={attachment.id} draggable={user?.role === "admin"} onDragStart={(event) => startAttachmentDrag(event, attachment.id)}>
                            <input
                              type="checkbox"
                              aria-label={`Select ${attachment.file_name}`}
                              checked={selectedAttachmentIds.includes(attachment.id)}
                              onChange={() => toggleAttachmentSelection(attachment.id)}
                              style={{ flex: "0 0 auto" }}
                            />
                            <span className="lead-file-type">{fileIcon(attachment.file_name)}</span>
                            <div className="lead-file-info">
                              {renamingId === attachment.id ? (
                                <div className="lead-file-rename">
                                  <input value={renameValue} onChange={(event) => setRenameValue(event.target.value)} />
                                  <button className="slds-button" type="button" onClick={() => void renameAttachment(attachment.id, renameValue, "__general__")}>Save</button>
                                  <button className="slds-button" type="button" onClick={() => { setRenamingId(""); setRenameValue(""); }}>Cancel</button>
                                </div>
                              ) : <strong title={attachment.file_name}>{attachment.file_name}</strong>}
                              <small>{Math.max(1, Math.round((attachment.file_size || 0) / 1024))} KB{attachment.created_at ? ` · ${new Date(attachment.created_at).toLocaleString()}` : ""}{attachment.uploaded_by_name ? ` · ${attachment.uploaded_by_name}` : ""}</small>
                            </div>
                            <div className="lead-file-actions">
                              <button className="slds-button" type="button" onClick={() => void openPreview(attachment.id, attachment.file_name, attachment.content_type, "__general__")}>{attachment.is_external_link ? "Open" : "Preview"}</button>
                              <button className="slds-button" type="button" onClick={() => void downloadAttachment(attachment.id, attachment.file_name, "__general__")}>{attachment.is_external_link ? "Open link" : "Download"}</button>
                              {canEditJobs ? (
                                <>
                                  <button className="slds-button" type="button" onClick={() => { setRenamingId(attachment.id); setRenameValue(attachment.file_name); }}>Rename</button>
                                  <button type="button" className="slds-button danger" onClick={() => { if (window.confirm("Delete this file?")) void deleteAttachment(attachment.id, "__general__"); }}>Delete</button>
                                </>
                              ) : null}
                            </div>
                          </article>
                        ))}
                      </div>
                    )}
                  </section>
                  {groupedFilesForDisplay.map(({ job, attachments: jobAttachments }) => (
                    <section
                      key={job.id}
                      className="lead-files-job-group"
                      onDragOver={(event) => { if (user?.role === "admin") event.preventDefault(); }}
                      onDrop={(event) => dropAttachment(event, job.id)}
                    >
                      <header>
                        <div>
                          <span className="lead-files-job-icon" aria-hidden="true">📁</span>
                          <div><strong>{`Job ${job.job_order} Files`}</strong><small>{job.company_name}{job.move_date ? ` · ${job.move_date}` : ""} · {jobAttachments.length} file{jobAttachments.length === 1 ? "" : "s"}</small></div>
                        </div>
                        <label className="lead-files-upload">
                            <input type="file" multiple disabled={uploadingCount > 0} onChange={(event) => {
                              const files = Array.from(event.target.files || []);
                              event.target.value = "";
                              void uploadAttachments(files, job.id);
                            }} />
                            {uploadingCount > 0 ? "Uploading…" : "Upload files"}
                        </label>
                      </header>
                      {(() => {
                        // The job's files: its current documents first (signed estimate, Bill of Lading, work order,
                        // invoice), then the files added to it, then the signing history (earlier signings and each
                        // signature's copy), which dispatch does not see.
                        const order = (attachment: LeadAttachment) => attachment.id.startsWith("estimate-") ? 0
                          : attachment.id.startsWith("bill-of-lading-") ? 1 : attachment.id === "work-order" ? 2 : 3;
                        const documents = jobAttachments.filter((attachment) => attachment.document && !attachment.history).sort((a, b) => order(a) - order(b));
                        const added = jobAttachments.filter((attachment) => !attachment.document);
                        const earlier = jobAttachments.filter((attachment) => attachment.document && attachment.history);
                        const copies = signedPdfs[job.id] || [];
                        const renderFile = (attachment: LeadAttachment) => (
                          <article key={attachment.id} draggable={user?.role === "admin" && !attachment.document} onDragStart={(event) => startAttachmentDrag(event, attachment.id)}>
                            <input
                              type="checkbox"
                              aria-label={`Select ${attachment.file_name}`}
                              checked={selectedAttachmentIds.includes(attachment.id)}
                              onChange={() => toggleAttachmentSelection(attachment.id)}
                              style={{ flex: "0 0 auto" }}
                            />
                            <span className="lead-file-type">{fileIcon(attachment.file_name)}</span>
                            <div className="lead-file-info">
                              {renamingId === attachment.id ? (
                                <div className="lead-file-rename">
                                  <input value={renameValue} onChange={(event) => setRenameValue(event.target.value)} />
                                  <button className="slds-button" type="button" onClick={() => void renameAttachment(attachment.id, renameValue, job.id)}>Save</button>
                                  <button className="slds-button" type="button" onClick={() => { setRenamingId(""); setRenameValue(""); }}>Cancel</button>
                                </div>
                              ) : <strong title={attachment.file_name}>{attachment.file_name}</strong>}
                              <small>{[attachment.document && !attachment.file_size ? "" : `${Math.max(1, Math.round((attachment.file_size || 0) / 1024))} KB`, attachment.created_at ? new Date(attachment.created_at).toLocaleString() : "", attachment.uploaded_by_name || ""].filter(Boolean).join(" · ")}</small>
                            </div>
                            <div className="lead-file-actions">
                              <button className="slds-button" type="button" onClick={() => void openPreview(attachment.id, attachment.file_name, attachment.content_type, job.id)}>{attachment.is_external_link ? "Open" : "Preview"}</button>
                              <button className="slds-button" type="button" onClick={() => void downloadAttachment(attachment.id, attachment.file_name, job.id)}>{attachment.is_external_link ? "Open link" : "Download"}</button>
                              {canEditJobs && !attachment.document ? (
                                <>
                                  <button className="slds-button" type="button" onClick={() => { setRenamingId(attachment.id); setRenameValue(attachment.file_name); }}>Rename</button>
                                  <button type="button" className="slds-button danger" onClick={() => { if (window.confirm("Delete this file?")) void deleteAttachment(attachment.id, job.id); }}>Delete</button>
                                </>
                              ) : null}
                            </div>
                          </article>
                        );
                        return <>
                          {!documents.length && !added.length ? <div className="lead-files-empty">No files attached to this job.{user?.role === "admin" ? " Drag a file here to move it." : ""}</div> : null}
                          {documents.length ? <div className="lead-files-list" aria-label={`Job ${job.job_order} documents`}>{documents.map(renderFile)}</div> : null}
                          {added.length ? <div className="lead-files-list" aria-label={`Job ${job.job_order} attachments`}>{added.map(renderFile)}</div> : null}
                          {earlier.length || copies.length ? (
                            <details className="lead-files-history">
                              <summary>History <small>{earlier.length + copies.length} signed file{earlier.length + copies.length === 1 ? "" : "s"}</small></summary>
                              <div className="lead-files-list" aria-label={`Job ${job.job_order} signing history`}>
                                {earlier.map(renderFile)}
                                {copies.map((pdf) => (
                                  <article key={pdf.id}>
                                    <span className="lead-file-type">PDF</span>
                                    <div className="lead-file-info">
                                      <strong title={pdf.title}>{`Signed ${pdf.title}${pdf.spot ? ` (signature ${pdf.spot})` : ""}`}</strong>
                                      <small>{[`Signed by ${pdf.signer_name}`, new Date(pdf.signed_at).toLocaleString()].join(" · ")}</small>
                                    </div>
                                    <div className="lead-file-actions">
                                      <button className="slds-button" type="button" onClick={() => void openSignedPdf(pdf.id)}>Open</button>
                                    </div>
                                  </article>
                                ))}
                              </div>
                            </details>
                          ) : null}
                        </>;
                      })()}
                    </section>
                  ))}
                </div>
              ) : null}
              {false && attachmentsLoading ? <p style={{ margin: 0, fontSize: 12, color: "#706e6b" }}>Loading files...</p> : null}
              {false && !attachmentsLoading && filteredAttachments.length === 0 ? <p style={{ margin: 0, fontSize: 12, color: "#706e6b" }}>No files found.</p> : null}
              {false && !attachmentsLoading && filteredAttachments.length > 0 ? (
                <div style={{ display: "grid", gap: 8 }}>
                  {filteredAttachments.map((attachment) => (
                    <div key={attachment.id} style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12, border: "1px solid #e5e7eb", borderRadius: 8, padding: "10px 12px", background: "#fff", flexWrap: "wrap" }}>
                      <div style={{ minWidth: 0, display: "flex", alignItems: "flex-start", gap: 10, flex: "1 1 320px" }}>
                        <div style={{ minWidth: 42, height: 28, borderRadius: 6, background: "#eef2ff", color: "#1e3a8a", display: "inline-flex", alignItems: "center", justifyContent: "center", fontSize: 10, fontWeight: 700, flexShrink: 0 }}>
                          {fileIcon(attachment.file_name)}
                        </div>
                        <div style={{ minWidth: 0, flex: 1 }}>
                          {renamingId === attachment.id ? (
                            <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                              <input
                                value={renameValue}
                                onChange={(e) => setRenameValue(e.target.value)}
                                style={{ border: "1px solid #cbd5e1", borderRadius: 6, padding: "6px 8px", fontSize: 12, width: "min(100%, 280px)", minWidth: 0 }}
                              />
                              <button className="slds-button" type="button" onClick={() => void renameAttachment(attachment.id, renameValue)} style={{ border: "1px solid #0176d3", background: "#fff", color: "#0176d3", borderRadius: 4, padding: "3px 8px", fontSize: 11 }}>Save</button>
                              <button className="slds-button" type="button" onClick={() => { setRenamingId(""); setRenameValue(""); }} style={{ border: "1px solid #dddbda", background: "#fff", color: "#475569", borderRadius: 4, padding: "3px 8px", fontSize: 11 }}>Cancel</button>
                            </div>
                          ) : (
                            <div style={{ fontSize: 13, fontWeight: 600, color: "#0f172a", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{attachment.file_name}</div>
                          )}
                          <div style={{ fontSize: 11, color: "#64748b" }}>
                            {Math.max(1, Math.round((attachment.file_size || 0) / 1024))} KB
                            {attachment.created_at ? ` • ${new Date(attachment.created_at).toLocaleString()}` : ""}
                            {attachment.uploaded_by_name ? ` • ${attachment.uploaded_by_name}` : ""}
                          </div>
                        </div>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, flexShrink: 0, flexWrap: "wrap", justifyContent: "flex-end", marginLeft: "auto" }}>
                        <button className="slds-button"
                          type="button"
                          onClick={() => void openPreview(attachment.id, attachment.file_name, attachment.content_type)}
                          style={{ border: "1px solid #cbd5e1", background: "#fff", color: "#334155", borderRadius: 4, padding: "4px 8px", fontSize: 12 }}
                        >
                          {attachment.is_external_link ? "Open Link" : "Preview"}
                        </button>
                        <button className="slds-button"
                          type="button"
                          onClick={() => void downloadAttachment(attachment.id, attachment.file_name)}
                          style={{ border: "1px solid #0176d3", background: "#fff", color: "#0176d3", borderRadius: 4, padding: "4px 8px", fontSize: 12, fontWeight: 600 }}
                        >
                          {attachment.is_external_link ? "Open" : "Download"}
                        </button>
                        {canEditJobs ? (
                          <>
                            <button className="slds-button"
                              type="button"
                              onClick={() => {
                                setRenamingId(attachment.id);
                                setRenameValue(attachment.file_name);
                              }}
                              style={{ border: "1px solid #dddbda", background: "#fff", color: "#334155", borderRadius: 4, padding: "4px 8px", fontSize: 12 }}
                            >
                              Rename
                            </button>
                            <button className="slds-button"
                              type="button"
                              onClick={() => {
                                if (window.confirm("Delete this file?")) {
                                  void deleteAttachment(attachment.id);
                                }
                              }}
                              style={{ border: "1px solid #dddbda", background: "#fff", color: "#ba0517", borderRadius: 4, padding: "4px 8px", fontSize: 12 }}
                            >
                              Delete
                            </button>
                          </>
                        ) : null}
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {/* Client highlights card */}
      {(() => {
        const name = String(lead.full_name || "").trim();
        const phone = String(lead.phone_number || "").trim();
        const email = String(lead.email || "").trim();
        const extras = (Array.isArray(lead.contacts) ? lead.contacts : []) as { id: string; kind: "phone" | "email"; value: string }[];
        const moveSize = String(lead.move_size || "").trim();
        const volumeRaw = lead.volume;
        const weightRaw = lead.weight;
        const volume = typeof volumeRaw === "number" ? volumeRaw : Number(volumeRaw);
        const weight = typeof weightRaw === "number" ? weightRaw : Number(weightRaw);
        const hasVolume = Number.isFinite(volume);
        const hasWeight = Number.isFinite(weight);
        const statusValue = String(lead.status || "new").trim().toLowerCase();
        const statusLabel = statusValue
          ? statusValue.charAt(0).toUpperCase() + statusValue.slice(1)
          : "New";
        const initials = name
          ? name.split(/\s+/).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("")
          : "?";

        function startEditUser() {
          setEditName(name);
          setEditPhone(phone);
          setEditEmail(email);
          setEditContacts(extras.map(({ kind, value }) => ({ kind, value })));
          setEditingUser(true);
        }

        // One save: the extra becomes the main one, and the old main one joins the extras.
        function makeMain(extra: { id: string; kind: "phone" | "email"; value: string }) {
          const current = extra.kind === "phone" ? phone : email;
          const contacts = [
            ...extras.filter((row) => row.id !== extra.id).map(({ kind, value }) => ({ kind, value })),
            ...(current ? [{ kind: extra.kind, value: current }] : []),
          ];
          void saveLeadFields({ [extra.kind === "phone" ? "phone_number" : "email"]: extra.value, contacts }, () => undefined);
        }

        function contactInputs(kind: "phone" | "email") {
          return editContacts.map((row, index) => row.kind !== kind ? null : (
            <div key={index} className="lead-header-extra-input">
              <input value={row.value} placeholder={kind === "phone" ? "Another phone" : "Another email"} aria-label={kind === "phone" ? "Another phone" : "Another email"}
                onChange={(e) => setEditContacts((rows) => rows.map((item, i) => i === index ? { ...item, value: e.target.value } : item))} />
              <button className="slds-button" type="button" onClick={() => setEditContacts((rows) => rows.filter((_, i) => i !== index))}>Remove</button>
            </div>
          ));
        }

        function startEditMoveSize() {
          setEditMoveSize(moveSize);
          setEditingMoveSize(true);
        }

        async function saveLeadFields(fields: Record<string, unknown>, done: () => void) {
          if (!canEditLead) return;
          setSavingUser(true);
          try {
            const res = await fetch(`${API_BASE}/api/leads/${leadId}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json", ...authHeaders(token) },
              body: JSON.stringify(fields),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const updated = await res.json();
            setLead(updated);
            done();
          } catch (e) {
            alert(`Failed to save: ${e instanceof Error ? e.message : "error"}`);
          } finally {
            setSavingUser(false);
          }
        }

        async function savePriority(nextPriority: number) {
          if (savingPriority || !Number.isSafeInteger(nextPriority) || nextPriority < 0) return;
          if (nextPriority === Number(lead?.priority)) return;
          setSavingPriority(true);
          setPriorityError("");
          try {
            const response = await fetch(`${API_BASE}/api/leads/${leadId}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json", ...authHeaders(token) },
              body: JSON.stringify({ priority: nextPriority }),
            });
            const updated = await response.json();
            if (!response.ok) throw new Error(typeof updated.detail === "string" ? updated.detail : `HTTP ${response.status}`);
            setLead(updated);
            setTaskRevision((revision) => revision + 1);
          } catch (reason) {
            setPriorityError(reason instanceof Error ? reason.message : "Could not save priority");
          } finally {
            setSavingPriority(false);
          }
        }

        async function saveCompany(nextCompanyId: string) {
          if (!canEditLead) return;
          if (!nextCompanyId) return;
          if (nextCompanyId === String(lead?.company_id || "")) {
            setCompanyMenuOpen(false);
            return;
          }
          setSavingCompany(true);
          try {
            const res = await fetch(`${API_BASE}/api/leads/${leadId}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json", ...authHeaders(token) },
              body: JSON.stringify({
                company_id: nextCompanyId,
              }),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const updated = await res.json();
            setLead(updated);
            setEditCompanyId(String(updated.company_id || ""));
            setCompanyMenuOpen(false);
          } catch (e) {
            alert(`Failed to save company: ${e instanceof Error ? e.message : "error"}`);
          } finally {
            setSavingCompany(false);
          }
        }

        async function saveStatus(nextStatus: string) {
          if (!canEditLead) return;
          if (!LEAD_STATUS_OPTIONS.includes(nextStatus)) return;
          if (nextStatus === statusValue) return;
          setSavingStatus(true);
          try {
            const res = await fetch(`${API_BASE}/api/leads/${leadId}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json", ...authHeaders(token) },
              body: JSON.stringify({ status: nextStatus }),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const updated = await res.json();
            setLead(updated);
            setStatusMenuOpen(false);
          } catch (e) {
            alert(`Failed to save status: ${e instanceof Error ? e.message : "error"}`);
          } finally {
            setSavingStatus(false);
          }
        }

        async function saveAssignedTo(nextAssignedTo: string) {
          if (!canEditLead) return;
          const currentAssignedTo = String(lead?.assigned_to || "");
          if (nextAssignedTo === currentAssignedTo) {
            setAssignMenuOpen(false);
            return;
          }
          setSavingAssignedTo(true);
          try {
            const res = await fetch(`${API_BASE}/api/leads/${leadId}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json", ...authHeaders(token) },
              body: JSON.stringify({ assigned_to: nextAssignedTo }),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const updated = await res.json();
            setLead(updated);
            setAssignMenuOpen(false);
          } catch (e) {
            alert(`Failed to save assignee: ${e instanceof Error ? e.message : "error"}`);
          } finally {
            setSavingAssignedTo(false);
          }
        }

        async function refreshFromSmartmoving() {
          if (!canRefreshSmartMoving) return;
          setRefreshingSmartmoving(true);
          try {
            const res = await fetch(`${API_BASE}/api/leads/${leadId}/refresh-smartmoving`, {
              method: "POST",
              headers: authHeaders(token),
            });
            if (!res.ok) {
              let detail = `HTTP ${res.status}`;
              try {
                const err = await res.json();
                detail = String(err?.detail || detail);
              } catch {
                // Keep default status detail.
              }
              throw new Error(detail);
            }
            const updated = await res.json();
            setLead(updated);
            setTaskRevision((revision) => revision + 1);
            setEditCompanyId(String(updated?.company_id || ""));
            await loadLeadJobs();
            if (activeJobTabId && activeJobTabId !== "__new__") {
              await loadAttachments(activeJobTabId);
            }
          } catch (e) {
            alert(`Failed to refresh from SmartMoving: ${e instanceof Error ? e.message : "error"}`);
          } finally {
            setRefreshingSmartmoving(false);
          }
        }

        const statusStyles: Record<string, React.CSSProperties> = {
          new: { background: "#eef2ff", color: "#3730a3", border: "1px solid #c7d2fe" },
          contacted: { background: "#fff7ed", color: "#c2410c", border: "1px solid #fed7aa" },
          quoted: { background: "#f5f3ff", color: "#7c3aed", border: "1px solid #ddd6fe" },
          booked: { background: "#ecfeff", color: "#0e7490", border: "1px solid #a5f3fc" },
          scheduled: { background: "#eff6ff", color: "#2563eb", border: "1px solid #bfdbfe" },
          completed: { background: "#ecfdf5", color: "#047857", border: "1px solid #a7f3d0" },
          lost: { background: "#fef2f2", color: "#b91c1c", border: "1px solid #fecaca" },
          cancelled: { background: "#f8fafc", color: "#475569", border: "1px solid #cbd5e1" },
        };
        const statusStyle = statusStyles[statusValue] || { background: "#f1f5f9", color: "#334155", border: "1px solid #cbd5e1" };
        const selectedCompanyName = companies.find((c) => c.id === editCompanyId)?.name || String(lead.company_name || "-");
        const assignedToName = String(lead.assigned_to_name || "").trim() || "Unassigned";
        const priorityValue = lead.priority == null || lead.priority === "" ? "" : String(lead.priority);
        const menuStyle: React.CSSProperties = {
          position: "absolute",
          top: "calc(100% + 4px)",
          left: 0,
          minWidth: 260,
          maxHeight: 220,
          overflowY: "auto",
          background: "#fff",
          border: "1px solid #cbd5e1",
          borderRadius: 12,
          boxShadow: "0 20px 50px rgba(15,23,42,.22)",
          zIndex: 20,
        };
        const menuTitle: React.CSSProperties = { padding: "8px 10px", fontSize: 11, fontWeight: 700, color: "#64748b", borderBottom: "1px solid #eef2f7", textTransform: "uppercase", letterSpacing: "0.04em" };
        const menuItem = (current: boolean): React.CSSProperties => ({
          width: "100%",
          textAlign: "left",
          border: "none",
          background: current ? "#f8fafc" : "#fff",
          color: current ? "#0f172a" : "#1e293b",
          padding: "10px 12px",
          fontSize: 13,
          cursor: "pointer",
        });
        const pencilIcon = (
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="m16 3 5 5-12 12-6 1 1-6Z M13 6l5 5" /></svg>
        );
        const caretIcon = (
          <svg aria-hidden="true" width="10" height="10" viewBox="0 0 10 10" fill="currentColor"><path d="M1 3h8L5 8z" /></svg>
        );

        return (
          <div className="lead-header" style={{ ...sectionStyle, overflow: "visible", position: "relative" }}>
            <section className="lead-header-group lead-header-contact" aria-label="Contact">
              <div className="lead-header-avatar" aria-hidden="true">{initials}</div>
              <div className="lead-header-contact-body">
                {editingUser ? (
                  <form
                    className="lead-header-edit"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void saveLeadFields({ full_name: editName, phone_number: editPhone, email: editEmail,
                        contacts: editContacts.filter((row) => row.value.trim()) }, () => setEditingUser(false));
                    }}
                  >
                    <label>Name<input autoFocus value={editName} onChange={(e) => setEditName(e.target.value)} placeholder="Full name" /></label>
                    <label>Phone<input value={editPhone} onChange={(e) => setEditPhone(e.target.value)} placeholder="Phone number" /></label>
                    {contactInputs("phone")}
                    <button className="lead-header-add-contact" type="button" onClick={() => setEditContacts((rows) => [...rows, { kind: "phone", value: "" }])}>+ Add phone</button>
                    <label>Email<input value={editEmail} onChange={(e) => setEditEmail(e.target.value)} placeholder="Email address" /></label>
                    {contactInputs("email")}
                    <button className="lead-header-add-contact" type="button" onClick={() => setEditContacts((rows) => [...rows, { kind: "email", value: "" }])}>+ Add email</button>
                    <div className="lead-header-edit-buttons">
                      <button className="slds-button" type="button" onClick={() => setEditingUser(false)} disabled={savingUser}>Cancel</button>
                      <button className="slds-button lead-header-save" type="submit" disabled={savingUser}>{savingUser ? "Saving…" : "Save"}</button>
                    </div>
                  </form>
                ) : (
                  <>
                    <div className="lead-header-name-row">
                      <div className="lead-header-name">{name || "—"}</div>
                      {canEditLead ? <button className="slds-button lead-header-pencil" type="button" onClick={startEditUser} title="Edit name, phone and email" aria-label="Edit name, phone and email">{pencilIcon}</button> : null}
                    </div>
                    <div className="lead-header-contact-line">
                      <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z" /></svg>
                      {phone ? <a href={`tel:${phone}`}>{phone}</a> : <span className="lead-header-empty">No phone</span>}
                    </div>
                    {extras.filter((row) => row.kind === "phone").map((row) => (
                      <div key={row.id} className="lead-header-contact-line lead-header-extra">
                        <a href={`tel:${row.value}`} title={row.value}>{row.value}</a>
                        {canEditLead ? <button className="lead-header-make-main" type="button" disabled={savingUser} onClick={() => makeMain(row)}>Make main</button> : null}
                      </div>
                    ))}
                    <div className="lead-header-contact-line">
                      <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="2" y="4" width="20" height="16" rx="2" /><path d="m22 7-10 6L2 7" /></svg>
                      {email ? <a href={`mailto:${email}`}>{email}</a> : <span className="lead-header-empty">No email</span>}
                    </div>
                    {extras.filter((row) => row.kind === "email").map((row) => (
                      <div key={row.id} className="lead-header-contact-line lead-header-extra">
                        <a href={`mailto:${row.value}`} title={row.value}>{row.value}</a>
                        {canEditLead ? <button className="lead-header-make-main" type="button" disabled={savingUser} onClick={() => makeMain(row)}>Make main</button> : null}
                      </div>
                    ))}
                  </>
                )}
              </div>
            </section>

            <section className="lead-header-group lead-header-details" aria-label="Details">
              <div className="lead-header-row">
                <div className="lead-header-label">Company</div>
                <div className="lead-header-selector" ref={companyMenuRef}>
                  <button className="slds-button lead-header-select"
                    type="button"
                    onClick={() => canEditCompany && setCompanyMenuOpen((v) => !v)}
                    disabled={!canEditCompany || savingCompany}
                    title={savingCompany ? "Updating company" : selectedCompanyName}
                  >
                    <span>{savingCompany ? "Updating..." : selectedCompanyName}</span>
                    {canEditCompany ? caretIcon : null}
                  </button>
                  {canEditCompany && companyMenuOpen ? (
                    <div style={menuStyle}>
                      <div style={menuTitle}>Change company</div>
                      {companies.map((company) => {
                        const isCurrent = company.id === String(lead.company_id || "");
                        return (
                          <button className="slds-button"
                            key={company.id}
                            type="button"
                            onClick={() => {
                              setEditCompanyId(company.id);
                              void saveCompany(company.id);
                            }}
                            disabled={savingCompany}
                            style={menuItem(isCurrent)}
                          >
                            {company.name}{isCurrent ? " (current)" : ""}
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              </div>

              <div className="lead-header-row">
                <div className="lead-header-label">Assign to</div>
                <div className="lead-header-selector" ref={assignMenuRef}>
                  <button className="slds-button lead-header-select"
                    type="button"
                    onClick={() => user?.role === "admin" && setAssignMenuOpen((v) => !v)}
                    disabled={user?.role !== "admin" || savingAssignedTo}
                    title={assignedToName}
                  >
                    <span>{savingAssignedTo ? "Updating..." : assignedToName}</span>
                    {user?.role === "admin" ? caretIcon : null}
                  </button>
                  {user?.role === "admin" && assignMenuOpen ? (
                    <div style={menuStyle}>
                      <div style={menuTitle}>Change assignee</div>
                      <button className="slds-button"
                        type="button"
                        onClick={() => void saveAssignedTo("")}
                        disabled={savingAssignedTo}
                        style={menuItem(!lead.assigned_to)}
                      >
                        Unassigned{!lead.assigned_to ? " (current)" : ""}
                      </button>
                      {users.map((option) => {
                        const isCurrent = option.id === String(lead.assigned_to || "");
                        return (
                          <button className="slds-button"
                            key={option.id}
                            type="button"
                            onClick={() => void saveAssignedTo(option.id)}
                            disabled={savingAssignedTo}
                            style={menuItem(isCurrent)}
                          >
                            {option.name}{isCurrent ? " (current)" : ""}
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              </div>

              <div className="lead-header-row">
                <div className="lead-header-label">Status</div>
                <div className="lead-header-selector" ref={statusMenuRef}>
                  <button className="slds-button lead-header-select lead-header-status"
                    ref={statusButtonRef}
                    type="button"
                    aria-haspopup="menu"
                    aria-expanded={statusMenuOpen}
                    onClick={() => canEditLead && setStatusMenuOpen((v) => !v)}
                    disabled={!canEditLead}
                    style={statusStyle}
                  >
                    <span>{statusLabel}</span>
                    {canEditLead ? caretIcon : null}
                  </button>
                </div>
                {canEditLead && statusMenuOpen && statusMenuRect ? createPortal(
                  <div
                    ref={statusMenuPopoverRef}
                    role="menu"
                    onMouseDown={(e) => e.stopPropagation()}
                    style={{
                      position: "fixed",
                      top: statusMenuRect.top,
                      left: statusMenuRect.left,
                      minWidth: Math.max(statusMenuRect.width, 220),
                      background: "#fff",
                      border: "1px solid #d8dde6",
                      borderRadius: 12,
                      boxShadow: "0 20px 50px rgba(15,23,42,.22)",
                      overflow: "hidden",
                      zIndex: 99999,
                    }}
                  >
                    <div style={menuTitle}>Change status</div>
                    {LEAD_STATUS_OPTIONS.map((option) => {
                      const optionLabel = option.charAt(0).toUpperCase() + option.slice(1);
                      const active = option === statusValue;
                      const optionColor = String((statusStyles[option] || {}).color || "#64748b");
                      return (
                        <button className="slds-button"
                          key={option}
                          type="button"
                          role="menuitemradio"
                          aria-checked={active}
                          disabled={savingStatus}
                          onClick={() => {
                            void saveStatus(option);
                          }}
                          style={{
                            width: "100%",
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: 10,
                            border: "none",
                            background: active ? "#f8fafc" : "#fff",
                            padding: "10px 12px",
                            textAlign: "left",
                            cursor: savingStatus ? "default" : "pointer",
                            color: "#0f172a",
                          }}
                        >
                          <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                            <span style={{ width: 8, height: 8, borderRadius: 999, flexShrink: 0, background: optionColor }} />
                            <span style={{ fontSize: 13, fontWeight: 600 }}>{optionLabel}</span>
                          </span>
                          {active ? <span style={{ fontSize: 12, color: "#0176d3", fontWeight: 700 }}>Current</span> : null}
                        </button>
                      );
                    })}
                    {savingStatus ? <div style={{ padding: "8px 12px", fontSize: 12, color: "#64748b", borderTop: "1px solid #eef2f7" }}>Saving...</div> : null}
                  </div>,
                  document.body
                ) : null}
              </div>

              <div className="lead-header-row">
                <div className="lead-header-label">Priority</div>
                {canViewLeadCommunications ? (
                  <select
                    className="lead-header-priority"
                    aria-label="Priority"
                    value={priorityValue}
                    disabled={savingPriority}
                    title={PRIORITY_LABELS[priorityValue] || undefined}
                    onChange={(event) => void savePriority(Number(event.target.value))}
                  >
                    {priorityValue === "" ? <option value="" disabled>No priority</option> : null}
                    {/* Keep an unlisted saved value selectable instead of silently showing another one. */}
                    {priorityValue !== "" && !PRIORITY_LABELS[priorityValue] ? <option value={priorityValue}>{priorityValue}</option> : null}
                    {Object.entries(PRIORITY_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>{value} - {label}</option>
                    ))}
                  </select>
                ) : (
                  <span className="lead-header-text">
                    {priorityValue ? `${priorityValue}${PRIORITY_LABELS[priorityValue] ? ` - ${PRIORITY_LABELS[priorityValue]}` : ""}` : "—"}
                  </span>
                )}
              </div>
              {priorityError ? <div role="alert" className="lead-header-error">{priorityError}</div> : null}

              <div className="lead-header-row">
                <div className="lead-header-label">Referral source</div>
                <span className="lead-header-text">{String(lead.referral_source || "").trim() || "—"}</span>
              </div>

              {companiesError ? <div className="lead-header-error">{companiesError}</div> : null}
            </section>

            <section className="lead-header-group lead-header-move" aria-label="Move">
              <div className="lead-header-field">
                <div className="lead-header-label">Move size</div>
                {editingMoveSize ? (
                  <form
                    className="lead-header-edit"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void saveLeadFields({ move_size: editMoveSize }, () => setEditingMoveSize(false));
                    }}
                  >
                    <input autoFocus aria-label="Move size" value={editMoveSize} onChange={(e) => setEditMoveSize(e.target.value)} placeholder="Move size" />
                    <div className="lead-header-edit-buttons">
                      <button className="slds-button" type="button" onClick={() => setEditingMoveSize(false)} disabled={savingUser}>Cancel</button>
                      <button className="slds-button lead-header-save" type="submit" disabled={savingUser}>{savingUser ? "Saving…" : "Save"}</button>
                    </div>
                  </form>
                ) : (
                  <button className="slds-button lead-header-value-button" type="button" disabled={!canEditLead} onClick={startEditMoveSize} title={canEditLead ? "Edit move size" : undefined}>
                    {moveSize || <span className="lead-header-empty">Not set</span>}
                    {canEditLead ? pencilIcon : null}
                  </button>
                )}
              </div>
              <div className="lead-header-field">
                <div className="lead-header-label">Volume / Weight</div>
                <LeadMeasurements volume={hasVolume ? volume : 0} weight={hasWeight ? weight : 0} editable={user?.role === "admin" || user?.role === "sales_rep"} onSave={async (values) => {
                  const response = await fetch(`${API_BASE}/api/leads/${leadId}`, {method:"PATCH",headers:{...authHeaders(token),"Content-Type":"application/json"},body:JSON.stringify(values)});
                  const updated = await response.json();
                  if (!response.ok) throw new Error(updated.detail || "Could not save measurements");
                  setLead(updated);
                }} />
              </div>
              {(() => {
                // The primary job's move date and total, as on its job tab.
                const primaryJob = leadJobs.find((job) => job.job_order === 1);
                const [year, month, day] = String(primaryJob?.move_date || "").split("-").map(Number);
                const moveDate = year && month && day ? new Date(year, month - 1, day).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "";
                // The pickup window: the move date alone, or the range set (as the dispatch calendar shows it).
                const short = (offset: number) => new Date(year, month - 1, day + offset).toLocaleDateString("en-US", { month: "short", day: "numeric" });
                const [endYear, endMonth, endDay] = String(primaryJob?.pickup_window_end || "").split("-").map(Number);
                const windowEnd = endYear && endMonth && endDay
                  ? new Date(endYear, endMonth - 1, endDay).toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "";
                const pickupWindow = moveDate ? (windowEnd && windowEnd !== short(0) ? `${short(0)} - ${windowEnd}` : short(0)) : "";
                const total = primaryJob?.charges.length ? primaryJob.charges.reduce((sum, charge) => sum + charge.total_cost, 0) : null;
                return <>
                  <div className="lead-header-field">
                    <div className="lead-header-label">Move date</div>
                    <span className="lead-header-text">{moveDate || <span className="lead-header-empty">Not set</span>}</span>
                  </div>
                  {pickupWindow ? <div className="lead-header-field">
                    <div className="lead-header-label">Pickup window</div>
                    <span className="lead-header-text">{pickupWindow}</span>
                  </div> : null}
                  <div className="lead-header-field">
                    <div className="lead-header-label">Total</div>
                    <span className="lead-header-text">{total == null ? <span className="lead-header-empty">Not priced</span> : `$${total.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}</span>
                  </div>
                </>;
              })()}
            </section>

            {canRefreshSmartMoving || user?.role === "admin" ? (
              <section className="lead-header-group lead-header-actions" aria-label="Lead actions">
                {canRefreshSmartMoving ? <button
                  type="button"
                  className="slds-button lead-header-tool"
                  onClick={() => void refreshFromSmartmoving()}
                  disabled={refreshingSmartmoving || !String(lead.smartmoving_id || "").trim()}
                  title="Refresh from SmartMoving"
                >
                  <svg className={refreshingSmartmoving ? "is-spinning" : undefined} aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8" /><path d="M21 3v5h-5" /></svg>
                  <span>{refreshingSmartmoving ? "Refreshing" : "Refresh"}</span>
                </button> : null}
                {user?.role === "admin" ? <button
                  type="button"
                  className="slds-button lead-header-tool"
                  onClick={() => {
                    setCopyCompanyId("");
                    setCopyReferralSource("");
                    setCopyReferralEdited(false);
                    setCopyAssignedTo("");
                    setCopyConflicts([]);
                    setCopyLeadError("");
                    setCopyLeadResult(null);
                    setCopyModalOpen(true);
                  }}
                  title="Copy lead to another company"
                >
                  <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></svg>
                  <span>Copy</span>
                </button> : null}
                {user?.role === "admin" ? <button
                  type="button"
                  className="slds-button lead-header-tool lead-header-tool-danger"
                  onClick={() => void deleteLead()}
                  disabled={deletingLead}
                  title="Delete lead"
                >
                  <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 11v6M14 11v6" /></svg>
                  <span>{deletingLead ? "Deleting" : "Delete"}</span>
                </button> : null}
              </section>
            ) : null}
          </div>
        );
      })()}

      <div style={sectionStyle}>
        <div style={sectionHeader}>Jobs</div>
        <div style={{ padding: 12, display: "grid", gap: 12 }}>
          {estimatedTotalData ? (
            <div style={{ border: "1px solid #d8dde6", borderRadius: 8, background: "#f8fafc", overflow: "hidden" }}>
              <div style={{ padding: "8px 10px", borderBottom: "1px solid #e2e8f0", fontSize: 12, fontWeight: 700, color: "#0f172a", letterSpacing: "0.02em" }}>
                Lead Estimated Total
              </div>
              <div style={{ padding: 10, display: "grid", gap: 6 }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#334155" }}>
                  <span>Subtotal</span>
                  <strong>{formatMoney(estimatedTotalData.subtotal)}</strong>
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#334155" }}>
                  <span>Taxable Amount</span>
                  <strong>{formatMoney(estimatedTotalData.taxableAmount)}</strong>
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#334155" }}>
                  <span>Tax</span>
                  <strong>{formatMoney(estimatedTotalData.tax)}</strong>
                </div>
                {showEstimatedDiscount ? (
                  <>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#0f766e" }}>
                      <span>Discount %</span>
                      <strong>{`${estimatedDiscountPercent.toFixed(2)}%`}</strong>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#0f766e" }}>
                      <span>Discount Amount</span>
                      <strong>{formatMoney(estimatedDiscountAmount)}</strong>
                    </div>
                  </>
                ) : null}
                <div style={{ borderTop: "1px solid #dbe4ef", marginTop: 2, paddingTop: 8, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#0f172a" }}>
                  <span style={{ fontWeight: 700 }}>Final Total</span>
                  <strong>{formatMoney(estimatedTotalData.finalTotal)}</strong>
                </div>
              </div>
            </div>
          ) : null}
          {paymentsData.length > 0 || canEditPayments ? (
            <div style={{ border: "1px solid #d8dde6", borderRadius: 8, background: "#f8fafc", overflow: "hidden" }}>
              <div style={{ padding: "8px 10px", borderBottom: "1px solid #e2e8f0", fontSize: 12, fontWeight: 700, color: "#0f172a", letterSpacing: "0.02em" }}>
                Payments
              </div>
              <div style={{ padding: 10, display: "grid", gap: 6 }}>
                {paymentsData.map((payment, index) => (
                  <div key={`${payment.takenByUser}-${index}`} style={{ display: "grid", gap: 4, borderBottom: index < paymentsData.length - 1 ? "1px solid #e2e8f0" : "none", paddingBottom: 6, marginBottom: 2 }}>
                    {paymentDraft?.index === index ? (
                      <PaymentForm draft={paymentDraft} saving={savingRepPaymentIndex === index} onChange={setPaymentDraft} onCancel={() => setPaymentDraft(null)}
                        onSave={async (amount, takenByUser, paidAt, method) => { if (await savePayment(index, { amount, takenByUser, paidAt, method })) setPaymentDraft(null); }} />
                    ) : (
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#334155" }}>
                        <span>
                          {payment.takenByUser || `Payment ${index + 1}`}
                          {payment.paidAt ? <span className="lead-payment-date">{new Date(`${payment.paidAt}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}</span> : null}
                          {payment.method ? <span className="lead-payment-date">{payment.method}</span> : null}
                          {payment.confirmationNumber ? <span className="lead-payment-date" title="Confirmation number">{payment.confirmationNumber}</span> : null}
                          <span className={`lead-payment-source is-${payment.source === "smartmoving" ? "smartmoving" : "crm"}`}
                            title={payment.source === "smartmoving" ? "Synced from SmartMoving; change it in SmartMoving" : "Entered in the CRM; the SmartMoving sync never changes it"}>
                            {payment.source === "smartmoving" ? "SmartMoving" : "CRM"}
                          </span>
                        </span>
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                          {canEditPayments && payment.source !== "smartmoving" ? <>
                            <button type="button" className="lead-payment-action" disabled={savingRepPaymentIndex !== null} onClick={() => setPaymentDraft({ index, amount: String(payment.amount), takenByUser: payment.takenByUser, paidAt: payment.paidAt, method: payment.method })}>Edit</button>
                            <button type="button" className="lead-payment-action" disabled={savingRepPaymentIndex !== null} onClick={() => void deletePayment(index)}>Delete</button>
                          </> : null}
                          <strong>{formatMoney(payment.amount)}</strong>
                        </span>
                      </div>
                    )}
                    {canViewRepCommission ? <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 11 }}>
                      <span style={{ color: "#475569" }}>
                        Rep paid ({repPaidCommissionRatePercent(payment.repCommissionPercent).toFixed(6)}%
                        {payoutShare(payment.amount) > 0 ? ` of ${formatMoney(Math.max(0, payment.amount - payoutShare(payment.amount)))} after third-party` : ""}):{" "}
                        <strong>{formatMoney(repPaidCommissionAmount(payment.amount, payoutShare(payment.amount), payment.repCommissionAmount))}</strong>
                      </span>
                      {canManageRepPayments ? (
                        <label style={{ display: "inline-flex", alignItems: "center", gap: 6, color: payment.repPaid ? "#15803d" : "#92400e", fontWeight: 700 }}>
                          <input
                            type="checkbox"
                            checked={payment.repPaid}
                            disabled={savingRepPaymentIndex === index}
                            onChange={(e) => {
                              void setRepPaymentPaid(index, e.target.checked);
                            }}
                          />
                          {payment.repPaid ? "Paid to rep" : "Unpaid to rep"}
                        </label>
                      ) : (
                        <span style={{ color: payment.repPaid ? "#15803d" : "#92400e", fontWeight: 700 }}>
                          {payment.repPaid ? "Paid to rep" : "Unpaid to rep"}
                        </span>
                      )}
                    </div> : null}
                    {canManageRepPayments ? <RepCommissionEditor
                      commissionableAmount={Math.max(0, payment.amount - payoutShare(payment.amount))}
                      percent={repPaidCommissionRatePercent(payment.repCommissionPercent)}
                      amount={repPaidCommissionAmount(payment.amount, payoutShare(payment.amount), payment.repCommissionAmount)}
                      overridden={payment.repCommissionPercent != null || payment.repCommissionAmount != null}
                      saving={savingRepPaymentIndex === index}
                      onSave={(percent, amount) => updateRepCommissionOverride(index, percent, amount)}
                    /> : null}
                    {canViewRepCommission && payment.repPaid && payment.repPaidAt ? (
                      <div style={{ fontSize: 10, color: "#64748b" }}>Paid at: {new Date(payment.repPaidAt).toLocaleString()}</div>
                    ) : null}
                  </div>
                ))}
                {user?.role === "admin" ? (
                  <ThirdPartyPayoutEditor
                    payout={thirdPartyPayout}
                    paymentAmount={paymentsTotal}
                    saving={savingPayout}
                    onSave={updateThirdPartyPayout}
                  />
                ) : thirdPartyPayout.thirdPartyCommissionAmount > 0 ? (
                  <div style={{ borderTop: "1px dashed #cbd5e1", paddingTop: 6, display: "grid", gap: 4 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 11 }}>
                      <span style={{ color: "#475569" }}>
                        Third-party payout{thirdPartyPayout.thirdPartyCommissionTo ? ` \u2014 ${thirdPartyPayout.thirdPartyCommissionTo}` : ""}
                      </span>
                      <strong>{formatMoney(thirdPartyPayout.thirdPartyCommissionAmount)}</strong>
                    </div>
                    <span style={{ color: thirdPartyPayout.thirdPartyCommissionPaid ? "#15803d" : "#b91c1c", fontSize: 11, fontWeight: 700 }}>
                      {thirdPartyPayout.thirdPartyCommissionPaid ? "Paid" : "Unpaid"}
                    </span>
                    {thirdPartyPayout.thirdPartyCommissionPaidAt ? (
                      <div style={{ fontSize: 10, color: "#64748b" }}>
                        Paid at: {new Date(thirdPartyPayout.thirdPartyCommissionPaidAt).toLocaleString()}
                      </div>
                    ) : null}
                  </div>
                ) : null}
                {canEditPayments ? (paymentDraft?.index === -1 ? (
                  <PaymentForm draft={paymentDraft} saving={savingRepPaymentIndex === paymentsData.length} onChange={setPaymentDraft} onCancel={() => setPaymentDraft(null)}
                    onSave={async (amount, takenByUser, paidAt, method) => { if (await addPayment(amount, takenByUser, paidAt, method)) setPaymentDraft(null); }} />
                ) : (
                  <button type="button" className="lead-payment-action" style={{ justifySelf: "start" }} disabled={savingRepPaymentIndex !== null}
                    onClick={() => setPaymentDraft({ index: -1, amount: "", takenByUser: String(lead.assigned_to_name || ""), paidAt: new Date().toLocaleDateString("en-CA"), method: "" })}>+ Add payment</button>
                )) : null}
                <div style={{ borderTop: "1px solid #dbe4ef", marginTop: 2, paddingTop: 8, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: "#0f172a" }}>
                  <span style={{ fontWeight: 700 }}>Total Payments</span>
                  <strong>{formatMoney(paymentsTotal)}</strong>
                </div>
                {estimatedTotalData && estimatedTotalData.finalTotal > 0 ? (() => {
                  const remaining = estimatedTotalData.finalTotal - paymentsTotal;
                  const remainingPercent = (remaining / estimatedTotalData.finalTotal) * 100;
                  const isPaid = remaining <= 0;
                  return (
                    <div style={{ borderTop: "1px solid #dbe4ef", marginTop: 2, paddingTop: 8, display: "grid", gap: 4 }}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 12, color: isPaid ? "#15803d" : "#b91c1c", fontWeight: 700 }}>
                        <span>Remaining Balance</span>
                        <span>{isPaid ? formatMoney(0) : formatMoney(remaining)}</span>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 11, color: isPaid ? "#15803d" : "#b91c1c" }}>
                        <span>{isPaid ? "Paid in full" : `${Math.max(0, remainingPercent).toFixed(1)}% remaining`}</span>
                        <span>{isPaid ? "✓" : `${(100 - Math.max(0, remainingPercent)).toFixed(1)}% paid`}</span>
                      </div>
                    </div>
                  );
                })() : null}
              </div>
            </div>
          ) : null}
          {jobsError ? (
            <div style={{ margin: 0, color: "#ba0517", fontSize: 12, display: "grid", gap: 4 }}>
              <p style={{ margin: 0 }}>{jobsError}</p>
              {jobsErrorDetails.length ? (
                <details>
                  <summary style={{ cursor: "pointer", color: "#8a3f37", fontWeight: 700 }}>View details</summary>
                  <div style={{ marginTop: 6, display: "grid", gap: 4 }}>
                    {jobsErrorDetails.map((item, index) => <div key={`${index}:${item}`} style={{ color: "#8a3f37" }}>{item}</div>)}
                  </div>
                </details>
              ) : null}
            </div>
          ) : null}
          {jobsLoading ? <p style={{ margin: 0, color: "#64748b", fontSize: 12 }}>Loading jobs...</p> : null}

          {!jobsLoading ? (
            <div style={{ display: "grid", gap: 10 }}>
              <div style={{ display: "flex", gap: 6, overflowX: "auto", paddingBottom: 2 }}>
                {leadJobs.map((job) => {
                  const active = activeJobTabId === job.id;
                  return (
                    // The job number is text: it can be selected and copied, and a click opens its job.
                    <span key={job.id}
                      role="tab"
                      tabIndex={0}
                      aria-selected={active}
                      onClick={() => setActiveJobTabId(job.id)}
                      onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setActiveJobTabId(job.id); } }}
                      style={{
                        border: active ? "1px solid #0176d3" : "1px solid #cbd5e1",
                        borderBottom: active ? "2px solid #0176d3" : "1px solid #cbd5e1",
                        background: active ? "#eaf5fe" : "#fff",
                        color: active ? "#014486" : "#334155",
                        borderRadius: 4,
                        padding: "5px 10px",
                        fontSize: 12,
                        fontWeight: 700,
                        cursor: "pointer",
                        whiteSpace: "nowrap",
                        userSelect: "text",
                      }}
                    >
                      {`${job.number}`}
                    </span>
                  );
                })}
                {canEditJobs ? (
                  <button className="slds-button"
                    type="button"
                    onClick={() => setActiveJobTabId("__new__")}
                    style={{
                      border: activeJobTabId === "__new__" ? "1px solid #0176d3" : "1px solid #cbd5e1",
                      borderBottom: activeJobTabId === "__new__" ? "2px solid #0176d3" : "1px solid #cbd5e1",
                      background: activeJobTabId === "__new__" ? "#eaf5fe" : "#fff",
                      color: activeJobTabId === "__new__" ? "#014486" : "#334155",
                      borderRadius: 4,
                      width: 34,
                      fontSize: 16,
                      fontWeight: 700,
                      cursor: "pointer",
                      whiteSpace: "nowrap",
                    }}
                    aria-label="Add job"
                    title="Add job"
                  >
                    +
                  </button>
                ) : null}
              </div>

              {activeJobTabId !== "__new__" && leadJobs.some((j) => j.id === activeJobTabId) ? (() => {
                const job = leadJobs.find((j) => j.id === activeJobTabId)!;
                const draft = jobDrafts[job.id] || draftFromJob(job);
                const primary = job.job_order === 1;
                const busy = savingJobId === job.id || deletingJobId === job.id;
                const chargesSubtotal = job.charges.reduce((sum, charge) => sum + charge.subtotal, 0);
                const chargesDiscount = job.charges.reduce((sum, charge) => sum + charge.discount_amount, 0);
                const chargesTotal = job.charges.reduce((sum, charge) => sum + charge.total_cost, 0);
                return (
                  <div style={{ border: "1px solid #e2e8f0", borderRadius: 8, padding: 10, background: primary ? "#f8fbff" : "#fff" }}>
                    {job.pricing_error && <p role="status">{job.pricing_error}</p>}
                    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                      <button
                        type="button"
                        onClick={() => navigate(`/dispatch?job_id=${encodeURIComponent(job.id)}`)}
                        className="slds-button lead-job-calendar-button"
                        title="Open in calendar"
                        aria-label="Open in calendar"
                      >
                        <JobActionIcon kind="calendar" />
                      </button>
                      {primary ? <span style={{ fontSize: 11, color: "#1d4ed8", fontWeight: 700 }}>Primary</span> : null}
                      {canEditJobs ? (
                        <button
                          type="button"
                          onClick={() => void saveJob(job.id)}
                          disabled={busy}
                          className="slds-button lead-job-save-button"
                          aria-label={savingJobId === job.id ? "Saving job" : "Save job"}
                          title={savingJobId === job.id ? "Saving job" : "Save job"}
                        >
                          {savingJobId === job.id ? "…" : <JobActionIcon kind="save" />}
                        </button>
                      ) : null}
                    </div>

                    <div className="lead-job-summary-grid">
                      <label style={{ width: 200 }}>
                        Contract company
                        <select
                          value={draft.company_id}
                          onChange={(e) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, company_id: e.target.value } }))}
                          disabled={!canEditJobs}
                        >
                          {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
                        </select>
                      </label>
                      <label style={{ width: 200 }}>
                        Subcontractor (internal)
                        <select
                          value={job.dispatch_company_id}
                          onChange={(event) => void saveDispatchCompany(job.id, event.target.value)}
                          disabled={busy || !(canEditJobs || user?.role === "dispatch")}
                        >
                          <option value="">Same as contract company</option>
                          {job.dispatch_company_id && !companies.some((company) => company.id === job.dispatch_company_id) ? (
                            <option value={job.dispatch_company_id}>{job.dispatch_company_name}</option>
                          ) : null}
                          {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
                        </select>
                      </label>
                      <label style={{ width: 140 }}>
                        Move Type
                        <select
                          value={String(lead?.move_type ?? "")}
                          onChange={async (e) => {
                            const nextValue = e.target.value;
                            const previousValue = String(lead?.move_type ?? "");
                            if (!leadId) return;
                            clearJobsError();
                            setLead((current) => current ? { ...current, move_type: nextValue } : current);
                            try {
                              const response = await fetch(`${API_BASE}/api/leads/${leadId}`, {
                                method: "PATCH",
                                headers: { "Content-Type": "application/json", ...authHeaders(token) },
                                body: JSON.stringify({ move_type: nextValue || null }),
                              });
                              if (!response.ok) await throwApiError(response, "Could not update move type");
                              const updated = await response.json().catch(() => null);
                              setLead((current) => current ? { ...current, ...(updated || {}), move_type: nextValue } : current);
                            } catch (err) {
                              setLead((current) => current ? { ...current, move_type: previousValue } : current);
                              setJobsErrorFromReason(err, "Could not update move type");
                            }
                          }}
                          disabled={!canEditJobs}
                        >
                          <option value="">Select</option>
                          <option value="Local">Local</option>
                          <option value="Long Distance">Long Distance</option>
                        </select>
                      </label>
                      {["admin", "dispatch"].includes(user?.role || "") ? (
                        <label style={{ width: 160 }}>
                          Foreman
                          <select
                            value={job.foreman_id}
                            disabled={savingForemanJobId === job.id}
                            onChange={(event) => void assignJobForeman(job.id, event.target.value)}
                          >
                            <option value="">Unassigned</option>
                            {foremen.filter((foreman) => (foreman.companies || []).some((company) => company.id === job.company_id)).map((foreman) => (
                              <option key={foreman.id} value={foreman.id}>{foreman.name}</option>
                            ))}
                          </select>
                        </label>
                      ) : job.foreman_name ? (
                        <label style={{ width: 160 }}>
                          Foreman
                          <span style={{ border: "1px solid #cbd5e1", borderRadius: 6, padding: "4px 8px", background: "#f8fafc", color: "#0f172a", fontSize: 12, height: 32, boxSizing: "border-box", display: "flex", alignItems: "center" }}>{job.foreman_name}</span>
                        </label>
                      ) : null}
                      <div style={{ width: 140 }}>
                        <span style={{ display: "block", marginBottom: 4, fontSize: 11, fontWeight: 600, color: "#475569" }}>
                          Move Date
                        </span>
                        <JobDatePicker
                          value={draft.move_date}
                          onChange={(dateStr) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, move_date: dateStr, pickup_window_end: dateStr === draft.move_date ? draft.pickup_window_end : "" } }))}
                          disabled={!canEditJobs}
                          type="move"
                        />
                      </div>
                      <div style={{ width: 140 }}>
                        <span style={{ display: "block", marginBottom: 4, fontSize: 11, fontWeight: 600, color: "#475569" }}>
                          Pickup Window Ends
                        </span>
                        <JobDatePicker
                          value={draft.pickup_window_end}
                          onChange={(dateStr) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, pickup_window_end: dateStr } }))}
                          disabled={!canEditJobs || !draft.move_date}
                          type="move"
                          placeholder="Move date only"
                        />
                      </div>
                      <div style={{ width: 140 }}>
                        <span style={{ display: "block", marginBottom: 4, fontSize: 11, fontWeight: 600, color: "#475569" }}>
                          Booked Date
                        </span>
                        <JobDatePicker
                          value={draft.booked_move_date}
                          onChange={(dateStr) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, booked_move_date: dateStr } }))}
                          disabled={!canEditJobs}
                          type="booked"
                          alignRight
                        />
                      </div>
                      <div style={{ gridColumn: "1 / -1", border: "1px solid #d8e6f4", borderRadius: 12, background: "linear-gradient(180deg, #f7fbff 0%, #ffffff 100%)", boxShadow: "0 2px 8px rgba(15,23,42,.05)", overflow: "hidden" }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, padding: "10px 12px", borderBottom: "1px solid #e4eef8", background: "#edf5fd" }}>
                          <strong style={{ fontSize: 12, color: "#0f172a", letterSpacing: "0.03em" }}>ROUTE</strong>
                          <span style={{ fontSize: 11, color: "#0369a1", fontWeight: 700 }}>{draft.stops.length} middle stop{draft.stops.length === 1 ? "" : "s"}</span>
                        </div>

                        <div style={{ display: "grid", gap: 10, padding: 12 }}>
                          <label style={{ display: "grid", gap: 4, fontSize: 12, fontWeight: 700, color: "#1e3a8a" }}>
                            Pickup
                            <input
                              value={draft.pickup_zip}
                              onChange={(e) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, pickup_zip: e.target.value } }))}
                              disabled={!canEditJobs}
                              placeholder="Pickup address"
                              style={{ border: "1px solid #bfdbfe", borderRadius: 8, padding: "8px 10px", fontSize: 13, background: "#fff" }}
                            />
                          </label>

                          <div style={{ display: "grid", gap: 8 }}>
                            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                              <div style={{ fontSize: 12, color: "#334155", fontWeight: 700 }}>Stops</div>
                              {canEditJobs ? (
                                <button className="slds-button"
                                  type="button"
                                  onClick={() => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, stops: [...draft.stops, ""] } }))}
                                  style={{ border: "1px solid #2563eb", background: "#fff", color: "#1d4ed8", borderRadius: 8, padding: "5px 10px", fontSize: 11, fontWeight: 700 }}
                                >Add Stop</button>
                              ) : null}
                            </div>

                            {draft.stops.length === 0 ? (
                              <div style={{ border: "1px dashed #cbd5e1", borderRadius: 8, padding: "9px 10px", fontSize: 12, color: "#64748b", background: "#f8fafc" }}>No middle stops</div>
                            ) : null}

                            {draft.stops.map((address, index) => (
                              <div
                                key={`stop-${index}`}
                                draggable={canEditJobs}
                                onDragStart={(e) => {
                                  e.dataTransfer.setData("text/plain", String(index));
                                  e.dataTransfer.effectAllowed = "move";
                                }}
                                onDragOver={(e) => e.preventDefault()}
                                onDrop={(e) => {
                                  e.preventDefault();
                                  const from = Number(e.dataTransfer.getData("text/plain"));
                                  if (!Number.isInteger(from) || from < 0 || from >= draft.stops.length || from === index) return;
                                  const next = [...draft.stops];
                                  const [moved] = next.splice(from, 1);
                                  next.splice(index, 0, moved);
                                  setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, stops: next } }));
                                }}
                                style={{ display: "grid", gridTemplateColumns: "28px 1fr auto", gap: 8, alignItems: "center", border: "1px solid #dbe4ef", borderRadius: 8, background: "#fff", padding: 8 }}
                              >
                                <span title="Drag" style={{ width: 24, height: 24, borderRadius: 6, border: "1px solid #cbd5e1", color: "#64748b", fontSize: 12, fontWeight: 800, display: "inline-flex", alignItems: "center", justifyContent: "center", cursor: canEditJobs ? "grab" : "default", userSelect: "none" }}>⋮⋮</span>
                                <input
                                  value={address}
                                  onChange={(e) => {
                                    const next = [...draft.stops];
                                    next[index] = e.target.value;
                                    setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, stops: next } }));
                                  }}
                                  disabled={!canEditJobs}
                                  placeholder="Stop address"
                                  style={{ border: "1px solid #cbd5e1", borderRadius: 8, padding: "8px 10px", fontSize: 13, background: "#fff" }}
                                />
                                {canEditJobs ? (
                                  <button className="slds-button"
                                    type="button"
                                    onClick={() => {
                                      const next = draft.stops.filter((_, i) => i !== index);
                                      setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, stops: next } }));
                                    }}
                                    style={{ border: "1px solid #fecaca", background: "#fff", color: "#b91c1c", borderRadius: 8, padding: "5px 10px", fontSize: 11, fontWeight: 700 }}
                                  >Remove</button>
                                ) : null}
                              </div>
                            ))}
                          </div>

                          {canEditJobs && leadId && <StopTypesEditor leadId={leadId} jobId={job.id} stops={job.stops} />}
                          <label style={{ display: "grid", gap: 4, fontSize: 12, fontWeight: 700, color: "#166534" }}>
                            Delivery
                            <input
                              value={draft.delivery_zip}
                              onChange={(e) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, delivery_zip: e.target.value } }))}
                              disabled={!canEditJobs}
                              placeholder="Delivery address"
                              style={{ border: "1px solid #bbf7d0", borderRadius: 8, padding: "8px 10px", fontSize: 13, background: "#fff" }}
                            />
                          </label>
                        </div>
                      </div>
                    </div>

                    <div style={{ marginTop: 12, border: "1px solid #d8dde6", borderRadius: 8, background: "#f8fafc" }}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, padding: "8px 10px", borderBottom: "1px solid #e2e8f0" }}>
                        <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                          <span style={{ fontSize: 14 }}>$</span>
                          <strong style={{ fontSize: 12, color: "#0f172a", letterSpacing: "0.02em" }}>Charges</strong>
                        </div>
                      </div>

                      <div style={{ padding: 10, display: "grid", gap: 6 }}>
                        {job.charges.length > 0 ? (
                          <div style={{ border: "1px solid #e2e8f0", background: "#fff", borderRadius: 6, padding: 8, display: "grid", gap: 4 }}>
                            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, fontSize: 12, color: "#334155" }}>
                              <span>Subtotal</span>
                              <strong>${chargesSubtotal.toFixed(2)}</strong>
                            </div>
                            {chargesDiscount > 0 ? (
                              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, fontSize: 12, color: "#0f766e" }}>
                                <span>Discount</span>
                                <strong>- ${chargesDiscount.toFixed(2)}</strong>
                              </div>
                            ) : null}
                            <div style={{ borderTop: "1px solid #e2e8f0", paddingTop: 6, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, fontSize: 12, color: "#0f172a" }}>
                              <span style={{ fontWeight: 700 }}>Total</span>
                              <strong>${chargesTotal.toFixed(2)}</strong>
                            </div>
                          </div>
                        ) : null}
                        {job.smartmoving_price != null ? (
                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, fontSize: 12, color: "#3730a3", padding: "0 8px" }}>
                            <span>SmartMoving price</span>
                            <strong>${job.smartmoving_price.toFixed(2)}</strong>
                          </div>
                        ) : null}
                        {job.charges.length === 0 ? <div style={{ color: "#706e6b", fontSize: 12 }}>No charges for this job yet.</div> : null}
                        {job.charges.length > 0 ? (
                          <div style={{ display: "grid", gap: 6 }}>
                            {job.charges.map((charge) => {
                              const isMaterials = charge.name.trim().toLowerCase() === "materials";
                              const isExpanded = Boolean(expandedMaterials[job.id]);
                              return (
                              <div key={charge.id} className={isMaterials ? "job-materials-charge" : ""} style={{ border: "1px solid #e2e8f0", background: "#fff", borderRadius: 6, padding: 8, display: "grid", gap: 4 }}>
                                <button type="button" disabled={!isMaterials} className="slds-button job-charge-heading" onClick={() => isMaterials && setExpandedMaterials((prev) => ({ ...prev, [job.id]: !prev[job.id] }))} aria-expanded={isMaterials ? isExpanded : undefined}>
                                  <strong>{charge.name}{charge.source === "smartmoving" ? <span title="Synced from SmartMoving; not shown on the customer page" style={{ marginLeft: 6, padding: "1px 6px", borderRadius: 4, background: "#e0e7ff", color: "#3730a3", fontSize: 10, fontWeight: 600 }}>SmartMoving</span> : null}{isMaterials ? <span aria-hidden="true"> {isExpanded ? "▴" : "▾"}</span> : null}</strong>
                                  <span>${charge.total_cost.toFixed(2)}</span>
                                </button>
                                {charge.description ? <div style={{ fontSize: 11, color: "#475569" }}>{charge.description}</div> : null}
                                <div style={{ display: "flex", gap: 12, flexWrap: "wrap", fontSize: 11, color: "#64748b" }}>
                                  <span>{`Subtotal: $${charge.subtotal.toFixed(2)}`}</span>
                                  <span>{`Discount: $${charge.discount_amount.toFixed(2)}`}</span>
                                </div>
                                {isMaterials && isExpanded ? (
                                  <div className="job-materials-list">
                                    {job.estimated_materials.length ? job.estimated_materials.map((material) => (
                                      <div key={material.id || material.name} className="job-material-row">
                                        <div><strong>{material.name}</strong>{material.description ? <small>{material.description}</small> : null}</div>
                                        <span>{material.quantity}</span>
                                        <span>${material.rate.toFixed(2)}</span>
                                        <strong>${(material.quantity * material.rate).toFixed(2)}</strong>
                                      </div>
                                    )) : <div className="job-materials-empty">No estimated materials for this job.</div>}
                                  </div>
                                ) : null}
                              </div>
                              );
                            })}
                          </div>
                        ) : null}
                      </div>
                    </div>

                    {(() => {
                      const activeNoteTab = noteTabByJob[job.id] || "customer_notes";
                      const noteTabs = [
                        { key: "customer_notes" as const, label: "Customer Notes" },
                        { key: "notes" as const, label: "Internal Notes" },
                        { key: "foreman_notes" as const, label: "Foreman Notes" },
                      ];
                      const readOnly = isForemanUser && activeNoteTab !== "foreman_notes";
                      return (
                        <section className="lead-notes-card job-notes-tabs" aria-label={`Job ${job.job_order} notes`}>
                          <div className="job-notes-tabs__bar" role="tablist">
                            {noteTabs.map((tab) => (
                              <button key={tab.key} type="button" role="tab" aria-selected={activeNoteTab === tab.key} className={["slds-button", activeNoteTab === tab.key ? "active" : ""].filter(Boolean).join(" ")} onClick={() => setNoteTabByJob((prev) => ({ ...prev, [job.id]: tab.key }))}>
                                {tab.label}
                              </button>
                            ))}
                          </div>
                          {readOnly ? (
                            <div className={draft[activeNoteTab].trim() ? "lead-notes-card__body" : "lead-notes-card__body lead-notes-card__body--empty"}>
                              {draft[activeNoteTab].trim() || "No notes have been added."}
                            </div>
                          ) : (
                            <>
                              <textarea className="lead-notes-card__input" value={draft[activeNoteTab]} onChange={(event) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, [activeNoteTab]: event.target.value } }))} placeholder="Add notes..." rows={3} />
                              <div className="lead-notes-card__actions"><button className="slds-button" type="button" onClick={() => void saveJobNotes(job.id, activeNoteTab)} disabled={savingNoteJobId === job.id}>Save</button></div>
                            </>
                          )}
                        </section>
                      );
                    })()}

                    <section className="lead-notes-card job-notes-legacy" aria-label={`Job ${job.job_order} notes`}>
                      <div className="lead-notes-card__header">
                        <div>
                          <span className="lead-notes-card__icon" aria-hidden="true">✎</span>
                          <strong>{`Job ${job.job_order} Notes`}</strong>
                        </div>
                        {isForemanUser ? <span className="lead-notes-card__badge">Read only</span> : null}
                      </div>
                      {!isForemanUser ? (
                        <>
                          <textarea
                            className="lead-notes-card__input"
                            value={draft.notes}
                            onChange={(event) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, notes: event.target.value } }))}
                            placeholder="Add notes for this job…"
                            rows={4}
                          />
                          <div className="lead-notes-card__actions">
                            <button className="slds-button" type="button" onClick={() => void saveJobNotes(job.id, "notes")} disabled={savingNoteJobId === job.id}>Save Notes</button>
                          </div>
                        </>
                      ) : (
                        <div className={draft.notes.trim() ? "lead-notes-card__body" : "lead-notes-card__body lead-notes-card__body--empty"}>
                          {draft.notes.trim() || "No notes have been added to this job."}
                        </div>
                      )}
                    </section>

                    <section className="lead-notes-card job-notes-legacy" aria-label={`Job ${job.job_order} foreman notes`}>
                      <div className="lead-notes-card__header lead-notes-card__header--foreman">
                        <div>
                          <span className="lead-notes-card__icon lead-notes-card__icon--foreman" aria-hidden="true">✎</span>
                          <strong>{`Job ${job.job_order} Foreman Notes`}</strong>
                        </div>
                      </div>
                        <textarea
                          className="lead-notes-card__input"
                          value={draft.foreman_notes}
                          onChange={(event) => setJobDrafts((prev) => ({ ...prev, [job.id]: { ...draft, foreman_notes: event.target.value } }))}
                          placeholder="Add notes for the foreman…"
                          rows={4}
                        />
                      <div className="lead-notes-card__actions">
                        <button className="slds-button" type="button" onClick={() => void saveJobNotes(job.id, "foreman_notes")} disabled={savingNoteJobId === job.id}>Save Foreman Notes</button>
                      </div>
                    </section>

                    {crewDrafts[job.id] ? (
                      <section className="lead-notes-card lead-crew-card" aria-label={`Job ${job.job_order} crew and schedule`}>
                        <div className="lead-notes-card__header">
                          <div><strong>{`Job ${job.job_order} Crew & Schedule`}</strong></div>
                          <small>Shown on the work order</small>
                        </div>
                        <div className="lead-crew-fields">
                          {([
                            ["crew_size", "Movers", "number", "1"],
                            ["trucks", "Trucks", "number", "1"],
                            ["start_time", "Start time", "time", undefined],
                            ["estimated_hours", "Job time (hours)", "number", "0.25"],
                            ["travel_hours", "Travel time (hours)", "number", "0.25"],
                          ] as const).map(([field, label, type, step]) => (
                            <label key={field}>{label}
                              <input type={type} min={type === "number" ? 0 : undefined} step={step} value={crewDrafts[job.id][field]} disabled={isForemanUser}
                                onChange={(event) => setCrewDrafts((prev) => ({ ...prev, [job.id]: { ...prev[job.id], [field]: event.target.value } }))} />
                            </label>
                          ))}
                        </div>
                        {!isForemanUser ? (
                          <div className="lead-notes-card__actions">
                            <button className="slds-button" type="button" onClick={() => void saveJobCrew(job.id)} disabled={savingCrewJobId === job.id}>{savingCrewJobId === job.id ? "Saving..." : "Save Crew & Schedule"}</button>
                          </div>
                        ) : null}
                      </section>
                    ) : null}

                    {canEditJobs ? (
                      <div style={{ marginTop: 8, display: "flex", gap: 8 }}>
                        <button className="slds-button"
                          type="button"
                          onClick={() => {
                            if (!primary && window.confirm("Delete this job?")) void deleteJob(job.id);
                          }}
                          disabled={busy || primary}
                          style={{ border: "1px solid #dddbda", background: "#fff", color: primary ? "#94a3b8" : "#ba0517", borderRadius: 4, padding: "5px 10px", fontSize: 12 }}
                        >
                          {deletingJobId === job.id ? "Deleting..." : "Delete"}
                        </button>
                      </div>
                    ) : null}

                    <div className="lead-job-files-legacy" style={{ marginTop: 12, border: "1px solid #d8dde6", borderRadius: 8, background: "#f8fafc" }}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, padding: "8px 10px", borderBottom: "1px solid #e2e8f0" }}>
                        <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                          <span style={{ fontSize: 14 }}>📎</span>
                          <strong style={{ fontSize: 12, color: "#0f172a", letterSpacing: "0.02em" }}>{`Job ${job.job_order} Files`}</strong>
                          <span style={{ fontSize: 10, color: "#334155", fontWeight: 700, border: "1px solid #cbd5e1", borderRadius: 999, padding: "2px 7px", background: "#fff" }}>
                            {attachments.length} total
                          </span>
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                          {canEditJobs ? (
                            <label style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", gap: 8, border: "1px solid #d8dde6", borderRadius: 6, padding: "5px 9px", fontSize: 11, fontWeight: 700, cursor: uploadingCount > 0 ? "default" : "pointer", opacity: uploadingCount > 0 ? 0.7 : 1, background: "#fff", whiteSpace: "nowrap" }}>
                              <input
                                type="file"
                                multiple
                                disabled={uploadingCount > 0}
                                style={{ display: "none" }}
                                onChange={(e) => {
                                  const files = Array.from(e.target.files || []);
                                  void uploadAttachments(files);
                                  e.currentTarget.value = "";
                                }}
                              />
                              {uploadingCount > 0 ? `Uploading ${uploadingCount}...` : "Upload"}
                            </label>
                          ) : null}
                          <button className="slds-button"
                            type="button"
                            onClick={() => setFilesModalOpen(true)}
                            style={{ border: "1px solid #0176d3", background: "#fff", color: "#0176d3", borderRadius: 6, padding: "5px 9px", fontSize: 11, fontWeight: 700 }}
                          >
                            More
                          </button>
                        </div>
                      </div>

                      <div style={{ padding: 10, display: "grid", gap: 6 }}>
                        {attachmentsError ? <div style={{ color: "#ba0517", fontSize: 12 }}>{attachmentsError}</div> : null}
                        {attachmentsLoading ? <div style={{ color: "#64748b", fontSize: 12 }}>Loading files...</div> : null}
                        {!attachmentsLoading && quickAttachments.length === 0 ? <div style={{ color: "#706e6b", fontSize: 12 }}>No files for this job yet.</div> : null}
                        {!attachmentsLoading && quickAttachments.length > 0 ? (
                          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 7 }}>
                            {quickAttachments.map((attachment) => (
                              <button className="slds-button"
                                key={attachment.id}
                                type="button"
                                onClick={() => void openPreview(attachment.id, attachment.file_name, attachment.content_type)}
                                style={{ border: "1px solid #dbe4ef", background: "#fff", borderRadius: 8, padding: "8px", fontSize: 11, color: "#334155", textAlign: "left", cursor: "pointer", display: "grid", gap: 4 }}
                                title={attachment.file_name}
                              >
                                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                                  <span style={{ fontSize: 10, fontWeight: 800, color: "#0f172a", border: "1px solid #cbd5e1", borderRadius: 999, padding: "1px 6px", background: "#f8fafc", flexShrink: 0 }}>
                                    {fileIcon(attachment.file_name)}
                                  </span>
                                  <span style={{ fontSize: 10, color: "#64748b" }}>{attachment.document && !attachment.file_size ? "" : `${Math.max(1, Math.round((attachment.file_size || 0) / 1024))} KB`}</span>
                                </div>
                                <div style={{ fontSize: 12, color: "#0f172a", fontWeight: 700, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                  {attachment.file_name}
                                </div>
                                <div style={{ fontSize: 10, color: "#64748b" }}>
                                  {attachment.created_at ? new Date(attachment.created_at).toLocaleDateString() : ""}
                                </div>
                              </button>
                            ))}
                            {attachments.length > quickAttachments.length ? (
                              <button className="slds-button"
                                type="button"
                                onClick={() => setFilesModalOpen(true)}
                                style={{ border: "1px dashed #94a3b8", background: "#f8fafc", borderRadius: 8, padding: "8px", fontSize: 11, color: "#334155", textAlign: "center", fontWeight: 700, cursor: "pointer" }}
                              >
                                View all {attachments.length} files
                              </button>
                            ) : null}
                          </div>
                        ) : null}
                      </div>
                    </div>

                  </div>
                );
              })() : null}
            </div>
          ) : null}

          {activeJobTabId === "__new__" && canEditJobs ? (
          <div style={{ borderTop: "1px solid #e2e8f0", paddingTop: 10, display: "grid", gap: 8 }}>
            <strong style={{ fontSize: 12, color: "#334155" }}>Add Job</strong>
            <div style={{ display: "grid", gap: 10 }}>
              <div className="lead-new-job-grid" style={{ display: "grid", gap: 8, gridTemplateColumns: "minmax(220px, 1fr) 170px 170px" }}>
              <label style={{ display: "grid", gap: 4, fontSize: 11, color: "#475569" }}>
                Company
                <select value={newJobDraft.company_id} onChange={(e) => setNewJobDraft((prev) => ({ ...prev, company_id: e.target.value }))} style={{ border: "1px solid #cbd5e1", borderRadius: 4, padding: "6px 8px", fontSize: 12, background: "#fff" }}>
                  {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
                </select>
              </label>
              <div>
                <span style={{ display: "block", marginBottom: 4, fontSize: 11, fontWeight: 600, color: "#475569" }}>
                  Move Date
                </span>
                <JobDatePicker
                  value={newJobDraft.move_date}
                  onChange={(dateStr) => setNewJobDraft((prev) => ({ ...prev, move_date: dateStr }))}
                  type="move"
                />
              </div>
              <div>
                <span style={{ display: "block", marginBottom: 4, fontSize: 11, fontWeight: 600, color: "#475569" }}>
                  Booked Date
                </span>
                <JobDatePicker
                  value={newJobDraft.booked_move_date}
                  onChange={(dateStr) => setNewJobDraft((prev) => ({ ...prev, booked_move_date: dateStr }))}
                  type="booked"
                  alignRight
                />
              </div>
              </div>
              <div style={{ gridColumn: "1 / -1", border: "1px solid #d8e6f4", borderRadius: 12, background: "linear-gradient(180deg, #f7fbff 0%, #ffffff 100%)", boxShadow: "0 2px 8px rgba(15,23,42,.05)", overflow: "hidden" }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, padding: "10px 12px", borderBottom: "1px solid #e4eef8", background: "#edf5fd" }}>
                  <strong style={{ fontSize: 12, color: "#0f172a", letterSpacing: "0.03em" }}>ROUTE</strong>
                  <span style={{ fontSize: 11, color: "#0369a1", fontWeight: 700 }}>{newJobDraft.stops.length} middle stop{newJobDraft.stops.length === 1 ? "" : "s"}</span>
                </div>

                <div style={{ display: "grid", gap: 10, padding: 12 }}>
                  <label style={{ display: "grid", gap: 4, fontSize: 12, fontWeight: 700, color: "#1e3a8a" }}>
                    Pickup
                    <input
                      type="text"
                      value={newJobDraft.pickup_zip}
                      onChange={(e) => setNewJobDraft((prev) => ({ ...prev, pickup_zip: e.target.value }))}
                      placeholder="Pickup address"
                      style={{ border: "1px solid #bfdbfe", borderRadius: 8, padding: "8px 10px", fontSize: 13, background: "#fff" }}
                    />
                  </label>

                  <div style={{ display: "grid", gap: 8 }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                      <div style={{ fontSize: 12, color: "#334155", fontWeight: 700 }}>Stops</div>
                      <button className="slds-button"
                        type="button"
                        onClick={() => setNewJobDraft((prev) => ({ ...prev, stops: [...prev.stops, ""] }))}
                        style={{ border: "1px solid #2563eb", background: "#fff", color: "#1d4ed8", borderRadius: 8, padding: "5px 10px", fontSize: 11, fontWeight: 700 }}
                      >Add Stop</button>
                    </div>

                    {newJobDraft.stops.length === 0 ? (
                      <div style={{ border: "1px dashed #cbd5e1", borderRadius: 8, padding: "9px 10px", fontSize: 12, color: "#64748b", background: "#f8fafc" }}>No middle stops</div>
                    ) : null}

                    {newJobDraft.stops.map((address, index) => (
                      <div
                        key={`new-stop-${index}`}
                        draggable
                        onDragStart={(e) => {
                          e.dataTransfer.setData("text/plain", String(index));
                          e.dataTransfer.effectAllowed = "move";
                        }}
                        onDragOver={(e) => e.preventDefault()}
                        onDrop={(e) => {
                          e.preventDefault();
                          const from = Number(e.dataTransfer.getData("text/plain"));
                          if (!Number.isInteger(from) || from < 0 || from >= newJobDraft.stops.length || from === index) return;
                          const next = [...newJobDraft.stops];
                          const [moved] = next.splice(from, 1);
                          next.splice(index, 0, moved);
                          setNewJobDraft((prev) => ({ ...prev, stops: next }));
                        }}
                        style={{ display: "grid", gridTemplateColumns: "28px 1fr auto", gap: 8, alignItems: "center", border: "1px solid #dbe4ef", borderRadius: 8, background: "#fff", padding: 8 }}
                      >
                        <span title="Drag" style={{ width: 24, height: 24, borderRadius: 6, border: "1px solid #cbd5e1", color: "#64748b", fontSize: 12, fontWeight: 800, display: "inline-flex", alignItems: "center", justifyContent: "center", cursor: "grab", userSelect: "none" }}>⋮⋮</span>
                        <input
                          value={address}
                          onChange={(e) => {
                            const next = [...newJobDraft.stops];
                            next[index] = e.target.value;
                            setNewJobDraft((prev) => ({ ...prev, stops: next }));
                          }}
                          placeholder="Stop address"
                          style={{ border: "1px solid #cbd5e1", borderRadius: 8, padding: "8px 10px", fontSize: 13, background: "#fff" }}
                        />
                        <button className="slds-button"
                          type="button"
                          onClick={() => {
                            setNewJobDraft((prev) => ({ ...prev, stops: prev.stops.filter((_, i) => i !== index) }));
                          }}
                          style={{ border: "1px solid #fecaca", background: "#fff", color: "#b91c1c", borderRadius: 8, padding: "5px 10px", fontSize: 11, fontWeight: 700 }}
                        >Remove</button>
                      </div>
                    ))}
                  </div>

                  <label style={{ display: "grid", gap: 4, fontSize: 12, fontWeight: 700, color: "#166534" }}>
                    Delivery
                    <input
                      type="text"
                      value={newJobDraft.delivery_zip}
                      onChange={(e) => setNewJobDraft((prev) => ({ ...prev, delivery_zip: e.target.value }))}
                      placeholder="Delivery address"
                      style={{ border: "1px solid #bbf7d0", borderRadius: 8, padding: "8px 10px", fontSize: 13, background: "#fff" }}
                    />
                  </label>
                </div>
              </div>
            </div>
            <section className="lead-notes-card" aria-label="New job notes">
              <div className="lead-notes-card__header">
                <div>
                  <span className="lead-notes-card__icon" aria-hidden="true">✎</span>
                  <strong>Job Notes</strong>
                </div>
              </div>
              <textarea
                className="lead-notes-card__input"
                value={newJobDraft.notes}
                onChange={(event) => setNewJobDraft((prev) => ({ ...prev, notes: event.target.value }))}
                placeholder="Add notes for this job…"
                rows={4}
              />
            </section>
            <section className="lead-notes-card" aria-label="New job foreman notes">
              <div className="lead-notes-card__header lead-notes-card__header--foreman">
                <div>
                  <span className="lead-notes-card__icon lead-notes-card__icon--foreman" aria-hidden="true">✎</span>
                  <strong>New Job Foreman Notes</strong>
                </div>
              </div>
              <textarea
                className="lead-notes-card__input"
                value={newJobDraft.foreman_notes}
                onChange={(event) => setNewJobDraft((prev) => ({ ...prev, foreman_notes: event.target.value }))}
                placeholder="Add notes for the foreman…"
                rows={4}
              />
            </section>
            <div>
              <button className="slds-button" type="button" onClick={() => void addJob()} disabled={addingJob} style={{ border: "1px solid #0176d3", background: "#0176d3", color: "#fff", borderRadius: 4, padding: "6px 12px", fontSize: 12, fontWeight: 600 }}>
                {addingJob ? "Adding..." : "Add Job"}
              </button>
            </div>
          </div>
          ) : null}
        </div>
      </div>

      {!isDispatchUser && (user?.role === "admin" || user?.role === "sales_rep") &&
        renderSection("Other Info", [...META_FIELDS, ...otherFields])}

      {canViewLeadCommunications && !aurora ? (
        <>
        <LeadSidePanel key={leadId} active={activeTab} onSelect={setActiveTab} requested={!!requestedPanel} actions={sideActions}>
          <div style={{ display: "none", borderBottom: "1px solid #dddbda", background: "#f3f2f2" }}>
            <button className="slds-button"
              onClick={() => setActiveTab("conversations")}
              style={{
                padding: "10px 18px",
                border: "none",
                borderBottom: activeTab === "conversations" ? "3px solid #0176d3" : "3px solid transparent",
                background: activeTab === "conversations" ? "#fff" : "transparent",
                fontWeight: 600,
                fontSize: 13,
                color: activeTab === "conversations" ? "#032d60" : "#3e3e3c",
                cursor: "pointer",
              }}
            >
              Conversations
            </button>
            <button className="slds-button"
              onClick={() => setActiveTab("activity")}
              style={{
                padding: "10px 18px",
                border: "none",
                borderBottom: activeTab === "activity" ? "3px solid #0176d3" : "3px solid transparent",
                background: activeTab === "activity" ? "#fff" : "transparent",
                fontWeight: 600,
                fontSize: 13,
                color: activeTab === "activity" ? "#032d60" : "#3e3e3c",
                cursor: "pointer",
              }}
            >
              Activity
            </button>
            <button className="slds-button"
              onClick={() => setActiveTab("logs")}
              style={{
                padding: "10px 18px",
                border: "none",
                borderBottom: activeTab === "logs" ? "3px solid #0176d3" : "3px solid transparent",
                background: activeTab === "logs" ? "#fff" : "transparent",
                fontWeight: 600,
                fontSize: 13,
                color: activeTab === "logs" ? "#032d60" : "#3e3e3c",
                cursor: "pointer",
              }}
            >
              Logs
            </button>
          </div>
          <div style={{ padding: 16 }}>
            {activeTab === "conversations" ? (
              conversationPanel
            ) : activeTab === "activity" ? (
              tasksPanel
            ) : activeTab === "logs" ? (
              <LeadLogsPanel leadId={leadId!} token={token} />
            ) : null}
          </div>
        </LeadSidePanel>
        <section style={{ marginTop: 32, border: '1px solid #dddbda', borderRadius: 8, background: '#fff', padding: 16 }}>
          <h2 style={{ margin: '0 0 16px', color: '#032d60', fontSize: 16 }}>Logs</h2>
          <LeadLogsPanel leadId={leadId!} token={token} />
        </section>
        </>
      ) : !canViewLeadCommunications ? (
        <LeadSidePanel key={leadId} active={activeTab} onSelect={setActiveTab} requested={false} showTabs={false} actions={sideActions} />
      ) : null}
      {liveSwitchOpen && leadId && <LiveSwitchPanel key={leadId} leadId={leadId} hasCustomerPage={lead?.has_customer_page === true} onClose={() => setLiveSwitchOpen(false)} onUploaded={() => { void loadAllJobAttachments(); void loadLead(); }} />}
      </div>
      {canViewLeadCommunications && aurora ? (
        <AuroraLeadRail leadId={leadId!} status={String(lead.status || "")} phone={lead.phone_number ? String(lead.phone_number) : ""}
          email={lead.email ? String(lead.email) : ""} requested={requestedPanel}
          chat={conversationPanel} tasks={tasksPanel} log={<LeadLogsPanel leadId={leadId!} token={token} />} actions={sideActions} />
      ) : null}
      </div>
    </div>
  );
}
