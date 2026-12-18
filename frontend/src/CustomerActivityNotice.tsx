import { useEffect, useState, type CSSProperties } from "react";
import { useNavigate } from "react-router-dom";
import { authHeaders } from "./AuthContext";
import { refreshMenuCounts } from "./menuCounts";
import { openLeadChats, RealtimeEvent, useRealtimeUpdates } from "./useRealtimeUpdates";
import { activityActor, activityLabel, type ActivityRow } from "./customerActivity";
import { appointment } from "./meetingTime";
import { CUSTOMER_PAGE_EVENT, customerPageQueueTab, customerPageStateLabel, type CustomerPageRow } from "./customerPageStates";
import Icon, { type IconName } from "./aurora/Icon";
import { initials } from "./aurora/initials";

// person: whose initials the notice shows, when the first line is not just their name.
type Notice = { key: string; client: string; line: string; jobNumber: string; to: string; icon: IconName; person?: string };

const activityNotice = (row: ActivityRow): Notice => ({
  key: `activity:${row.id}`, client: row.client, jobNumber: row.job_number, icon: "document",
  line: `${activityLabel(row)}${activityActor(row) ? ` · ${activityActor(row)}` : ""}`,
  to: `/sales-work-queue?activity=${encodeURIComponent(row.id)}`,
});

// One notice per lead: its next step replaces the one before.
const customerPageNotice = (row: CustomerPageRow): Notice => ({
  key: `customer-page:${row.lead_id}`, client: row.client, jobNumber: row.job_number, icon: "monitor",
  line: `Customer page · ${customerPageStateLabel(row)}`,
  to: `/sales-work-queue?queue=${customerPageQueueTab(row)}&customer_page=${encodeURIComponent(row.lead_id)}`,
});

// A customer asked for a meeting, or moved it, with the time asked for: opens the Meetings Calendar.
type MeetingRow = { id: string; client: string; job_number: string; availability: string; rescheduled: boolean };
const meetingNotice = (row: MeetingRow): Notice => ({
  key: `meeting:${row.id}`, client: row.client, jobNumber: row.job_number, icon: "meetings",
  line: `${row.rescheduled ? "Meeting rescheduled" : "Meeting requested"} · ${appointment(row)}`,
  to: "/walkthrough-requests",
});

// A new lead: "Josie Green", "New lead · Gorilla Haulers"; opens the lead.
type NewLead = { lead_id: string; full_name?: string; company_name?: string };
const newLeadNotice = (row: NewLead): Notice => ({
  key: `lead:${row.lead_id}`, client: row.full_name || "Unnamed lead", icon: "leads",
  line: ["New lead", row.company_name].filter(Boolean).join(" · "), jobNumber: "", to: `/leads/${encodeURIComponent(row.lead_id)}`,
});

// A lead just assigned to this user (by someone else or by the auto-assign): opens the lead.
const assignedNotice = (row: NewLead): Notice => ({
  key: `assigned:${row.lead_id}`, client: row.full_name || "Unnamed lead", icon: "leads",
  line: ["Assigned to you", row.company_name].filter(Boolean).join(" · "), jobNumber: "", to: `/leads/${encodeURIComponent(row.lead_id)}`,
});

// A new customer email (a company's Gmail): opens Unanswered Emails.
type NewEmail = { id: string; client: string; subject: string };
const emailNotice = (row: NewEmail): Notice => ({
  key: `email:${row.id}`, client: `New email · ${row.client}`, person: row.client, icon: "mail", line: row.subject || "(no subject)", jobNumber: "",
  to: `/sales-work-queue?queue=emails&email=${encodeURIComponent(row.id)}`,
});

// A customer's new Messenger, Instagram or text message, while the lead's chat box is not open: "Sandta McClain",
// "Messenger · Hello! I filled out...". One notice per conversation (its newest message); opens the lead on that chat.
const CHANNEL_TAB: Record<string, [string, string]> = { messenger: ["Messenger", "messenger"], instagram: ["Instagram", "instagram"], sms: ["Text", "messages"] };
type LeadMessage = { lead_id: string; client: string; channel: string; message: { text?: string } };
const leadMessageNotice = (row: LeadMessage): Notice => ({
  key: `message:${row.lead_id}:${row.channel}`, client: row.client || "Unnamed lead", icon: "message", jobNumber: "",
  line: [CHANNEL_TAB[row.channel]?.[0], row.message?.text].filter(Boolean).join(" · "),
  to: `/leads/${encodeURIComponent(row.lead_id)}?chat=${CHANNEL_TAB[row.channel]?.[1] || "messenger"}`,
});

/** For admins and sales reps (each sees the events sent to them), on every page: each new Customer Activity event, each new or moved Customer Page / Customer Chat
 *  row, each meeting request and each new lead, as a notice until closed. They wait under the side menu's bell (its
 *  number counts them); clicking one opens where it is handled. */
export default function CustomerActivityNotice({ token }: { token: string }) {
  const [notices, setNotices] = useState<Notice[]>([]);
  // Where the list opens: beside the bell.
  const [place, setPlace] = useState<CSSProperties | null>(null);
  const navigate = useNavigate();
  // The newest notice pops up for a few seconds so it is noticed; it stays under the bell.
  const [popup, setPopup] = useState<Notice | null>(null);
  useEffect(() => {
    if (!popup) return;
    const timer = window.setTimeout(() => setPopup(null), 3000);
    return () => window.clearTimeout(timer);
  }, [popup]);
  const show = (notice: Notice) => {
    setNotices((current) => [notice, ...current.filter((item) => item.key !== notice.key)]);
    setPopup(notice);
  };
  const take = (event: RealtimeEvent) => {
    const activity = event.type === "customer_activity" ? event.activity as ActivityRow | null | undefined : null;
    if (activity?.id) show(activityNotice(activity));
    const row = event.type === CUSTOMER_PAGE_EVENT ? event.row as CustomerPageRow | null | undefined : null;
    if (row?.lead_id) show(customerPageNotice(row));
    const meeting = event.type === "meeting_requested" ? event.meeting as MeetingRow | null | undefined : null;
    if (meeting?.id) show(meetingNotice(meeting));
    const newLead = event.type === "lead_activity_changed" && event.action === "created" && event.lead_id ? event as unknown as NewLead : null;
    if (newLead) show(newLeadNotice(newLead));
    if (event.type === "lead_assigned" && event.lead_id) show(assignedNotice(event as unknown as NewLead));
    if (event.type === "email_state_changed") ((event.emails || []) as NewEmail[]).forEach((email) => show(emailNotice(email)));
    if (event.type === "lead_message" && event.notify && !openLeadChats.has(String(event.lead_id))) show(leadMessageNotice(event as unknown as LeadMessage));
    // A meeting or a lead's New stage changed: the side menu's numbers follow.
    if (newLead || ["meeting_requested", "meetings_changed", "lead_status_changed"].includes(event.type)) refreshMenuCounts(authHeaders(token));
  };
  useRealtimeUpdates(token, (event) => {
    // The customer's chat comes in the work queue's batch of message stream changes.
    if (event.type === "sales_work_queue_batch") ((event.events || []) as RealtimeEvent[]).forEach(take);
    else take(event);
  });
  const close = (key: string) => setNotices((current) => current.filter((item) => item.key !== key));
  const toggle = (button: HTMLElement) => {
    if (place) return setPlace(null);
    const rect = button.getBoundingClientRect();
    const width = Math.min(380, window.innerWidth - 16);
    setPlace({ width, left: Math.max(8, Math.min(rect.right + 8, window.innerWidth - width - 8)), top: Math.max(8, Math.min(rect.top, window.innerHeight - 488)) });
  };

  return <>
    {popup && !place ? <div className="activity-notices" role="status" aria-live="polite">
      <div className="activity-notice">
        <button type="button" className="activity-notice-open" onClick={() => { close(popup.key); setPopup(null); navigate(popup.to); }}>
          <strong>{popup.client || "Unnamed lead"}</strong>
          {popup.line ? <span>{popup.line}</span> : null}
          {popup.jobNumber ? <small>Job {popup.jobNumber}</small> : null}
        </button>
        <button type="button" className="activity-notice-close" aria-label="Close" onClick={() => setPopup(null)}><Icon name="close" size={14} /></button>
      </div>
    </div> : null}
    <button type="button" className={`aur-nav-link aur-bell${place ? " is-active" : ""}`} aria-expanded={!!place} title="Notifications"
      onClick={(event) => toggle(event.currentTarget)}>
      <Icon name="bell" /><span>Notifications</span>
      {notices.length ? <b className="aur-nav-count" aria-label={`${notices.length} notifications`}>{notices.length}</b> : null}
    </button>
    {place ? <>
      <button type="button" className="notice-menu-scrim" aria-label="Close notifications" onClick={() => setPlace(null)} />
      <div className="notice-menu" style={place} role="dialog" aria-label="Notifications" onKeyDown={(event) => { if (event.key === "Escape") setPlace(null); }}>
        <div className="notice-menu-head">
          <strong>Notifications</strong>
          {notices.length ? <b className="notice-menu-count">{notices.length}</b> : null}
          {notices.length ? <button type="button" className="notice-menu-clear" onClick={() => setNotices([])}>Clear all</button> : null}
        </div>
        {!notices.length ? <p className="notice-menu-empty">No notifications.</p> : null}
        <div className="notice-menu-list">
          {notices.map((notice) => <div key={notice.key} className="notice-menu-row">
            <button type="button" className="notice-menu-open" onClick={() => { close(notice.key); setPlace(null); navigate(notice.to); }}>
              <span className="notice-menu-avatar" aria-hidden="true">{initials(notice.person || notice.client || "?")}</span>
              <span className="notice-menu-text">
                <strong>{notice.client || "Unnamed lead"}</strong>
                {notice.line ? <span><Icon name={notice.icon} size={15} />{notice.line}</span> : null}
                {notice.jobNumber ? <small>Job {notice.jobNumber}</small> : null}
              </span>
            </button>
            <button type="button" className="notice-menu-close" aria-label="Remove notification" onClick={() => close(notice.key)}><Icon name="close" size={14} /></button>
          </div>)}
        </div>
      </div>
    </> : null}
  </>;
}
