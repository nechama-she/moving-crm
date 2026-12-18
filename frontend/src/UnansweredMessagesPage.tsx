import FollowupFilters, { localDate } from './FollowupFilters';
import UnansweredEmails from "./UnansweredEmails";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { activityActor, activityLabel, type ActivityRow } from "./customerActivity";
import { CUSTOMER_PAGE_EVENT, customerPageStateLabel, type CustomerPageRow } from "./customerPageStates";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";
import { RealtimeEvent, useRealtimeUpdates } from "./useRealtimeUpdates";
import MessageAttachments, { attachmentSummary, MessageAttachment } from "./MessageAttachments";
import ConnectCommunicationLeadModal, { CommunicationTarget } from "./ConnectCommunicationLeadModal";
import { createQueueRefreshScheduler } from "./queueRefreshScheduler";

type SmartMovingFields = { smartmoving_id?: string; quote_number?: string };
function SmartMovingCell({ row }: { row: SmartMovingFields }) {
  const id = row.smartmoving_id?.trim();
  // Without a quote number, a short link label instead of the long opportunity id.
  const label = row.quote_number?.trim() || (id ? "Open" : "");
  return <td style={{ padding: "14px 16px", borderBottom: "1px solid #eef1f4", whiteSpace: "nowrap" }}>
    {id ? <a href={`https://app.smartmoving.com/opportunities/${encodeURIComponent(id)}/sales`} title={`SmartMoving opportunity ${id}`}
      target="_blank" rel="noopener noreferrer" onClick={event => event.stopPropagation()}
      onKeyDown={event => event.stopPropagation()} style={{ color: "#0b5cab", fontWeight: 700 }}>{label}</a> : label || "-"}
  </td>;
}
const smartMovingHeader = <th style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", background: "#f8fafc" }}>SmartMoving</th>;

type MessageTab = "unanswered" | "ended";
type QueueTab = "messages" | "emails" | "calls" | "leads" | "followups" | "signatures" | "customer-page" | "customer-chat" | "message-state" | "missed-call-state" | "stale-state" | "contact-history";
// An estimate or a Bill of Lading spot signed on a customer page.
type LeadTab = "new" | "overdue";
type MessageRow = SmartMovingFields & { channel: string; message_id: string; lead_id: string; client_identifier: string; company_identifier: string; client: string; client_number: string; message: string; attachments?: MessageAttachment[]; rep: string; company: string; destination_number: string; destination_name: string; occurred_at: string };
type MissedCallRow = SmartMovingFields & { call_id: string; lead_id: string; client_identifier: string; company_identifier: string; client: string; rep: string; company: string; ring_number: string; ring_target: string; missed_count: number; first_missed_at: string; latest_missed_at: string };
type FirstContactLead = SmartMovingFields & { lead_id: string; client: string; client_phone: string; rep: string; company: string; status: string; created_at: string; age_minutes: number };
type FollowupAttempt = { task_id?: string; notes?: string; task_type?: string; number?: number; kind: "call" | "message"; label: string; period: string; scheduled_start: string; scheduled_end: string; completed_at: string; status: "completed" | "not_sent" | "on_time" | "delayed" | "overdue" | "open" | "upcoming" };
type FollowupLead = SmartMovingFields & { lead_id: string; client: string; client_phone: string; rep: string; company: string; status: string; priority: number; created_at: string; next_due: string; smartmoving_created_time: string; created_time_source: "smartmoving" | "crm"; completed_count: number; completed_message_count: number; overdue_count: number; overdue_message_count: number; attempts: FollowupAttempt[]; message_attempts: FollowupAttempt[]; timeline: FollowupAttempt[] };
type RawMessageState = SmartMovingFields & { channel: string; message_id: string; lead_id: string | null; client_identifier: string; company_identifier: string; direction: string; conversation_ended: boolean; occurred_at: string };
type RawMissedCallState = SmartMovingFields & { client_identifier: string; company_identifier: string; call_id: string; lead_id: string | null; missed_count: number; first_missed_at: string; latest_missed_at: string };
type CustomerPageTab = "all" | "opened" | "code_requested" | "verified";
// The work queue's cards in their default order; each user can put them in their own (QUEUE_CARDS in unanswered_messages.py).
const QUEUE_CARDS = ["customer-page", "customer-chat", "messages", "emails", "calls", "leads", "followups", "signatures", "message-state", "missed-call-state", "first-contact-state"] as const;
type QueueCard = typeof QUEUE_CARDS[number];
// The CRM's own state tables: admins only (a sales rep neither sees nor loads them).
const ADMIN_CARDS: QueueCard[] = ["message-state", "missed-call-state", "first-contact-state"];
const ADMIN_TABS: QueueTab[] = ["message-state", "missed-call-state", "stale-state", "contact-history"];
// The user's saved order, with any card it does not name in its default place: after the card before it by default.
function arrangeCards(saved: string[]): QueueCard[] {
  const order = [...new Set(saved)].filter((key): key is QueueCard => (QUEUE_CARDS as readonly string[]).includes(key));
  QUEUE_CARDS.forEach((key, index) => {
    if (order.includes(key)) return;
    const before = QUEUE_CARDS.slice(0, index).reverse().find((card) => order.includes(card));
    order.splice(before ? order.indexOf(before) + 1 : 0, 0, key);
  });
  return order;
}
// How many customer page rows are at each step.
const countByState = (rows: CustomerPageRow[]) => {
  const counts = { opened: 0, code_requested: 0, verified: 0, chat: 0 };
  rows.forEach((row) => { counts[row.state] += 1; });
  return counts;
};
type NumberMenu = { number: string; x: number; y: number; connectTarget?: CommunicationTarget } | null;

const displayPhone = (value: string) => {
  const digits = String(value || "").replace(/\D/g, "");
  const local = digits.length === 11 && digits.startsWith("1") ? digits.slice(1) : digits;
  return local.length === 10 ? `(${local.slice(0, 3)}) ${local.slice(3, 6)}-${local.slice(6)}` : value;
};

async function queueWindow(url: string, params: URLSearchParams, token: string | null, size: number) {
  const start = Number(params.get("offset") || 0);
  const pages = await Promise.all(Array.from({ length: Math.max(1, Math.ceil(size / 50)) }, async (_, index) => {
    const page = new URLSearchParams(params);
    page.set("offset", String(start + index * 50));
    const response = await fetch(`${url}?${page}`, { headers: authHeaders(token) });
    if (!response.ok) throw new Error(`Queue HTTP ${response.status}`);
    return response.json();
  }));
  return { ...pages[0], items: pages.flatMap((page) => page.items || []), has_more: pages[pages.length - 1].has_more };
}

// openMenu: the number's Ignore menu; without it (a sales rep: the ignored numbers are an admin setting), the number alone.
function IgnoreNumberTarget({ number, name, showUnknown = false, openMenu }: { number: string; name?: string; showUnknown?: boolean; openMenu?: (number: string, x: number, y: number) => void }) {
  const holdTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancelHold = () => { if (holdTimer.current) clearTimeout(holdTimer.current); holdTimer.current = null; };
  const label = <>
    <strong>{displayPhone(number)}</strong>
    {name || showUnknown ? <div style={{ color: "#64748b", fontSize: 12, marginTop: 3 }}>{name || "Unknown number"}</div> : null}
  </>;
  if (!openMenu) return <div>{label}</div>;
  return <div
    title="Right-click or press and hold for options"
    onContextMenu={(event) => { event.preventDefault(); cancelHold(); openMenu(number, event.clientX, event.clientY); }}
    onPointerDown={(event) => {
      if (event.pointerType !== "touch") return;
      const { clientX, clientY } = event;
      cancelHold();
      holdTimer.current = setTimeout(() => openMenu(number, clientX, clientY), 550);
    }}
    onPointerUp={cancelHold}
    onPointerCancel={cancelHold}
    onPointerMove={cancelHold}
    style={{ userSelect: "text", WebkitUserSelect: "text", touchAction: "manipulation", cursor: "pointer" }}
  >
    {label}
  </div>;
}

function CollapsibleNotes({ notes, style }: { notes: string; style?: React.CSSProperties }) {
  const [open, setOpen] = useState(false);
  const [overflows, setOverflows] = useState(false);
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const element = ref.current;
    if (element && !open) setOverflows(element.scrollHeight > element.clientHeight + 1);
  }, [notes, open]);
  return <div style={style}>
    <div ref={ref} style={{ whiteSpace: 'pre-wrap', ...(open ? {} : { display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: 2, overflow: 'hidden' }) }}>{notes}</div>
    {overflows && <button type="button" onClick={event => { event.stopPropagation(); setOpen(value => !value); }} style={{ padding: 0, marginTop: 2, border: 'none', background: 'none', color: '#0b5cab', fontSize: 12, cursor: 'pointer' }}>{open ? 'Show less' : 'Show more'}</button>}
  </div>;
}

const FOLLOWUPS_COLLAPSED_KEY = "salesWorkQueue.followupsCollapsed";

function CollapsibleHeight({ children, maxHeight = 160 }: { children: React.ReactNode; maxHeight?: number }) {
  const [open, setOpen] = useState(false);
  const [overflows, setOverflows] = useState(false);
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setOverflows(element.scrollHeight > maxHeight + 1);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [maxHeight]);
  return <div>
    <div ref={ref} style={{ maxHeight: open ? undefined : maxHeight, overflow: 'hidden', ...(overflows && !open ? { WebkitMaskImage: 'linear-gradient(#000 70%, transparent)', maskImage: 'linear-gradient(#000 70%, transparent)' } : {}) }}>{children}</div>
    {overflows && <button type="button" onClick={event => { event.stopPropagation(); setOpen(value => !value); }} style={{ padding: '6px 0 0', border: 'none', background: 'none', color: '#0b5cab', fontSize: 12, cursor: 'pointer' }}>{open ? 'Show less' : 'Show more'}</button>}
  </div>;
}

function FollowupTaskItem({ task, leadId }: { task: FollowupAttempt; leadId: string }) {
  const completed = task.status === 'completed';
  const due = task.status === 'open';
  const color = completed ? '#2e844a' : due ? '#0176d3' : task.status === 'overdue' ? '#b91c1c' : '#64748b';
  const timestamp = completed ? task.completed_at : task.scheduled_end;
  const date = timestamp ? new Date(timestamp).toLocaleString(undefined, { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';
  return <div style={{ padding: '5px 8px', borderLeft: `3px solid ${due ? color : 'transparent'}`, borderRadius: 4, background: due ? '#eef6ff' : undefined, fontSize: 12 }}>
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 14px', alignItems: 'baseline' }}>
      <Link onClick={event => event.stopPropagation()} to={`/leads/${leadId}${task.task_id ? `?task=${encodeURIComponent(task.task_id)}` : ''}#tasks`} target="_blank" rel="noopener noreferrer">{task.label}</Link>
      <span style={{ color }}><strong>{completed ? 'Completed' : due ? 'Due now' : task.status === 'overdue' ? 'Overdue' : 'Upcoming'}</strong>{date ? ` - ${date}` : ''}</span>
    </div>
    <div style={{ color: '#64748b', marginTop: 3 }}><span style={{ textTransform: 'capitalize' }}>{task.task_type === 'text' ? 'Text message' : task.task_type || 'Other'}</span>{task.notes && <CollapsibleNotes notes={task.notes} style={{ marginTop: 3 }} />}</div>
  </div>;
}

function FollowupStatus({ attempt, leadId }: { attempt: FollowupAttempt; leadId: string }) {
  const due = attempt.status === "open";
  const color = due ? "#075bad" : attempt.status === "overdue" ? "#b91c1c" : attempt.status === "delayed" ? "#b45309" : attempt.status === "on_time" || attempt.status === "completed" ? "#2e844a" : "#64748b";
  const label = attempt.status === "on_time" || attempt.status === "completed" ? "Completed" : attempt.status === "delayed" ? "Delayed" : attempt.status === "overdue" ? "Overdue" : attempt.status === "open" ? "Open" : attempt.status === "not_sent" ? "Not sent" : "Upcoming";
  const isCall = attempt.kind === "call";
  return <div style={{ display: "grid", gridTemplateColumns: isCall ? "22px 90px minmax(0, 1fr)" : "140px minmax(0, 1fr)", gap: 6, alignItems: "baseline", fontSize: 12, padding: "2px 6px", borderRadius: 4, background: due ? "#eef6ff" : undefined, borderLeft: due ? "3px solid #0176d3" : "3px solid transparent" }}>
    {isCall ? <strong>{attempt.number ? `${attempt.number}.` : ""}</strong> : null}
    <Link style={{ overflowWrap: "anywhere" }} onClick={event => event.stopPropagation()} to={`/leads/${leadId}${attempt.task_id ? `?task=${encodeURIComponent(attempt.task_id)}` : ''}#tasks`} target="_blank" rel="noopener noreferrer">{attempt.label}</Link>
    <span style={{ color }}><strong>{label}</strong>{attempt.completed_at ? ` - ${new Date(attempt.completed_at).toLocaleString()}` : ` - due by ${new Date(attempt.scheduled_end).toLocaleString()}`}</span>
    {attempt.notes && <CollapsibleNotes notes={attempt.notes} style={{ gridColumn: "1 / -1", color: "#64748b" }} />}
  </div>;
}

// A row's rep for the rep filter on every tab: some rows leave it empty when the lead has no rep (or there is no lead),
// which the filter calls "Unassigned".
const repOf = (row: { rep?: string }) => row.rep || "Unassigned";

export default function UnansweredMessagesPage() {
  const { token, user } = useAuth();
  // A sales rep works their own leads' items only (the server sends no others): no Rep filter, and no Ignore number menu.
  const isRep = user?.role === "sales_rep";
  // A Customer Activity notice opens this page with its event (?activity=): that tab, with the event's row marked.
  const [searchParams] = useSearchParams();
  const markedActivity = searchParams.get("activity") || "";
  const markedCustomerPage = searchParams.get("customer_page") || "";
  const markedQueue = searchParams.get("queue") === "customer-chat" ? "customer-chat" : searchParams.get("queue") === "customer-page" ? "customer-page"
    : searchParams.get("queue") === "emails" ? "emails" : null;
  const [queueTab, setQueueTab] = useState<QueueTab>(() => {
    if (searchParams.get("activity")) return "signatures";
    if (markedQueue) return markedQueue;
    try {
      const saved = sessionStorage.getItem("sales-work-queue.tab");
      return (["messages", "emails", "calls", "leads", "followups", "signatures", "customer-page", "customer-chat", "message-state", "missed-call-state", "stale-state", "contact-history"] as string[]).includes(saved || "")
        && !(isRep && ADMIN_TABS.includes(saved as QueueTab)) ? saved as QueueTab : "messages";
    } catch { return "messages"; }
  });
  const [tab, setTab] = useState<MessageTab>(() => {
    try { return sessionStorage.getItem("sales-work-queue.messages-tab") === "ended" ? "ended" : "unanswered"; }
    catch { return "unanswered"; }
  });
  useEffect(() => {
    try {
      sessionStorage.setItem("sales-work-queue.tab", queueTab);
      sessionStorage.setItem("sales-work-queue.messages-tab", tab);
    } catch { /* Storage can be disabled by the browser. */ }
  }, [queueTab, tab]);
  const [items, setItems] = useState<MessageRow[]>([]);
  const [messageCursor, setMessageCursor] = useState("");
  const [messageHasMore, setMessageHasMore] = useState(false);
  const [loadingMoreMessages, setLoadingMoreMessages] = useState(false);
  const [counts, setCounts] = useState({ unanswered: 0, ended: 0 });
  const [globalCounts, setGlobalCounts] = useState({ unanswered: 0, ended: 0 });
  // Unanswered Emails' count: from the queue's summary, then from the tab's own list.
  const [emailCount, setEmailCount] = useState(0);
  const [emailsRevision, setEmailsRevision] = useState(0);
  const [missedCalls, setMissedCalls] = useState<MissedCallRow[]>([]);
  const [missedCallCount, setMissedCallCount] = useState(0);
  const [globalMissedCallCount, setGlobalMissedCallCount] = useState(0);
  const [messageStates, setMessageStates] = useState<RawMessageState[]>([]);
  const [loadingMessageStates, setLoadingMessageStates] = useState(false);
  const [cleanupProgress, setCleanupProgress] = useState<{ checked: number; total: number } | null>(null);
  const cleanupRunning = useRef(false);
  const [missedCallStates, setMissedCallStates] = useState<RawMissedCallState[]>([]);
  const [loadingMissedCallStates, setLoadingMissedCallStates] = useState(false);
  const [leadTab, setLeadTab] = useState<LeadTab>("overdue");
  const [firstContactLeads, setFirstContactLeads] = useState<FirstContactLead[]>([]);
  const [firstContactCounts, setFirstContactCounts] = useState({ new: 0, overdue: 0 });
  const [globalFirstContactCounts, setGlobalFirstContactCounts] = useState({ new: 0, overdue: 0 });
  const [firstContactHasMore, setFirstContactHasMore] = useState(false);
  const [loadingLeads, setLoadingLeads] = useState(false);
  const [staleStates, setStaleStates] = useState<(SmartMovingFields & {lead_id: string; client: string; phone: string; waiting_since: string})[]>([]);
  const [loadingStaleStates, setLoadingStaleStates] = useState(false);
  const [contactHistory, setContactHistory] = useState<(SmartMovingFields & {lead_id: string; client: string; phone: string; contacted_at: string; recorded_at: string | null; outcome: string; evidence: Record<string, string>})[]>([]);
  const [loadingContactHistory, setLoadingContactHistory] = useState(false);
  const [ignoringLead, setIgnoringLead] = useState<string | null>(null);
  const [reloadingContacts, setReloadingContacts] = useState(false);
  const contactReloadRunning = useRef(false);
  const [followupTab, setFollowupTab] = useState<"overdue" | "due">("overdue");
  const [followupPriority, setFollowupPriority] = useState('all');
  const [followupFrom, setFollowupFrom] = useState(() => localDate());
  const [followupTo, setFollowupTo] = useState(() => localDate());
  // Oldest due first, so the day starts with what is most late.
  const [followupSort, setFollowupSort] = useState<"asc" | "desc">("asc");
  const [followupLeads, setFollowupLeads] = useState<FollowupLead[]>([]);
  const [followupCounts, setFollowupCounts] = useState({ all: 0, overdue: 0, due: 0 });
  const [priorityCounts, setPriorityCounts] = useState<Record<string, number>>({});
  const [followupFilterOptions, setFollowupFilterOptions] = useState({ reps: [] as string[], companies: [] as string[] });
  const [followupHasMore, setFollowupHasMore] = useState(false);
  const [loadingFollowups, setLoadingFollowups] = useState(false);
  const [exportingFollowups, setExportingFollowups] = useState(false);
  const [expandedFollowups, setExpandedFollowups] = useState<Set<string>>(() => new Set());
  const [followupsCollapsed, setFollowupsCollapsed] = useState(() => {
    try { return localStorage.getItem(FOLLOWUPS_COLLAPSED_KEY) === "1"; } catch { return false; }
  });
  const toggleFollowupsCollapsed = () => {
    const next = !followupsCollapsed;
    setFollowupsCollapsed(next);
    setExpandedFollowups(new Set());
    try { localStorage.setItem(FOLLOWUPS_COLLAPSED_KEY, next ? "1" : "0"); } catch { /* storage unavailable */ }
  };
  const [loading, setLoading] = useState(true);
  const [loadingCalls, setLoadingCalls] = useState(true);
  const [queueStatus, setQueueStatus] = useState<{ enabled: boolean; ready: boolean; stale: boolean; updated_at: string | null } | null>(null);
  const [validatingTab, setValidatingTab] = useState<QueueTab | null>(null);
  const [validationNotice, setValidationNotice] = useState("");
  const [error, setError] = useState("");
  const [numberMenu, setNumberMenu] = useState<NumberMenu>(null);
  const openNumberMenu = isRep ? undefined : (number: string, x: number, y: number) => setNumberMenu({ number, x, y });
  const [connectTarget, setConnectTarget] = useState<CommunicationTarget | null>(null);
  const [repFilter, setRepFilter] = useState("");
  const [companyFilter, setCompanyFilter] = useState("");
  const [platformFilter, setPlatformFilter] = useState("");
  const [directoryReps, setDirectoryReps] = useState<string[]>([]);
  const [directoryCompanies, setDirectoryCompanies] = useState<string[]>([]);
  const processedEvents = useRef(new Set<string>());
  const loadingRef = useRef(true);
  const loadingCallsRef = useRef(false);
  const messageRequest = useRef(0);
  const callRequest = useRef(0);
  const pendingEvents = useRef<RealtimeEvent[]>([]);
  const messageLoadSentinel = useRef<HTMLDivElement | null>(null);
  const leadLoadSentinel = useRef<HTMLDivElement | null>(null);
  const followupLoadSentinel = useRef<HTMLDivElement | null>(null);
  const queueRefreshScheduler = useRef<ReturnType<typeof createQueueRefreshScheduler> | null>(null);
  const leadRequest = useRef(0);
  const followupRequest = useRef(0);
  const leadInFlight = useRef(Promise.resolve());
  const followupInFlight = useRef(Promise.resolve());
  const loadedSizes = useRef({ leads: 0, followups: 0 });
  loadedSizes.current = { leads: firstContactLeads.length, followups: followupLeads.length };
  const queueFilterKey = `${token}|${leadTab}|${followupTab}|${followupPriority}|${followupFrom}|${followupTo}|${followupSort}|${repFilter}|${companyFilter}`;
  const currentQueueFilterKey = useRef(queueFilterKey);
  currentQueueFilterKey.current = queueFilterKey;

  useEffect(() => {
    Promise.allSettled([
      fetch(`${API_BASE}/api/users/mine-reps`, { headers: authHeaders(token) }).then((response) => response.ok ? response.json() : []),
      fetch(`${API_BASE}/api/companies/mine`, { headers: authHeaders(token) }).then((response) => response.ok ? response.json() : []),
    ]).then(([repsResult, companiesResult]) => {
      if (repsResult.status === "fulfilled" && Array.isArray(repsResult.value)) {
        setDirectoryReps(repsResult.value.map((item) => String(item.name || "")).filter(Boolean));
      }
      if (companiesResult.status === "fulfilled" && Array.isArray(companiesResult.value)) {
        setDirectoryCompanies(companiesResult.value.map((item) => String(item.name || "")).filter(Boolean));
      }
    });
  }, [token]);

  const loadMessages = useCallback(async () => {
    const request = ++messageRequest.current;
    loadingRef.current = true;
    setLoading(true);
    setError("");
    try {
      const messageParams = new URLSearchParams({ ended: String(tab === "ended"), limit: "20" });
      if (repFilter) messageParams.set("rep", repFilter);
      if (companyFilter) messageParams.set("company", companyFilter);
      if (platformFilter) messageParams.set("platform", platformFilter);
      const messageResponse = await fetch(`${API_BASE}/api/unanswered-messages?${messageParams.toString()}`, { headers: authHeaders(token) });
      const messageData = await messageResponse.json().catch(() => ({}));
      if (request !== messageRequest.current) return;
      if (messageResponse.ok) {
        setItems(messageData.items || []);
        setMessageCursor(String(messageData.next_cursor || ""));
        setMessageHasMore(Boolean(messageData.has_more));
        setCounts(messageData.counts || { unanswered: 0, ended: 0 });
        setGlobalCounts(messageData.global_counts || messageData.counts || { unanswered: 0, ended: 0 });
      } else {
        throw new Error(`Unanswered Messages HTTP ${messageResponse.status}: ${String(messageData.detail || "request failed")}`);
      }
    } catch (reason) {
      if (request === messageRequest.current) setError(reason instanceof Error ? reason.message : "Could not load messages");
    } finally {
      if (request === messageRequest.current) {
        loadingRef.current = false;
        setLoading(false);
      }
    }
  }, [tab, token, repFilter, companyFilter, platformFilter]);

  const loadCalls = useCallback(async () => {
    const request = ++callRequest.current;
    loadingCallsRef.current = true;
    setLoadingCalls(true);
    try {
      const callParams = new URLSearchParams({ limit: "100" });
      if (repFilter) callParams.set("rep", repFilter);
      if (companyFilter) callParams.set("company", companyFilter);
      const callsResponse = await fetch(`${API_BASE}/api/unanswered-messages/missed-calls?${callParams.toString()}`, { headers: authHeaders(token) });
      const callsData = await callsResponse.json().catch(() => ({}));
      if (request !== callRequest.current) return;
      if (callsResponse.ok) {
        setMissedCalls(platformFilter && platformFilter !== "calls" ? [] : (callsData.items || []));
        setMissedCallCount(platformFilter && platformFilter !== "calls" ? 0 : Number(callsData.count || 0));
        setGlobalMissedCallCount(Number(callsData.global_count ?? callsData.count ?? 0));
      } else {
        throw new Error(`Missed Calls HTTP ${callsResponse.status}: ${String(callsData.detail || "request failed")}`);
      }
    } catch (reason) {
      if (request === callRequest.current) setError(reason instanceof Error ? reason.message : "Could not load missed calls");
    } finally {
      if (request === callRequest.current) {
        loadingCallsRef.current = false;
        setLoadingCalls(false);
      }
    }
  }, [token, repFilter, companyFilter, platformFilter]);

  const load = useCallback(() => Promise.all([loadMessages(), loadCalls()]), [loadMessages, loadCalls]);

  const [cardOrder, setCardOrder] = useState<QueueCard[]>([...QUEUE_CARDS]);
  const [draggedCard, setDraggedCard] = useState<QueueCard | null>(null);
  const savedCardOrder = useRef<string | null>(null);
  const moveCard = (card: QueueCard, onto: QueueCard) => {
    if (card === onto) return;
    setCardOrder((current) => {
      const next = current.filter((key) => key !== card);
      next.splice(current.indexOf(onto), 0, card);
      return next;
    });
  };
  const saveCardOrder = () => {
    const cards = JSON.stringify(cardOrder);
    if (cards === savedCardOrder.current) return;
    savedCardOrder.current = cards;
    void fetch(`${API_BASE}/api/unanswered-messages/card-order`, { method: "PUT", headers: { "Content-Type": "application/json", ...authHeaders(token) }, body: JSON.stringify({ cards: cardOrder }) })
      .then((response) => { if (!response.ok) setError(`Could not save the card order (HTTP ${response.status})`); });
  };

  const loadSummary = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/summary`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error(`Queue counts HTTP ${response.status}`);
      const data = await response.json();
      setQueueStatus({ enabled: Boolean(data.enabled), ready: Boolean(data.ready), stale: Boolean(data.stale), updated_at: data.updated_at || null });
      setGlobalCounts(data.messages);
      setEmailCount(data.emails?.unanswered || 0);
      setGlobalMissedCallCount(data.missed_calls);
      if (data.first_contact) setGlobalFirstContactCounts(data.first_contact);
      // The user's card order, taken once: later counts never undo a card being moved.
      if (savedCardOrder.current === null) {
        const order = arrangeCards(Array.isArray(data.card_order) ? data.card_order : []);
        savedCardOrder.current = JSON.stringify(order);
        setCardOrder(order);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load queue counts");
    }
  }, [token]);


  const loadMessageStates = useCallback(async () => {
    setLoadingMessageStates(true);
    setError("");
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/message-states/all`, { headers: authHeaders(token) });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `Message state HTTP ${response.status}`);
      setMessageStates(Array.isArray(data.items) ? data.items : []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load message state table");
    } finally {
      setLoadingMessageStates(false);
    }
  }, [token]);


  const cleanMessageStates = async () => {
    if (cleanupRunning.current) return;
    cleanupRunning.current = true;
    setCleanupProgress({ checked: 0, total: 0 });
    setError("");
    setValidationNotice("");
    let removed = 0;
    let unverified = 0;
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/message-states/all`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error(`Message states HTTP ${response.status}`);
      const data = await response.json();
      const targets: RawMessageState[] = (data.items || []).filter((row: RawMessageState) => !row.conversation_ended);
      setCleanupProgress({ checked: 0, total: targets.length });
      // Each request verifies actual history. These are finite work batches,
      // not polling; no requests continue after the selected rows are checked.
      for (let start = 0; start < targets.length; start += 3) {
        await Promise.all(targets.slice(start, start + 3).map(async (row) => {
          try {
            const result = await fetch(`${API_BASE}/api/unanswered-messages/message-states/clean`, {
              method: "POST", headers: { ...authHeaders(token), "Content-Type": "application/json" },
              body: JSON.stringify({ channel: row.channel, message_id: row.message_id }),
            });
            if (!result.ok) throw new Error(`Check HTTP ${result.status}`);
            const outcome = await result.json();
            removed += Number(outcome.removed || 0);
            if (outcome.result === "unverified" || outcome.result === "changed_during_check") unverified += 1;
            if (outcome.removed) setMessageStates((current) => current.filter((item) => item.channel !== row.channel || item.message_id !== row.message_id));
          } catch {
            unverified += 1;
          }
          setCleanupProgress((current) => current ? { ...current, checked: current.checked + 1 } : null);
        }));
      }
      setValidationNotice(`Checked ${targets.length} entries. Removed ${removed} answered entries.${unverified ? ` ${unverified} could not be verified and were kept.` : ""}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not check message history");
    } finally {
      await Promise.allSettled([...(isRep ? [] : [loadMessageStates()]), loadSummary(), loadMessages()]);
      cleanupRunning.current = false;
      setCleanupProgress(null);
    }
  };

  const loadMissedCallStates = useCallback(async () => {
    setLoadingMissedCallStates(true);
    setError("");
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/missed-call-states/all`, { headers: authHeaders(token) });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `Missed-call state HTTP ${response.status}`);
      setMissedCallStates(Array.isArray(data.items) ? data.items : []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load missed-call state table");
    } finally {
      setLoadingMissedCallStates(false);
    }
  }, [token]);


  const loadContactHistory = useCallback(async () => {
    setLoadingContactHistory(true);
    setError("");
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/first-contact-history/all`, { headers: authHeaders(token), cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `Contact history HTTP ${response.status}`);
      setContactHistory(data.items || []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load contact history");
    } finally { setLoadingContactHistory(false); }
  }, [token]);

  const loadStaleStates = useCallback(async () => {
    setLoadingStaleStates(true);
    setError("");
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/first-contact-states/all`, { headers: authHeaders(token), cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `Stale lead state HTTP ${response.status}`);
      setStaleStates(data.items || []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load stale lead states");
    } finally { setLoadingStaleStates(false); }
  }, [token]);

  const loadFirstContactLeads = useCallback(async (offset = 0, refresh = false, silent = false) => {
    const key = currentQueueFilterKey.current;
    const previous = leadInFlight.current;
    let release!: () => void;
    leadInFlight.current = new Promise<void>((resolve) => { release = resolve; });
    await previous;
    if (key !== currentQueueFilterKey.current) { release(); return; }
    const request = ++leadRequest.current;
    if (!silent) setLoadingLeads(true);
    try {
      const params = new URLSearchParams({ category: leadTab, limit: "50", offset: String(offset), refresh: String(refresh) });
      if (repFilter) params.set("rep", repFilter);
      if (companyFilter) params.set("company", companyFilter);
      const data = await queueWindow(`${API_BASE}/api/unanswered-messages/first-contact-leads`, params, token, silent ? loadedSizes.current.leads : 50);
      if (request !== leadRequest.current || key !== currentQueueFilterKey.current) return;
      loadedSizes.current.leads = offset + data.items.length;
      setFirstContactLeads((current) => offset ? [...current, ...(data.items || [])] : (data.items || []));
      setFirstContactCounts(data.counts || { new: 0, overdue: 0 });
      setGlobalFirstContactCounts(data.global_counts || data.counts || { new: 0, overdue: 0 });
      setFirstContactHasMore(Boolean(data.has_more));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load leads awaiting first contact");
    } finally {
      if (request === leadRequest.current) setLoadingLeads(false);
      release();
    }
  }, [leadTab, token, repFilter, companyFilter]);


  const reloadFirstContacts = async () => {
    if (contactReloadRunning.current) return;
    contactReloadRunning.current = true;
    setReloadingContacts(true);
    let removed = 0;
    let failed = 0;
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/first-contact-reload`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error("Could not load pending contact entries");
      const { lead_ids: ids } = await response.json() as { lead_ids: string[] };
      for (let offset = 0; offset < ids.length; offset += 3) {
        await Promise.all(ids.slice(offset, offset + 3).map(async (id) => {
          try {
            const result = await fetch(`${API_BASE}/api/unanswered-messages/first-contact-reload/${encodeURIComponent(id)}`, { method: "POST", headers: authHeaders(token) });
            if (!result.ok) throw new Error("Verification failed");
            if ((await result.json()).removed) removed++;
          } catch { failed++; }
        }));
        setValidationNotice(`Checked ${Math.min(offset + 3, ids.length)} of ${ids.length} pending leads.`);
      }
      setValidationNotice(`Removed ${removed} contacted leads. ${failed ? `${failed} could not be verified and were kept.` : "Check complete."}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not check pending leads");
    } finally {
      await loadFirstContactLeads(0, false, true);
      setReloadingContacts(false);
      contactReloadRunning.current = false;
    }
  };

  const ignoreFirstContactLead = async (leadId: string) => {
    setIgnoringLead(leadId);
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/first-contact-leads/${encodeURIComponent(leadId)}`, {
        method: "DELETE", headers: authHeaders(token),
      });
      if (!response.ok) throw new Error("Could not ignore this lead");
      await loadFirstContactLeads(0, false, true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not ignore this lead");
    } finally { setIgnoringLead(null); }
  };

  const loadFollowups = useCallback(async (offset = 0, refresh = false, silent = false) => {
    const key = currentQueueFilterKey.current;
    const previous = followupInFlight.current;
    let release!: () => void;
    followupInFlight.current = new Promise<void>((resolve) => { release = resolve; });
    await previous;
    if (key !== currentQueueFilterKey.current) { release(); return; }
    const request = ++followupRequest.current;
    if (!silent) setLoadingFollowups(true);
    try {
      const params = new URLSearchParams({ category: followupTab, limit: "50", offset: String(offset) });
      params.set('date_from', followupFrom); params.set('date_to', followupTo); params.set('priority', followupPriority); params.set('sort', followupSort);
      if (refresh) params.set("refresh", "true");
      if (repFilter) params.set("rep", repFilter);
      if (companyFilter) params.set("company", companyFilter);
      const data = await queueWindow(`${API_BASE}/api/unanswered-messages/followup-calls`, params, token, silent ? loadedSizes.current.followups : 50);
      if (request !== followupRequest.current || key !== currentQueueFilterKey.current) return;
      loadedSizes.current.followups = offset + data.items.length;
      setFollowupLeads((current) => offset ? [...current, ...(data.items || [])] : (data.items || []));
      setFollowupCounts(data.counts || { all: 0, overdue: 0, due: 0 });
      setPriorityCounts(data.priority_counts || {});
      setFollowupFilterOptions(data.filter_options || { reps: [], companies: [] });
      setFollowupHasMore(Boolean(data.has_more));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load follow-up calls");
    } finally {
      if (request === followupRequest.current) setLoadingFollowups(false);
      release();
    }
  }, [followupTab, followupPriority, followupFrom, followupTo, followupSort, repFilter, companyFilter, token]);

  const downloadFollowups = async () => {
    if (exportingFollowups || validatingTab !== null) return;
    setExportingFollowups(true);
    try {
      const params = new URLSearchParams({ category: followupTab });
      params.set('date_from', followupFrom); params.set('date_to', followupTo); params.set('priority', followupPriority); params.set('sort', followupSort);
      if (repFilter) params.set("rep", repFilter);
      if (companyFilter) params.set("company", companyFilter);
      const preparation = await fetch(`${API_BASE}/api/unanswered-messages/followup-calls/export?${params}&prepare=true`, { headers: authHeaders(token), cache: "no-store" });
      if (!preparation.ok) throw new Error(`Could not prepare Excel report (HTTP ${preparation.status})`);
      const { missing_quote_lead_ids: missingIds } = await preparation.json() as { missing_quote_lead_ids: string[] };
      // Reuse the same full refresh as the lead's Refresh from SmartMoving button.
      // Separate requests keep a large export from running one long backend refresh.
      for (let start = 0; start < missingIds.length; start += 3) {
        await Promise.all(missingIds.slice(start, start + 3).map(async (leadId) => {
          const refreshed = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/refresh-smartmoving`, {
            method: "POST", headers: authHeaders(token),
          });
          if (!refreshed.ok) throw new Error(`SmartMoving refresh failed for lead ${leadId}. Excel was not downloaded; please retry.`);
        }));
      }
      const response = await fetch(`${API_BASE}/api/unanswered-messages/followup-calls/export?${params}`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error(`Excel download failed (HTTP ${response.status})`);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `follow-ups-${followupTab}-${new Date().toISOString().slice(0, 10)}.xlsx`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not download follow-ups");
    } finally { setExportingFollowups(false); }
  };

  const queueLoaders = useRef({ loadFirstContactLeads, loadFollowups, loadSummary, queueTab });
  queueLoaders.current = { loadFirstContactLeads, loadFollowups, loadSummary, queueTab };

  useEffect(() => {
    const scheduler = createQueueRefreshScheduler(async (firstContact, followups) => {
      await Promise.allSettled([
        queueLoaders.current.loadSummary(),
        firstContact && queueLoaders.current.queueTab === "leads" ? queueLoaders.current.loadFirstContactLeads(0, false, true) : Promise.resolve(),
        followups ? queueLoaders.current.loadFollowups(0, false, true) : Promise.resolve(),
      ]);
    });
    queueRefreshScheduler.current = scheduler;
    return () => scheduler.dispose();
  }, []);

  const scheduleQueueRefresh = useCallback((firstContact: boolean, followups: boolean) => {
    queueRefreshScheduler.current?.request(firstContact, followups);
  }, []);

  const tabLoads = useRef(new Map<QueueTab | "summary", { loader: () => Promise<unknown>; promise: Promise<unknown> }>());
  useEffect(() => {
    let cancelled = false;
    const loaders: Partial<Record<QueueTab | "summary", () => Promise<unknown>>> = {
      messages: loadMessages, calls: loadCalls, leads: loadFirstContactLeads, followups: loadFollowups, summary: loadSummary,
      ...(isRep ? {} : { "message-state": loadMessageStates, "missed-call-state": loadMissedCallStates, "stale-state": loadStaleStates, "contact-history": loadContactHistory }),
    };
    const ensureLoaded = (key: keyof typeof loaders) => {
      const loader = loaders[key]!;
      const existing = tabLoads.current.get(key);
      if (existing?.loader === loader) return existing.promise;
      const promise = Promise.resolve().then(() => loader());
      tabLoads.current.set(key, { loader, promise });
      return promise;
    };
    void (async () => {
      // Signatures load on their own, with the page.
      if (queueTab in loaders) await ensureLoaded(queueTab as keyof typeof loaders);
      if (cancelled) return;
      // Once the selected tab finishes, fetch the remaining data in parallel.
      const backgroundKeys = (Object.keys(loaders) as (keyof typeof loaders)[])
        .filter((key) => key !== queueTab && !(key === "messages" && tab === "ended"));
      await Promise.allSettled(backgroundKeys.map(ensureLoaded));
    })();
    return () => { cancelled = true; };
  }, [queueTab, tab, loadMessages, loadCalls, loadFirstContactLeads, loadFollowups,
      loadMessageStates, loadMissedCallStates, loadStaleStates, loadContactHistory, loadSummary, isRep]);

  useEffect(() => {
    const target = followupLoadSentinel.current;
    if (!target || queueTab !== "followups" || !followupHasMore || loadingFollowups) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void loadFollowups(followupLeads.length);
    }, { rootMargin: "240px 0px" });
    observer.observe(target);
    return () => observer.disconnect();
  }, [queueTab, followupHasMore, loadingFollowups, followupLeads.length, loadFollowups]);

  useEffect(() => {
    const target = leadLoadSentinel.current;
    if (!target || queueTab !== "leads" || !firstContactHasMore || loadingLeads) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void loadFirstContactLeads(firstContactLeads.length);
    }, { rootMargin: "240px 0px" });
    observer.observe(target);
    return () => observer.disconnect();
  }, [queueTab, firstContactHasMore, loadingLeads, firstContactLeads.length, loadFirstContactLeads]);

  const loadMoreMessages = useCallback(async () => {
    if (loading || loadingMoreMessages || !messageHasMore || !messageCursor) return;
    setLoadingMoreMessages(true);
    try {
      const params = new URLSearchParams({ ended: String(tab === "ended"), limit: "20", cursor: messageCursor });
      if (repFilter) params.set("rep", repFilter);
      if (companyFilter) params.set("company", companyFilter);
      if (platformFilter) params.set("platform", platformFilter);
      const response = await fetch(`${API_BASE}/api/unanswered-messages?${params.toString()}`, { headers: authHeaders(token) });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `Messages HTTP ${response.status}`);
      const incoming = (data.items || []) as MessageRow[];
      setItems((current) => {
        const existing = new Set(current.map((item) => `${item.channel}:${item.message_id}`));
        return [...current, ...incoming.filter((item) => !existing.has(`${item.channel}:${item.message_id}`))];
      });
      setMessageCursor(String(data.next_cursor || ""));
      setMessageHasMore(Boolean(data.has_more));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load more messages");
    } finally {
      setLoadingMoreMessages(false);
    }
  }, [loading, loadingMoreMessages, messageHasMore, messageCursor, tab, token, repFilter, companyFilter, platformFilter]);

  useEffect(() => {
    const target = messageLoadSentinel.current;
    if (!target || queueTab !== "messages") return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void loadMoreMessages();
    }, { rootMargin: "240px 0px" });
    observer.observe(target);
    return () => observer.disconnect();
  }, [queueTab, loadMoreMessages]);

  useEffect(() => {
    if (!numberMenu) return;
    const close = () => setNumberMenu(null);
    window.addEventListener("pointerdown", close);
    window.addEventListener("scroll", close, true);
    return () => { window.removeEventListener("pointerdown", close); window.removeEventListener("scroll", close, true); };
  }, [numberMenu]);

  const applyRealtimeEvent = useCallback((event: RealtimeEvent) => {
    if (event.type !== "message_state_changed") return;
    if (loadingRef.current) {
      pendingEvents.current.push(event);
      return;
    }
    const eventId = String(event.event_id || "");
    if (!eventId || processedEvents.current.has(eventId)) return;
    processedEvents.current.add(eventId);
    if (processedEvents.current.size > 500) {
      const oldest = processedEvents.current.values().next().value;
      if (oldest) processedEvents.current.delete(oldest);
    }

    const delta = (event.count_delta || {}) as { unanswered?: number; ended?: number };
    setCounts((current) => ({
      unanswered: Math.max(0, current.unanswered + Number(delta.unanswered || 0)),
      ended: Math.max(0, current.ended + Number(delta.ended || 0)),
    }));
    setGlobalCounts((current) => ({
      unanswered: Math.max(0, current.unanswered + Number(delta.unanswered || 0)),
      ended: Math.max(0, current.ended + Number(delta.ended || 0)),
    }));

    const removed = new Set((event.message_ids || event.removed_message_ids || []) as string[]);
    const row = event.row as MessageRow | undefined;
    setItems((current) => {
      let next = current.filter((item) => !removed.has(item.message_id));
      if (row) next = next.filter((item) => item.channel !== row.channel || item.message_id !== row.message_id);
      const belongsHere = row && ((tab === "unanswered" && (event.action === "upsert" || event.action === "reopened")) || (tab === "ended" && event.action === "ended"));
      if (belongsHere && row) next = [row, ...next].sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at));
      return next;
    });
  }, [tab]);

  const applyMissedCallEvent = useCallback((event: RealtimeEvent) => {
    if (event.type !== "missed_call_state_changed") return;
    if (loadingCallsRef.current) { pendingEvents.current.push(event); return; }
    const eventId = String(event.event_id || "");
    if (!eventId || processedEvents.current.has(eventId)) return;
    processedEvents.current.add(eventId);
    setMissedCallCount((current) => Math.max(0, current + Number(event.count_delta || 0)));
    setGlobalMissedCallCount((current) => Math.max(0, current + Number(event.count_delta || 0)));
    const removed = new Set((event.call_ids || []) as string[]);
    const row = event.row as MissedCallRow | undefined;
    setMissedCalls((current) => {
      let next = current.filter((item) => !removed.has(item.call_id));
      if (row) next = next.filter((item) => item.client_identifier !== row.client_identifier || item.company_identifier !== row.company_identifier);
      if (row && event.action === "upsert") next = [row, ...next].sort((a, b) => Date.parse(b.latest_missed_at) - Date.parse(a.latest_missed_at)).slice(0, 100);
      return next;
    });
  }, []);

  // Signatures from the last 30 days; loaded when the page opens and again live when one is added or removed.
  const [signatures, setSignatures] = useState<ActivityRow[]>([]);
  const [loadingSignatures, setLoadingSignatures] = useState(true);
  const [signaturesError, setSignaturesError] = useState("");
  const loadSignatures = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/api/customer-activity`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error("Could not load customer activity");
      setSignatures(((await response.json()).items || []) as ActivityRow[]);
      setSignaturesError("");
    } catch (reason) { setSignaturesError(reason instanceof Error ? reason.message : "Could not load customer activity"); }
    finally { setLoadingSignatures(false); }
  }, [token]);
  useEffect(() => { void loadSignatures(); }, [loadSignatures]);
  const signedToday = signatures.filter((row) => new Date(row.at).toDateString() === new Date().toDateString()).length;
  // The marked event comes into view once the list has it; a notice opened while here switches to it.
  const markedRow = useRef<HTMLTableRowElement>(null);
  useEffect(() => { if (markedActivity) setQueueTab("signatures"); }, [markedActivity]);
  useEffect(() => { markedRow.current?.scrollIntoView({ block: "center" }); }, [markedActivity, signatures]);

  // The Customer Page and Customer Chat cards: loaded when the page opens, then changed row by row as events arrive.
  const [customerPageRows, setCustomerPageRows] = useState<CustomerPageRow[]>([]);
  const [loadingCustomerPage, setLoadingCustomerPage] = useState(true);
  const [customerPageError, setCustomerPageError] = useState("");
  const [customerPageTab, setCustomerPageTab] = useState<CustomerPageTab>("all");
  const loadCustomerPage = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/api/unanswered-messages/customer-page`, { headers: authHeaders(token) });
      if (!response.ok) throw new Error(`Customer page HTTP ${response.status}`);
      setCustomerPageRows(((await response.json()).items || []) as CustomerPageRow[]);
      setCustomerPageError("");
    } catch (reason) { setCustomerPageError(reason instanceof Error ? reason.message : "Could not load customer page activity"); }
    finally { setLoadingCustomerPage(false); }
  }, [token]);
  useEffect(() => { void loadCustomerPage(); }, [loadCustomerPage]);
  // A notice opened while here switches to its card, on All, and the row comes into view once the list has it.
  const markedCustomerPageRow = useRef<HTMLTableRowElement>(null);
  useEffect(() => { if (markedQueue) { setQueueTab(markedQueue); setCustomerPageTab("all"); } }, [markedQueue, markedCustomerPage]);
  useEffect(() => { markedCustomerPageRow.current?.scrollIntoView({ block: "center" }); }, [markedCustomerPage, customerPageRows]);
  const applyCustomerPageEvent = useCallback((event: RealtimeEvent) => {
    if (event.type !== CUSTOMER_PAGE_EVENT) return;
    const removed = new Set((event.lead_ids || []) as string[]);
    const row = event.row as CustomerPageRow | null | undefined;
    setCustomerPageRows((current) => {
      const next = current.filter((item) => !removed.has(item.lead_id) && item.lead_id !== row?.lead_id);
      return row ? [row, ...next].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)) : next;
    });
  }, []);
  const ignoreCustomerPageRow = async (row: CustomerPageRow) => {
    setError("");
    const response = await fetch(`${API_BASE}/api/unanswered-messages/customer-page/${encodeURIComponent(row.lead_id)}`, { method: "DELETE", headers: authHeaders(token) });
    if (!response.ok) { setError(`HTTP ${response.status}`); return; }
    const result = await response.json();
    if (result.event) applyCustomerPageEvent(result.event as RealtimeEvent);
  };

  useRealtimeUpdates(token, (event) => {
    // Unanswered Emails: the count as the server now has it; an open Emails tab reads its list again.
    if (event.type === "email_state_changed") {
      setEmailCount(Number(event.unanswered) || 0);
      setEmailsRevision((value) => value + 1);
      return;
    }
    if (event.type === "customer_activity") {
      void loadSignatures();
      return;
    }
    if (event.type === "followup_tasks_changed") {
      tabLoads.current.delete("followups");
      scheduleQueueRefresh(false, true);
      return;
    }
    if (event.type === "first_contact_ignored") {
      tabLoads.current.delete("leads");
      if (contactReloadRunning.current) return;
      scheduleQueueRefresh(true, false);
      return;
    }
    if (event.type === "realtime_connected") {
      scheduleQueueRefresh(true, true);
      void loadCustomerPage();
      return;
    }
    if (event.type === "sales_work_queue_batch") {
      ((event.events || []) as RealtimeEvent[]).forEach((item) => {
        if (item.type === "followup_tasks_changed") {
          tabLoads.current.delete("followups");
          scheduleQueueRefresh(false, true);
        }
        if (item.type === "first_contact_ignored") {
          tabLoads.current.delete("leads");
          if (!contactReloadRunning.current) scheduleQueueRefresh(true, false);
        }
        applyRealtimeEvent(item);
        applyMissedCallEvent(item);
        applyCustomerPageEvent(item);
      });
      return;
    }
    applyRealtimeEvent(event);
    applyMissedCallEvent(event);
    applyCustomerPageEvent(event);
  });

  useEffect(() => {
    if (pendingEvents.current.length === 0) return;
    const queued = pendingEvents.current.splice(0);
    queued.forEach((event) => {
      applyRealtimeEvent(event);
      applyMissedCallEvent(event);
    });
  }, [loading, loadingCalls, applyRealtimeEvent, applyMissedCallEvent]);

  const setEnded = async (row: MessageRow, ended: boolean) => {
    const response = await fetch(`${API_BASE}/api/unanswered-messages/end`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders(token) },
      body: JSON.stringify({ channel: row.channel, message_id: row.message_id, ended }),
    });
    if (!response.ok) { setError(`HTTP ${response.status}`); return; }
    const result = await response.json();
    if (result.event) applyRealtimeEvent(result.event as RealtimeEvent);
  };

  const ignoreMissedCall = async (row: MissedCallRow) => {
    setError("");
    const response = await fetch(`${API_BASE}/api/unanswered-messages/missed-calls`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json", ...authHeaders(token) },
      body: JSON.stringify({ client_identifier: row.client_identifier, company_identifier: row.company_identifier }),
    });
    if (!response.ok) { setError(`HTTP ${response.status}`); return; }
    const result = await response.json();
    if (result.event) applyMissedCallEvent(result.event as RealtimeEvent);
  };

  const ignoreNumber = async (number: string, direction: "from" | "to" | "both") => {
    setError("");
    setNumberMenu(null);
    const response = await fetch(`${API_BASE}/api/unanswered-messages/ignored-call-numbers`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders(token) },
      body: JSON.stringify({ number, direction }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) { setError(result.detail || `HTTP ${response.status}`); return; }
    ((result.events || []) as RealtimeEvent[]).forEach((event) => {
      applyMissedCallEvent(event);
      applyRealtimeEvent(event);
    });
  };

  const headers = ["Client", "Platform", "Message", "Rep", "Company", "Sent To", "Message Time", "Action"];
  const cell = { padding: "13px 16px", borderBottom: "1px solid #e2e8f0", color: "#334155" } as const;
  const overdueNote = { color: "#b91c1c", fontSize: 12, marginTop: 3 } as const;
  const filterOptions = useMemo(() => {
    const rows = queueTab === "messages" ? items : queueTab === "calls" ? missedCalls : queueTab === "leads" ? firstContactLeads : queueTab === "followups" ? followupLeads : queueTab === "customer-page" || queueTab === "customer-chat" ? customerPageRows : [];
    return {
      reps: [...new Set(["Unassigned", ...directoryReps, ...followupFilterOptions.reps, ...rows.map((row) => row.rep).filter(Boolean), repFilter].filter(Boolean))].sort(),
      companies: [...new Set([...directoryCompanies, ...followupFilterOptions.companies, ...rows.map((row) => row.company).filter(Boolean), companyFilter].filter(Boolean))].sort(),
      platforms: queueTab === "messages" ? ["instagram", "messenger", "sms"] : queueTab === "calls" ? ["calls"] : [],
    };
  }, [queueTab, items, missedCalls, firstContactLeads, followupLeads, followupFilterOptions, directoryReps, directoryCompanies, repFilter, companyFilter, customerPageRows]);
  const filteredItems = useMemo(() => items.filter((row) =>
    (!repFilter || repOf(row) === repFilter) &&
    (!companyFilter || row.company === companyFilter) &&
    (!platformFilter || row.channel === platformFilter)
  ), [items, repFilter, companyFilter, platformFilter]);
  const filteredMessageCount = counts[tab];
  const filteredMissedCalls = useMemo(() => missedCalls.filter((row) =>
    (!repFilter || repOf(row) === repFilter) &&
    (!companyFilter || row.company === companyFilter) &&
    (!platformFilter || platformFilter === "calls")
  ), [missedCalls, repFilter, companyFilter, platformFilter]);
  const filteredCustomerPageRows = useMemo(() => customerPageRows.filter((row) =>
    (!repFilter || repOf(row) === repFilter) && (!companyFilter || row.company === companyFilter)
  ), [customerPageRows, repFilter, companyFilter]);
  // All rows for the cards, and those matching the filters for the tabs.
  const customerPageCounts = useMemo(() => countByState(customerPageRows), [customerPageRows]);
  const filteredCustomerPageCounts = useMemo(() => countByState(filteredCustomerPageRows), [filteredCustomerPageRows]);
  const filteredFirstContactLeads = useMemo(() => firstContactLeads.filter((row) =>
    (!repFilter || repOf(row) === repFilter) &&
    (!companyFilter || row.company === companyFilter)
  ), [firstContactLeads, repFilter, companyFilter]);
  const filteredFollowupLeads = useMemo(() => followupLeads.filter((row) =>
    (!repFilter || repOf(row) === repFilter) &&
    (!companyFilter || row.company === companyFilter)
  ), [followupLeads, repFilter, companyFilter]);

  const validateCurrentTab = async (crmOnly = false) => {
    if (validatingTab !== null || exportingFollowups) return;
    const rows = queueTab === "messages"
      ? filteredItems
      : queueTab === "calls"
        ? filteredMissedCalls
        : queueTab === "leads"
          ? filteredFirstContactLeads
          : filteredFollowupLeads;
    const leadIds = [...new Set(rows.map((row) => row.lead_id).filter(Boolean))];
    setValidatingTab(queueTab);
    setValidationNotice("");
    setError("");
    try {
      if (queueTab === "followups") {
        // Collect the filtered set before refreshing changes queue eligibility.
        const matchingIds = new Set<string>();
        let offset = 0;
        setValidationNotice("Loading filtered leads...");
        while (true) {
          const params = new URLSearchParams({ category: followupTab, limit: "100", offset: String(offset) });
      params.set('date_from', followupFrom); params.set('date_to', followupTo); params.set('priority', followupPriority);
          if (repFilter) params.set("rep", repFilter);
          if (companyFilter) params.set("company", companyFilter);
          const response = await fetch(`${API_BASE}/api/unanswered-messages/followup-calls?${params}`, { headers: authHeaders(token) });
          const data = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(data.detail || "Could not load filtered leads");
          const items = data.items as FollowupLead[];
          if (!Array.isArray(items) || (data.has_more && items.length === 0)) throw new Error("Could not load the complete filtered list");
          items.forEach((row) => { if (row.lead_id) matchingIds.add(row.lead_id); });
          if (!data.has_more) break;
          offset += items.length;
        }
        const refreshIds = [...matchingIds];
        let refreshed = 0;
        let removed = 0;
        let skipped = 0;
        let failed = 0;
        for (let index = 0; index < refreshIds.length; index += 30) {
          const batchStarted = Date.now();
          await Promise.all(refreshIds.slice(index, index + 30).map(async (leadId) => {
            try {
              const endpoint = crmOnly
                ? `${API_BASE}/api/unanswered-messages/followup-calls/${encodeURIComponent(leadId)}/refresh`
                : `${API_BASE}/api/leads/${encodeURIComponent(leadId)}/refresh-smartmoving`;
              const response = await fetch(endpoint, {
                method: "POST", headers: authHeaders(token),
              });
              const data = await response.json().catch(() => ({}));
              if (!response.ok) {
                if (response.status === 400 && data.detail === "Lead does not have a smartmoving_id") skipped++;
                else failed++;
              } else if (data.deleted_lead_id) removed++;
              else refreshed++;
            } catch { failed++; }
          }));
          setValidationNotice(`Refreshing ${crmOnly ? "saved CRM activity" : "SmartMoving"}: ${Math.min(index + 30, refreshIds.length)} of ${refreshIds.length} leads.`);
          if (index + 30 < refreshIds.length) {
            await new Promise((resolve) => window.setTimeout(resolve, Math.max(0, 1000 - (Date.now() - batchStarted))));
          }
        }
        await loadFollowups(0, true);
        setValidationNotice(crmOnly ? `Rechecked saved calls and messages for ${refreshed} leads. Follow-up tasks now use the current cutoff.` : `Refreshed ${refreshed} leads, including available quote numbers; removed ${removed} stale leads${skipped ? `; skipped ${skipped} without a SmartMoving ID` : ""}.`);
        if (failed) setError(`${failed} ${crmOnly ? "CRM" : "SmartMoving"} refreshes failed. Please retry.`);
        return;
      }
      let checked = 0;
      let removed = 0;
      let skipped = 0;
      const failures: string[] = [];
      for (let index = 0; index < leadIds.length; index += 100) {
        const response = await fetch(`${API_BASE}/api/leads/validate-smartmoving`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...authHeaders(token) },
          body: JSON.stringify({ lead_ids: leadIds.slice(index, index + 100) }),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || `SmartMoving validation HTTP ${response.status}`);
        checked += Number(data.checked || 0);
        removed += Array.isArray(data.removed_lead_ids) ? data.removed_lead_ids.length : 0;
        skipped += Array.isArray(data.skipped) ? data.skipped.length : 0;
        if (Array.isArray(data.errors)) failures.push(...data.errors.map((item: { error?: string }) => item.error || "Check failed"));
      }
      if (queueTab === "messages" || queueTab === "calls") await load();
      else if (queueTab === "leads") await loadFirstContactLeads(0, true);
      else await loadFollowups(0, true);
      setValidationNotice(`Checked ${checked} lead${checked === 1 ? "" : "s"}; removed ${removed} stale lead${removed === 1 ? "" : "s"}${skipped ? `; skipped ${skipped} without a SmartMoving ID` : ""}.`);
      if (failures.length) setError(`${failures.length} SmartMoving check${failures.length === 1 ? "" : "s"} failed. Those leads were not removed.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not validate leads with SmartMoving");
    } finally {
      setValidatingTab(null);
    }
  };

  const queueCards: Record<QueueCard, { label: string; count: React.ReactNode; description: string; active: boolean; open: () => void }> = {
    "messages": { label: "Unanswered Messages", count: globalCounts.unanswered, description: "Client messages waiting for a response", active: queueTab === "messages", open: () => setQueueTab("messages") },
    "emails": { label: "Unanswered Emails", count: emailCount, description: "Customer emails waiting for a reply", active: queueTab === "emails", open: () => setQueueTab("emails") },
    "calls": { label: "Missed Calls", count: globalMissedCallCount, description: "Missed calls without a later contact attempt", active: queueTab === "calls", open: () => setQueueTab("calls") },
    "customer-page": { label: "Customer Page", count: loadingCustomerPage ? "Loading..." : customerPageCounts.opened + customerPageCounts.code_requested + customerPageCounts.verified, description: "Customers who opened their page", active: queueTab === "customer-page", open: () => setQueueTab("customer-page") },
    "customer-chat": { label: "Customer Chat", count: loadingCustomerPage ? "Loading..." : customerPageCounts.chat, description: "Customers who started the chat on their page", active: queueTab === "customer-chat", open: () => setQueueTab("customer-chat") },
    "leads": { label: "Leads Awaiting First Contact", count: queueStatus?.ready || queueStatus?.enabled === false ? globalFirstContactCounts.new + globalFirstContactCounts.overdue : "Loading...", description: "New leads with no call attempt", active: queueTab === "leads", open: () => setQueueTab("leads") },
    "followups": { label: "Follow-ups", count: loadingFollowups && !followupLeads.length ? "Loading..." : priorityCounts.all || 0, description: "Tasks scheduled across all priorities", active: queueTab === "followups", open: () => setQueueTab("followups") },
    "signatures": { label: "Customer Activity", count: loadingSignatures ? "Loading..." : signedToday, description: "Actions on customer pages today", active: queueTab === "signatures", open: () => setQueueTab("signatures") },
    "message-state": { label: "Message State Table", count: messageStates.length, description: "Raw CRM message state rows", active: queueTab === "message-state", open: () => setQueueTab("message-state") },
    "missed-call-state": { label: "Missed Call State Table", count: missedCallStates.length, description: "Raw CRM missed-call state rows", active: queueTab === "missed-call-state", open: () => setQueueTab("missed-call-state") },
    "first-contact-state": { label: "First Contact State", count: staleStates.length, description: "Stale leads and first contact history", active: queueTab === "stale-state" || queueTab === "contact-history", open: () => setQueueTab(queueTab === "contact-history" ? "contact-history" : "stale-state") },
  };

  const validationButton = (
    <button className="slds-button"
      type="button"
      onClick={() => void validateCurrentTab()}
      disabled={validatingTab !== null || exportingFollowups}
      title="Check this tab's linked leads against SmartMoving"
      style={{ border: "1px solid #0176d3", borderRadius: 4, background: "#fff", color: "#0b5cab", padding: "7px 12px", fontWeight: 700, cursor: validatingTab ? "wait" : "pointer" }}
    >
      {validatingTab === queueTab ? "Checking SmartMoving…" : "Refresh from SmartMoving"}
    </button>
  );

  useEffect(() => {
    setPlatformFilter("");
  }, [queueTab]);

  return (
    <main style={{ padding: 24, width: "100%", maxWidth: 1280, margin: "0 auto", boxSizing: "border-box" }}>
      <h1 style={{ margin: 0, color: "#032d60", fontSize: 24 }}>Sales Work Queue</h1>
      <p style={{ margin: "6px 0 20px", color: "#64748b" }}>Sales items that need attention.</p>
      {error ? <p style={{ color: "#b91c1c" }}>{error}</p> : null}
      {validationNotice ? <p style={{ color: "#2e844a" }}>{validationNotice}</p> : null}
      {numberMenu ? <div onPointerDown={(event) => event.stopPropagation()} style={{ position: "fixed", zIndex: 1000, left: Math.min(numberMenu.x, window.innerWidth - 220), top: Math.min(numberMenu.y, window.innerHeight - 175), minWidth: 210, padding: 5, border: "1px solid #cbd5e1", borderRadius: 6, background: "#fff", boxShadow: "0 6px 18px rgba(15,23,42,.2)" }}>
        {numberMenu.connectTarget ? <button className="slds-button" type="button" onClick={() => { setConnectTarget(numberMenu.connectTarget || null); setNumberMenu(null); }} style={{ width: "100%", border: 0, borderRadius: 4, background: "transparent", color: "#0b5cab", padding: "9px 11px", textAlign: "left", fontWeight: 600, cursor: "pointer" }}>Connect to a lead</button> : null}
        {!numberMenu.connectTarget || numberMenu.connectTarget.channel === "sms" || numberMenu.connectTarget.channel === "phone" ? <>
          <button className="slds-button" type="button" onClick={() => void ignoreNumber(numberMenu.number, "from")} style={{ width: "100%", border: 0, borderRadius: 4, background: "transparent", color: "#b91c1c", padding: "9px 11px", textAlign: "left", fontWeight: 600, cursor: "pointer" }}>Ignore from this number</button>
          <button className="slds-button" type="button" onClick={() => void ignoreNumber(numberMenu.number, "to")} style={{ width: "100%", border: 0, borderRadius: 4, background: "transparent", color: "#b91c1c", padding: "9px 11px", textAlign: "left", fontWeight: 600, cursor: "pointer" }}>Ignore to this number</button>
          <button className="slds-button" type="button" onClick={() => void ignoreNumber(numberMenu.number, "both")} style={{ width: "100%", border: 0, borderRadius: 4, background: "transparent", color: "#b91c1c", padding: "9px 11px", textAlign: "left", fontWeight: 600, cursor: "pointer" }}>Ignore both directions</button>
        </> : null}
      </div> : null}
      {connectTarget ? <ConnectCommunicationLeadModal target={connectTarget} token={token} onClose={() => setConnectTarget(null)} onConnected={(lead) => { setItems((current) => current.map((row) => row.channel === connectTarget.channel && row.client_identifier === connectTarget.clientIdentifier && row.company_identifier === connectTarget.companyIdentifier ? { ...row, lead_id: lead.id, client: lead.name, company: lead.company, rep: lead.rep || "Unassigned" } : row)); setMissedCalls((current) => current.map((row) => ["calls", "call", "phone"].includes(connectTarget.channel) && row.client_identifier === connectTarget.clientIdentifier && row.company_identifier === connectTarget.companyIdentifier ? { ...row, lead_id: lead.id, client: lead.name, company: lead.company, rep: lead.rep || "Unassigned" } : row)); setConnectTarget(null); }} /> : null}

      <nav aria-label="Sales work queue categories" style={{ display: "flex", flexWrap: "nowrap", gap: 12, overflowX: "auto", paddingBottom: 12, marginBottom: 6 }}>
        {cardOrder.filter((key) => !isRep || !ADMIN_CARDS.includes(key)).map((key) => {
          const card = queueCards[key];
          return <button key={key} className="slds-button" type="button" draggable title="Drag to move this card"
            onClick={card.open}
            onDragStart={(event) => { event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", key); setDraggedCard(key); }}
            onDragOver={(event) => { if (!draggedCard) return; event.preventDefault(); moveCard(draggedCard, key); }}
            onDrop={(event) => event.preventDefault()}
            onDragEnd={() => { setDraggedCard(null); saveCardOrder(); }}
            style={{ ...queueCard, ...(card.active ? activeQueueCard : {}), ...(draggedCard === key ? { opacity: 0.5 } : {}) }}>
            <span style={queueCardLabel}>{card.label}</span>
            <strong style={queueCardCount}>{card.count}</strong>
            <span style={queueCardDescription}>{card.description}</span>
          </button>;
        })}
      </nav>

      {queueTab === "stale-state" || queueTab === "contact-history" ? <div style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <nav aria-label="First contact state views" style={{ display: "flex", gap: 8, padding: "12px 18px 0", borderBottom: "1px solid #d8dde6" }}>
          {(["stale-state", "contact-history"] as const).map(tab => <button key={tab} type="button" className="slds-button" aria-current={queueTab === tab ? "page" : undefined} onClick={() => setQueueTab(tab)} style={{ padding: "12px 14px", border: 0, borderBottom: queueTab === tab ? "3px solid #0176d3" : "3px solid transparent", borderRadius: 0, background: "transparent", color: "#032d60", fontWeight: queueTab === tab ? 700 : 400 }}>
            {tab === "stale-state" ? `Stale Lead State Table (${staleStates.length})` : `First Contact History (${contactHistory.length})`}
          </button>)}
        </nav>
      {queueTab === "contact-history" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: 18 }}>
          <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>First Contact History ({contactHistory.length})</h2>
          <button type="button" className="slds-button" disabled={loadingContactHistory} onClick={() => void loadContactHistory()}>{loadingContactHistory ? "Loading..." : "Reload"}</button>
        </div>
        <div style={{ overflowX: "auto" }}><table style={{ width: "100%", borderCollapse: "collapse" }}>
          <thead><tr>{smartMovingHeader}{["Client", "Phone", "Outcome", "Contact time", "Recorded", "Channel", "Sender", "Direction", "Destination", "Call / Message ID", "Message", "Source", "Lead ID"].map(label => <th key={label} style={{ padding: 14, textAlign: "left", background: "#f8fafc" }}>{label}</th>)}</tr></thead>
          <tbody>{contactHistory.map(row => <tr key={row.lead_id}><SmartMovingCell row={row} />
            {[row.client, row.phone, row.outcome, new Date(row.contacted_at).toLocaleString(), row.recorded_at ? new Date(row.recorded_at).toLocaleString() : "Not recorded", row.evidence.channel, row.evidence.sender, row.evidence.direction, row.evidence.destination, row.evidence.record_id, row.evidence.message, row.evidence.source, row.lead_id].map((value, index) => <td key={index} style={{ padding: 14, borderTop: "1px solid #d8dde6", minWidth: index === 10 ? 240 : undefined, whiteSpace: "pre-wrap" }}>{index === 0 && row.lead_id ? <Link to={`/leads/${row.lead_id}`} target="_blank" rel="noopener noreferrer" state={{ backTo: "/sales-work-queue", backLabel: "Back to Sales Work Queue" }} style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.client || row.lead_id}</Link> : value || ""}</td>)}
          </tr>)}{!loadingContactHistory && !contactHistory.length ? <tr><td colSpan={14} style={{ padding: 32, textAlign: "center" }}>No contact history recorded.</td></tr> : null}</tbody>
        </table></div>
      </section> : null}

      {queueTab === "stale-state" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: 18 }}>
          <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Stale Lead State Table ({staleStates.length})</h2>
          <button type="button" className="slds-button" disabled={loadingStaleStates} onClick={() => void loadStaleStates()}>{loadingStaleStates ? "Loading..." : "Reload"}</button>
        </div>
        <div style={{ overflowX: "auto" }}><table style={{ width: "100%", borderCollapse: "collapse" }}>
          <thead><tr>{smartMovingHeader}{["Client", "Phone", "Lead ID", "Waiting Since"].map(label => <th key={label} style={{ padding: 14, textAlign: "left", background: "#f8fafc" }}>{label}</th>)}</tr></thead>
          <tbody>{staleStates.map(row => <tr key={row.lead_id}><SmartMovingCell row={row} />
            {[row.client, row.phone, row.lead_id, new Date(row.waiting_since).toLocaleString()].map((value, index) => <td key={index} style={{ padding: 14, borderTop: "1px solid #d8dde6" }}>{value}</td>)}
          </tr>)}{!loadingStaleStates && !staleStates.length ? <tr><td colSpan={5} style={{ padding: 32, textAlign: "center" }}>No saved stale lead rows.</td></tr> : null}</tbody>
        </table></div>
      </section> : null}

      </div> : null}

      {queueTab !== "message-state" && queueTab !== "missed-call-state" && queueTab !== "stale-state" && queueTab !== "contact-history" ? <div style={{ display: "flex", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
        {!isRep ? <select aria-label="Filter work queue by rep" value={repFilter} onChange={(event) => setRepFilter(event.target.value)} style={filterSelect}><option value="">All reps</option>{filterOptions.reps.map((value) => <option key={value} value={value}>{value}</option>)}</select> : null}
        <select aria-label="Filter work queue by company" value={companyFilter} onChange={(event) => setCompanyFilter(event.target.value)} style={filterSelect}><option value="">All companies</option>{filterOptions.companies.map((value) => <option key={value} value={value}>{value}</option>)}</select>
        {queueTab !== "leads" && queueTab !== "customer-page" && queueTab !== "customer-chat" ? <select aria-label="Filter work queue by platform" value={platformFilter} onChange={(event) => setPlatformFilter(event.target.value)} style={filterSelect}><option value="">All platforms</option>{filterOptions.platforms.map((value) => <option key={value} value={value}>{value === "calls" ? "Calls" : value === "sms" ? "SMS" : value.charAt(0).toUpperCase() + value.slice(1)}</option>)}</select> : null}
        {queueTab === 'followups' && <FollowupFilters datesOnly counts={priorityCounts} loading={loadingFollowups} priority={followupPriority} from={followupFrom} to={followupTo} onPriority={setFollowupPriority} onDates={(from, to) => { setFollowupFrom(from); setFollowupTo(to); }} />}
      </div> : null}

      {queueTab === "signatures" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ padding: "16px 18px" }}>
          <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Customer Activity ({signatures.length})</h2>
          <p style={{ margin: "4px 0 0", color: "#64748b", fontSize: 13 }}>Actions on customer pages in the last 30 days, newest first. New ones appear here as they happen.</p>
        </div>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", minWidth: 800, borderCollapse: "collapse" }}>
            <thead><tr style={{ background: "#f8fafc", borderTop: "1px solid #d8dde6", borderBottom: "1px solid #d8dde6" }}>
              {["When", "Client", "Job", "Company", "Action", "By"].map((header) => <th key={header} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase" }}>{header}</th>)}
            </tr></thead>
            <tbody>
              {loadingSignatures && signatures.length === 0 ? <tr><td colSpan={6} style={{ padding: 32, textAlign: "center" }}>Loading customer activity…</td></tr> : null}
              {signaturesError ? <tr><td colSpan={6} style={{ padding: 32, color: "#ba0517", textAlign: "center" }}>{signaturesError}</td></tr> : null}
              {!loadingSignatures && !signaturesError && signatures.length === 0 ? <tr><td colSpan={6} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>No customer activity in the last 30 days.</td></tr> : null}
              {signatures.map((row) => <tr key={row.id} ref={row.id === markedActivity ? markedRow : undefined} className={row.id === markedActivity ? "queue-activity-marked" : undefined} aria-current={row.id === markedActivity ? "true" : undefined}>
                <td style={{ ...cell, whiteSpace: "nowrap" }}>{new Date(row.at).toLocaleString()}</td>
                <td style={cell}><a href={`/leads/${encodeURIComponent(row.lead_id)}?job_id=${encodeURIComponent(row.job_id)}`} style={{ color: "#0b5cab", fontWeight: 700 }}>{row.client || "Unnamed lead"}</a></td>
                <td style={{ ...cell, whiteSpace: "nowrap" }}>{row.job_number}</td>
                <td style={cell}>{row.company || "—"}</td>
                <td style={cell}>{activityLabel(row)}</td>
                <td style={cell}>{activityActor(row) || "—"}</td>
              </tr>)}
            </tbody>
          </table>
        </div>
      </section> : null}

      {queueTab === "customer-page" || queueTab === "customer-chat" ? (() => {
        const chat = queueTab === "customer-chat";
        const rows = filteredCustomerPageRows.filter((row) => chat ? row.state === "chat" : row.state !== "chat" && (customerPageTab === "all" || row.state === customerPageTab));
        const columns = ["Client", "Phone", "Rep", "Company", "Job", ...(chat ? [] : ["State"]), chat ? "Chat Started" : "When", "Action"];
        return <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
          <div style={{ padding: "16px 18px" }}>
            <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>{chat ? `Customer Chat (${filteredCustomerPageCounts.chat})` : `Customer Page (${filteredCustomerPageCounts.opened + filteredCustomerPageCounts.code_requested + filteredCustomerPageCounts.verified})`}</h2>
            <p style={{ margin: "4px 0 0", color: "#64748b", fontSize: 13 }}>{chat ? "Customers who started the chat on their customer page." : "Customers who opened their customer page, asked for a code, or verified."} A text or call to the customer, or Ignore, clears the row.</p>
          </div>
          {!chat ? <nav aria-label="Customer page views" style={{ display: "flex", gap: 8, padding: "0 18px", borderBottom: "1px solid #d8dde6" }}>
            {(["all", "opened", "code_requested", "verified"] as const).map((view) => <button key={view} type="button" className="slds-button" aria-current={customerPageTab === view ? "page" : undefined} onClick={() => setCustomerPageTab(view)} style={{ padding: "12px 14px", border: 0, borderBottom: customerPageTab === view ? "3px solid #0176d3" : "3px solid transparent", borderRadius: 0, background: "transparent", color: "#032d60", fontWeight: customerPageTab === view ? 700 : 400 }}>
              {view === "all" ? `All (${filteredCustomerPageCounts.opened + filteredCustomerPageCounts.code_requested + filteredCustomerPageCounts.verified})` : view === "opened" ? `Opened, not verified (${filteredCustomerPageCounts.opened})` : view === "code_requested" ? `Code requested (${filteredCustomerPageCounts.code_requested})` : `Verified (${filteredCustomerPageCounts.verified})`}
            </button>)}
          </nav> : null}
          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", minWidth: 900, borderCollapse: "collapse" }}>
              <thead><tr style={{ background: "#f8fafc", borderTop: "1px solid #d8dde6", borderBottom: "1px solid #d8dde6" }}>{smartMovingHeader}
                {columns.map((header) => <th key={header} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase" }}>{header}</th>)}
              </tr></thead>
              <tbody>
                {loadingCustomerPage && customerPageRows.length === 0 ? <tr><td colSpan={columns.length + 1} style={{ padding: 32, textAlign: "center" }}>Loading…</td></tr> : null}
                {customerPageError ? <tr><td colSpan={columns.length + 1} style={{ padding: 32, color: "#ba0517", textAlign: "center" }}>{customerPageError}</td></tr> : null}
                {!loadingCustomerPage && !customerPageError && rows.length === 0 ? <tr><td colSpan={columns.length + 1} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>{chat ? "No customer chats waiting." : "No customer page visits waiting."}</td></tr> : null}
                {rows.map((row) => <tr key={row.lead_id} ref={row.lead_id === markedCustomerPage ? markedCustomerPageRow : undefined} className={row.lead_id === markedCustomerPage ? "queue-activity-marked" : undefined} aria-current={row.lead_id === markedCustomerPage ? "true" : undefined}><SmartMovingCell row={row} />
                  <td style={cell}><Link to={`/leads/${row.lead_id}?job_id=${encodeURIComponent(row.job_id)}`} target="_blank" rel="noopener noreferrer" state={{ backTo: "/sales-work-queue", backLabel: "Back to Sales Work Queue" }} style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.client || "Unnamed lead"}</Link></td>
                  <td style={{ ...cell, whiteSpace: "nowrap" }}>{row.phone ? displayPhone(row.phone) : "—"}</td>
                  <td style={cell}>{row.rep}</td>
                  <td style={cell}>{row.company || "—"}</td>
                  <td style={{ ...cell, whiteSpace: "nowrap" }}>{row.job_number}</td>
                  {chat ? null : <td style={cell}>{customerPageStateLabel(row)}</td>}
                  <td style={{ ...cell, whiteSpace: "nowrap" }}>{new Date(row.at).toLocaleString()}</td>
                  <td style={cell}><button className="slds-button" type="button" onClick={() => void ignoreCustomerPageRow(row)} style={{ border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff", color: "#475569", padding: "6px 11px", fontWeight: 600, cursor: "pointer" }}>Ignore</button></td>
                </tr>)}
              </tbody>
            </table>
          </div>
        </section>;
      })() : null}

      {queueTab === "message-state" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ padding: "16px 18px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Message State Table ({messageStates.length})</h2>
          <button className="slds-button" type="button" onClick={() => void cleanMessageStates()} disabled={loadingMessageStates || cleanupProgress !== null} style={{ border: "1px solid #0176d3", borderRadius: 4, background: "#fff", color: "#0b5cab", padding: "7px 12px", fontWeight: 700, cursor: loadingMessageStates || cleanupProgress ? "wait" : "pointer" }}>{cleanupProgress ? `Checking ${cleanupProgress.checked}/${cleanupProgress.total}` : loadingMessageStates ? "Loading…" : "Reload"}</button>
        </div>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", minWidth: 900, borderCollapse: "collapse" }}>
            <thead><tr style={{ background: "#f8fafc", borderTop: "1px solid #d8dde6", borderBottom: "1px solid #d8dde6" }}>{smartMovingHeader}
              {['Channel', 'Message ID', 'Lead ID', 'Client Identifier', 'Company Identifier', 'Direction', 'Ended', 'Occurred At'].map((header) => <th key={header} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase" }}>{header}</th>)}
            </tr></thead>
            <tbody>
              {loadingMessageStates && messageStates.length === 0 ? <tr><td colSpan={9} style={{ padding: 32, textAlign: "center" }}>Loading message state table…</td></tr> : null}
              {!loadingMessageStates && messageStates.length === 0 ? <tr><td colSpan={9} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>The message state table is empty.</td></tr> : null}
              {messageStates.map((row) => <tr key={`${row.channel}:${row.message_id}`}><SmartMovingCell row={row} />
                <td style={cell}>{row.channel}</td>
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.message_id}</td>
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.lead_id || "—"}</td>
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.client_identifier}</td>
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.company_identifier}</td>
                <td style={cell}>{row.direction}</td>
                <td style={cell}>{row.conversation_ended ? "Yes" : "No"}</td>
                <td style={cell}>{new Date(row.occurred_at).toLocaleString()}</td>
              </tr>)}
            </tbody>
          </table>
        </div>
      </section> : null}

      {queueTab === "missed-call-state" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ padding: "16px 18px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Missed Call State Table ({missedCallStates.length})</h2>
          <button className="slds-button" type="button" onClick={() => void loadMissedCallStates()} disabled={loadingMissedCallStates} style={{ border: "1px solid #0176d3", borderRadius: 4, background: "#fff", color: "#0b5cab", padding: "7px 12px", fontWeight: 700, cursor: loadingMissedCallStates ? "wait" : "pointer" }}>{loadingMissedCallStates ? "Loading…" : "Reload"}</button>
        </div>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", minWidth: 1080, borderCollapse: "collapse" }}>
            <thead><tr style={{ background: "#f8fafc", borderTop: "1px solid #d8dde6", borderBottom: "1px solid #d8dde6" }}>{smartMovingHeader}
              {['Client Identifier', 'Company Identifier', 'Call ID', 'Lead ID', 'Missed Count', 'First Missed At', 'Latest Missed At'].map((header) => <th key={header} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase" }}>{header}</th>)}
            </tr></thead>
            <tbody>
              {loadingMissedCallStates && missedCallStates.length === 0 ? <tr><td colSpan={8} style={{ padding: 32, textAlign: "center" }}>Loading missed-call state table…</td></tr> : null}
              {!loadingMissedCallStates && missedCallStates.length === 0 ? <tr><td colSpan={8} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>The missed-call state table is empty.</td></tr> : null}
              {missedCallStates.map((row) => <tr key={`${row.client_identifier}:${row.company_identifier}`}><SmartMovingCell row={row} />
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.client_identifier}</td>
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.company_identifier}</td>
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.call_id}</td>
                <td style={{ ...cell, overflowWrap: "anywhere" }}>{row.lead_id || "—"}</td>
                <td style={cell}>{row.missed_count}</td>
                <td style={cell}>{new Date(row.first_missed_at).toLocaleString()}</td>
                <td style={cell}>{new Date(row.latest_missed_at).toLocaleString()}</td>
              </tr>)}
            </tbody>
          </table>
        </div>
      </section> : null}

      {queueTab === "emails" && token ? <UnansweredEmails token={token} revision={emailsRevision} marked={searchParams.get("email") || ""} onCountChange={setEmailCount} /> : null}

      {queueTab === "messages" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ padding: "16px 18px 0" }}>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center" }}><h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Unanswered Messages ({tab === "unanswered" ? filteredMessageCount : counts.unanswered})</h2>{validationButton}</div>
          <div style={{ display: "flex", gap: 8, borderBottom: "1px solid #d8dde6", marginTop: 8 }}>
            {([ ["unanswered", "Unanswered Messages", counts.unanswered], ["ended", "Ended Chats", counts.ended] ] as const).map(([key, label, count]) => (
              <button className="slds-button" key={key} type="button" onClick={() => setTab(key)} style={{ border: 0, borderBottom: tab === key ? "3px solid #0b5cab" : "3px solid transparent", background: "transparent", color: tab === key ? "#032d60" : "#475569", padding: "10px 14px", fontWeight: tab === key ? 700 : 500, cursor: "pointer" }}>{label} ({tab === key ? filteredMessageCount : count})</button>
            ))}
          </div>
        </div>
        <div style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", minWidth: 1050, borderCollapse: "collapse", tableLayout: "fixed" }}>
          <thead><tr style={{ background: "#f8fafc", borderBottom: "1px solid #d8dde6" }}>{smartMovingHeader}{headers.map((header) => <th key={header} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase" }}>{header}</th>)}</tr></thead>
          <tbody>
            {loading ? <tr><td colSpan={9} style={{ padding: 32, textAlign: "center" }}>Loading messages…</td></tr> : null}
            {!loading && filteredItems.length === 0 ? <tr><td colSpan={9} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>{items.length ? "No messages match these filters." : tab === "unanswered" ? "No unanswered messages." : "No ended chats."}</td></tr> : null}
            {!loading && filteredItems.map((row) => <tr key={`${row.channel}:${row.message_id}`}><SmartMovingCell row={row} />
              <td style={cell} onContextMenu={!row.lead_id ? (event) => { event.preventDefault(); setNumberMenu({ number: row.client_number || row.client_identifier, x: event.clientX, y: event.clientY, connectTarget: { channel: row.channel, clientIdentifier: row.client_identifier, companyIdentifier: row.company_identifier } }); } : undefined} title={!row.lead_id ? "Right-click to connect this communication to a lead" : undefined}>
                {row.lead_id ? <Link to={`/leads/${row.lead_id}`} target="_blank" rel="noopener noreferrer" state={{ backTo: "/sales-work-queue", backLabel: "← Back to Sales Work Queue" }} style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.client}</Link> : row.channel === "messenger" || row.channel === "instagram" ? <a href={`https://www.facebook.com/latest/${encodeURIComponent(row.client)}`} target="_blank" rel="noopener noreferrer" style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.client}</a> : null}
                {row.channel === "sms" && row.client_number ? <div style={{ marginTop: row.lead_id ? 4 : 0 }}><IgnoreNumberTarget number={row.client_number} openMenu={openNumberMenu} /></div> : null}
              </td>
              <td style={cell}>{row.channel === "sms" ? "SMS" : <a href={`https://www.facebook.com/latest/${encodeURIComponent(row.client_identifier)}`} target="_blank" rel="noopener noreferrer" style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.channel === "instagram" ? "Instagram" : "Messenger"}</a>}</td>
              <td style={cell} title={row.message}><div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{row.message || attachmentSummary(row.attachments) || "No preview"}</div><MessageAttachments attachments={row.attachments} compact /></td>
              <td style={cell}>{row.rep}</td><td style={cell}>{row.company || "—"}</td>
              <td style={cell}>{row.channel === "sms" ? <IgnoreNumberTarget number={row.destination_number} name={row.destination_name} showUnknown openMenu={openNumberMenu} /> : "—"}</td>
              <td style={cell}>{new Date(row.occurred_at).toLocaleString()}</td>
              <td style={cell}><label><input type="checkbox" checked={tab === "ended"} onChange={() => void setEnded(row, tab === "unanswered")} /> {tab === "unanswered" ? "Ended" : "Reopen"}</label></td>
            </tr>)}
          </tbody>
        </table>
        </div>
        <div ref={messageLoadSentinel} style={{ minHeight: 1, padding: loadingMoreMessages ? 14 : 0, color: "#64748b", textAlign: "center" }}>{loadingMoreMessages ? "Loading more messages…" : null}</div>
      </section> : null}

      {queueTab === "calls" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ padding: "16px 18px", display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center" }}>
          <h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Missed Calls ({missedCallCount})</h2>{validationButton}
        </div>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", minWidth: 920, borderCollapse: "collapse", tableLayout: "fixed" }}>
            <thead><tr style={{ background: "#f8fafc", borderTop: "1px solid #d8dde6", borderBottom: "1px solid #d8dde6" }}>{smartMovingHeader}
              {['Client', 'Rep', 'Company', 'Rang On', 'Missed Calls', 'First Missed', 'Latest Missed', 'Action'].map((header) => <th key={header} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase" }}>{header}</th>)}
            </tr></thead>
            <tbody>
              {loadingCalls ? <tr><td colSpan={9} style={{ padding: 32, textAlign: "center" }}>Loading missed calls…</td></tr> : null}
              {!loadingCalls && filteredMissedCalls.length === 0 ? <tr><td colSpan={9} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>{missedCalls.length ? "No missed calls match these filters." : "No missed calls."}</td></tr> : null}
              {!loadingCalls && filteredMissedCalls.map((row) => <tr key={`${row.client_identifier}:${row.company_identifier}`}><SmartMovingCell row={row} />
                <td style={cell} onContextMenu={!row.lead_id ? (event) => { event.preventDefault(); setNumberMenu({ number: row.client_identifier, x: event.clientX, y: event.clientY, connectTarget: { channel: "calls", clientIdentifier: row.client_identifier, companyIdentifier: row.company_identifier } }); } : undefined} title={!row.lead_id ? "Right-click to connect this call to a lead" : undefined}>{row.lead_id ? <Link to={`/leads/${row.lead_id}`} target="_blank" rel="noopener noreferrer" state={{ backTo: "/sales-work-queue", backLabel: "← Back to Sales Work Queue" }} style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.client}</Link> : null}<div style={{ marginTop: row.lead_id ? 4 : 0 }}><IgnoreNumberTarget number={row.client_identifier} openMenu={openNumberMenu} /></div></td>
                <td style={cell}>{row.rep}</td>
                <td style={cell}>{row.company}</td>
                <td style={cell}><IgnoreNumberTarget number={row.ring_number || row.company_identifier} name={row.ring_target} showUnknown openMenu={openNumberMenu} /></td>
                <td style={cell}><strong>{row.missed_count}</strong></td>
                <td style={cell}>{new Date(row.first_missed_at).toLocaleString()}</td>
                <td style={cell}>{new Date(row.latest_missed_at).toLocaleString()}</td>
                <td style={cell}><button className="slds-button" type="button" onClick={() => void ignoreMissedCall(row)} style={{ border: "1px solid #c9c7c5", borderRadius: 4, background: "#fff", color: "#475569", padding: "6px 11px", fontWeight: 600, cursor: "pointer" }}>Ignore</button></td>
              </tr>)}
            </tbody>
          </table>
        </div>
      </section> : null}

      {queueTab === "leads" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "hidden" }}>
        <div style={{ padding: "16px 18px 0" }}>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center" }}><h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Leads Awaiting First Contact ({firstContactCounts.new + firstContactCounts.overdue})</h2><button type="button" className="slds-button" disabled={reloadingContacts} onClick={() => void reloadFirstContacts()} title="Check pending leads against their communication history">{reloadingContacts ? "Checking communications..." : "Reload"}</button></div>
          <div style={{ display: "flex", gap: 8, borderBottom: "1px solid #d8dde6", marginTop: 8 }}>
            {([ ["new", "New Leads", firstContactCounts.new], ["overdue", "Overdue", firstContactCounts.overdue] ] as const).map(([key, label, count]) => (
              <button className="slds-button" key={key} type="button" onClick={() => setLeadTab(key)} style={{ border: 0, borderBottom: leadTab === key ? "3px solid #0b5cab" : "3px solid transparent", background: "transparent", color: leadTab === key ? "#032d60" : "#475569", padding: "10px 14px", fontWeight: leadTab === key ? 700 : 500, cursor: "pointer" }}>{label} ({count})</button>
            ))}
          </div>
        </div>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", minWidth: 760, borderCollapse: "collapse", tableLayout: "fixed" }}>
            <thead><tr style={{ background: "#f8fafc", borderBottom: "1px solid #d8dde6" }}>{smartMovingHeader}
              {['Client', 'Rep', 'Company', 'Status', 'Created', 'Waiting', 'Action'].map((header) => <th key={header} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase" }}>{header}</th>)}
            </tr></thead>
            <tbody>
              {loadingLeads && firstContactLeads.length === 0 ? <tr><td colSpan={8} style={{ padding: 32, textAlign: "center" }}>Loading leads…</td></tr> : null}
              {!loadingLeads && filteredFirstContactLeads.length === 0 ? <tr><td colSpan={8} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>{firstContactLeads.length ? "No leads match these filters." : "No leads awaiting first contact."}</td></tr> : null}
              {filteredFirstContactLeads.map((row) => <tr key={row.lead_id}><SmartMovingCell row={row} />
                <td style={cell}><Link to={`/leads/${row.lead_id}`} target="_blank" rel="noopener noreferrer" state={{ backTo: "/sales-work-queue", backLabel: "← Back to Sales Work Queue" }} style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.client}</Link>{row.client_phone ? <div style={{ color: "#64748b", fontSize: 12, marginTop: 3 }}>{displayPhone(row.client_phone)}</div> : null}</td>
                <td style={cell}>{row.rep || "—"}</td>
                <td style={cell}>{row.company || "—"}</td>
                <td style={cell}>{row.status}</td>
                <td style={cell}>{new Date(row.created_at).toLocaleString()}</td>
                <td style={cell}><strong style={{ color: leadTab === "overdue" ? "#b91c1c" : "#0b5cab" }}>{row.age_minutes < 60 ? `${row.age_minutes}m` : row.age_minutes < 1440 ? `${Math.floor(row.age_minutes / 60)}h ${row.age_minutes % 60}m` : `${Math.floor(row.age_minutes / 1440)}d ${Math.floor((row.age_minutes % 1440) / 60)}h`}</strong></td>
                <td style={cell}><button type="button" className="slds-button" disabled={ignoringLead !== null} onClick={() => void ignoreFirstContactLead(row.lead_id)} title="Ignore this lead in Awaiting First Contact">{ignoringLead === row.lead_id ? "Ignoring..." : "Ignore"}</button></td>
              </tr>)}
            </tbody>
          </table>
        </div>
        <div ref={leadLoadSentinel} style={{ minHeight: 1, padding: loadingLeads && firstContactLeads.length ? 14 : 0, color: "#64748b", textAlign: "center" }}>{loadingLeads && firstContactLeads.length ? "Loading more leads…" : null}</div>
      </section> : null}

      {queueTab === "followups" ? <section style={{ background: "#fff", border: "1px solid #d8dde6", borderRadius: 10, overflow: "visible" }}>
        <div style={{ padding: "16px 18px 0" }}>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center" }}><h2 style={{ margin: 0, color: "#032d60", fontSize: 18 }}>Follow-ups</h2><div style={{ display: "flex", gap: 8 }}><button type="button" className="slds-button" aria-pressed={followupsCollapsed} onClick={toggleFollowupsCollapsed} title={followupsCollapsed ? "Show task details under each lead" : "Show only one line per lead"}>{followupsCollapsed ? "Expand all" : "Collapse all"}</button><button type="button" className="slds-button" disabled={exportingFollowups || validatingTab !== null} onClick={() => void downloadFollowups()}>{exportingFollowups ? "Preparing Excel..." : "Download Excel"}</button><button type="button" className="slds-button" disabled={loadingFollowups || exportingFollowups || validatingTab !== null} onClick={() => void validateCurrentTab(true)}>Refresh from CRM</button>{validationButton}</div></div>
          <FollowupFilters counts={priorityCounts} loading={loadingFollowups} priority={followupPriority} from={followupFrom} to={followupTo} onPriority={setFollowupPriority} onDates={(from, to) => {setFollowupFrom(from); setFollowupTo(to);}} />
          <div style={{ display: "flex", gap: 8, borderBottom: "1px solid #d8dde6", marginTop: 8 }}>
            {(["due", "overdue"] as const).map(category => <button key={category} type="button" className="slds-button" aria-pressed={followupTab === category} onClick={() => setFollowupTab(category)} style={{ color: "#032d60", padding: "10px 14px", minHeight: 44, fontWeight: followupTab === category ? 700 : 400, border: "none", borderBottom: followupTab === category ? "3px solid #0176d3" : "3px solid transparent", borderRadius: 0 }}>{category === "due" ? "Due" : "Overdue Items"} ({followupCounts[category] || 0})</button>)}
          </div>
        </div>
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", minWidth: 1180, borderCollapse: "collapse" }}>
            <thead><tr style={{ background: "#f8fafc", borderBottom: "1px solid #d8dde6" }}>{smartMovingHeader}
              {['Client', 'Rep', 'Company', 'Status', 'Priority', 'Due', followupPriority === '0' ? 'Call Follow-ups' : 'Calls', followupPriority === '0' ? 'Message Follow-ups' : 'Messages'].map((header) => <th key={header} aria-sort={header === 'Due' ? (followupSort === 'asc' ? 'ascending' : 'descending') : undefined} style={{ padding: "13px 16px", color: "#475569", fontSize: 12, textAlign: "left", textTransform: "uppercase", whiteSpace: "nowrap" }}>
                {header === 'Due' ? <button type="button" onClick={() => setFollowupSort((current) => current === 'desc' ? 'asc' : 'desc')} title={followupSort === 'desc' ? 'Latest first - click for earliest first' : 'Earliest first - click for latest first'} style={{ display: "inline-flex", alignItems: "center", gap: 4, padding: 0, border: "none", background: "none", color: "inherit", font: "inherit", textTransform: "inherit", cursor: "pointer" }}>
                  Due<svg aria-hidden="true" width="10" height="10" viewBox="0 0 10 10" fill="currentColor" style={{ transform: followupSort === 'asc' ? "rotate(180deg)" : undefined }}><path d="M1 3h8L5 8z" /></svg>
                </button> : header}
              </th>)}
            </tr></thead>
            <tbody>
              {loadingFollowups && followupLeads.length === 0 ? <tr><td colSpan={9} style={{ padding: 32, textAlign: "center" }}>Loading follow-ups…</td></tr> : null}
              {!loadingFollowups && filteredFollowupLeads.length === 0 ? <tr><td colSpan={9} style={{ padding: 32, color: "#64748b", textAlign: "center" }}>{followupLeads.length ? "No leads match these filters." : followupTab === "due" ? "No follow-ups for the selected dates." : "No overdue follow-ups for the selected dates."}</td></tr> : null}
              {filteredFollowupLeads.map((row) => {
                // Priority 0 rows start closed; other rows start open unless "Collapse all" is on.
                // expandedFollowups holds the rows the user flipped from that default.
                const expanded = (row.priority !== 0 && !followupsCollapsed) !== expandedFollowups.has(row.lead_id);
                const toggleExpanded = () => setExpandedFollowups((current) => {
                  const next = new Set(current);
                  if (next.has(row.lead_id)) next.delete(row.lead_id);
                  else next.add(row.lead_id);
                  return next;
                });
                return <Fragment key={row.lead_id}>
                  <tr
                    onClick={toggleExpanded}
                    onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggleExpanded(); } }}
                    tabIndex={0}
                    aria-expanded={expanded}
                    style={{ cursor: "pointer", background: expanded ? "#f4f8fc" : "#fff" }}
                  >
                    <SmartMovingCell row={row} />
                    <td style={cell}>
                      <div style={{ display: "flex", alignItems: "center", gap: 9 }}>
                        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="currentColor" style={{ color: "#0b5cab", transform: expanded ? "rotate(90deg)" : undefined }}><path d="M5 3l6 5-6 5z" /></svg>
                        <div><Link onClick={(event) => event.stopPropagation()} to={`/leads/${row.lead_id}#tasks`} target="_blank" rel="noopener noreferrer" state={{ backTo: "/sales-work-queue", backLabel: "← Back to Sales Work Queue" }} style={{ color: "#0b5cab", fontWeight: 700, textDecoration: "none" }}>{row.client}</Link>{row.client_phone ? <div style={{ color: "#64748b", fontSize: 12, marginTop: 3 }}>{displayPhone(row.client_phone)}</div> : null}</div>
                      </div>
                    </td>
                    <td style={cell}>{row.rep || "—"}</td>
                    <td style={cell}>{row.company || "—"}</td>
                    <td style={{ ...cell, textTransform: "capitalize" }}>{row.status || "—"}</td>
                    <td style={cell}>{row.priority ?? "—"}</td>
                    <td style={cell}>{!row.next_due ? "—" : row.next_due.length === 10 ? new Date(`${row.next_due}T12:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : new Date(row.next_due).toLocaleString(undefined, { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' })}</td>
                    {/* Calls, then messages/other tasks: completed out of planned for priority 0, open count otherwise, each with the red overdue count. */}
                    <td style={{ ...cell, whiteSpace: "nowrap" }}><strong>{row.priority === 0 ? `${row.completed_count}/6` : `${row.timeline.filter(task => task.kind === 'call' && task.status !== 'completed').length} pending`}</strong>{row.overdue_count ? <div style={overdueNote}>{row.overdue_count} overdue</div> : null}</td>
                    <td style={{ ...cell, whiteSpace: "nowrap" }}><strong>{row.priority === 0 ? `${row.completed_message_count || 0}/3` : `${row.timeline.filter(task => task.kind !== 'call' && task.status !== 'completed').length} pending`}</strong>{row.overdue_message_count ? <div style={overdueNote}>{row.overdue_message_count} overdue</div> : null}</td>
                  </tr>
                  {expanded ? <tr>
                    <td colSpan={9} style={{ padding: "0 16px 16px", background: "#f4f8fc", borderBottom: "1px solid #d8dde6" }}>
                      {row.priority !== 0 ? <div style={{ padding: 16, background: '#fff', border: '1px solid #d8dde6', borderRadius: 8 }}><CollapsibleHeight><div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(300px, 100%), 1fr))', gap: 20 }}>
                        {[false, true].map(completed => {
                          // Pending tasks show the soonest due first; completed tasks show the most recent first.
                          const tasks = row.timeline.filter(task => (task.status === 'completed') === completed).sort(completed
                            ? (a, b) => Date.parse(b.completed_at || b.scheduled_end || '') - Date.parse(a.completed_at || a.scheduled_end || '')
                            : (a, b) => (a.scheduled_end ? Date.parse(a.scheduled_end) : Infinity) - (b.scheduled_end ? Date.parse(b.scheduled_end) : Infinity));
                          return <div key={String(completed)}>
                            <h3 style={{ margin: '0 0 10px', color: '#032d60', fontSize: 14 }}>{completed ? 'Completed' : 'Not completed'}</h3>
                            <div style={{ display: 'grid', gap: 7 }}>{tasks.map((task, index) => <FollowupTaskItem key={`${task.label}-${index}`} task={task} leadId={row.lead_id} />)}</div>
                            {!tasks.length && <p style={{ color: '#64748b', fontSize: 12 }}>{completed ? 'No completed tasks.' : 'No pending tasks.'}</p>}
                          </div>;
                        })}
                      </div></CollapsibleHeight></div> : <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(300px, 100%), 1fr))", gap: 20, padding: 16, background: "#fff", border: "1px solid #d8dde6", borderRadius: 8 }}>
                        <div>
                          <h3 style={{ margin: "0 0 10px", color: "#032d60", fontSize: 14 }}>Call Follow-ups</h3>
                          <div style={{ display: "grid", gap: 7 }}>{row.timeline.filter((attempt) => attempt.kind === "call").map((attempt, activityIndex) => <FollowupStatus key={`call-${attempt.number || attempt.label}-${activityIndex}`} attempt={attempt} leadId={row.lead_id} />)}</div>
                        </div>
                        <div>
                          <h3 style={{ margin: "0 0 10px", color: "#032d60", fontSize: 14 }}>{row.priority === 0 ? "Message Follow-ups" : "Other Follow-up Tasks"}</h3>
                          <div style={{ display: "grid", gap: 7 }}>{row.timeline.filter((attempt) => attempt.kind === "message").map((attempt, activityIndex) => <FollowupStatus key={`message-${attempt.label}-${activityIndex}`} attempt={attempt} leadId={row.lead_id} />)}</div>
                        </div>
                      </div>}
                    </td>
                  </tr> : null}
                </Fragment>;
              })}
            </tbody>
          </table>
        </div>
        <div ref={followupLoadSentinel} style={{ minHeight: 1, padding: loadingFollowups && followupLeads.length ? 14 : 0, color: "#64748b", textAlign: "center" }}>{loadingFollowups && followupLeads.length ? "Loading more leads…" : null}</div>
      </section> : null}
    </main>
  );
}

const queueCard: React.CSSProperties = {
  position: "relative",
  display: "grid",
  gridTemplateColumns: "1fr auto",
  gridTemplateRows: "auto auto",
  gap: "7px 14px",
  flex: "1 0 260px",
  maxWidth: 360,
  minHeight: 106,
  padding: "16px 18px",
  textAlign: "left",
  background: "#fff",
  border: "1px solid #d8dde6",
  borderRadius: 10,
  color: "#032d60",
  cursor: "pointer",
  boxSizing: "border-box",
};
const activeQueueCard: React.CSSProperties = { border: "2px solid #0b5cab", padding: "15px 17px", background: "#eef6ff" };
const queueCardLabel: React.CSSProperties = { fontSize: 16, fontWeight: 700, alignSelf: "center" };
const queueCardCount: React.CSSProperties = { fontSize: 28, lineHeight: 1, color: "#0b5cab" };
const queueCardDescription: React.CSSProperties = { gridColumn: "1 / -1", fontSize: 13, lineHeight: 1.35, color: "#64748b" };
const filterSelect: React.CSSProperties = { minWidth: 180, padding: "9px 32px 9px 10px", border: "1px solid #cbd5e1", borderRadius: 6, background: "#fff", color: "#334155" };
