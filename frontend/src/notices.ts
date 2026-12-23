import type { RealtimeEvent } from "./useRealtimeUpdates";
import { activityActor, activityLabel, type ActivityRow } from "./customerActivity";
import { appointment } from "./meetingTime";
import { CUSTOMER_PAGE_EVENT, customerPageQueueTab, customerPageStateLabel, type CustomerPageRow } from "./customerPageStates";
import type { IconName } from "./aurora/Icon";

// The wording of every notice, for the bell (CustomerActivityNotice) and the phone's notifications (pushWorker).

// otherRep: about another rep's lead: on an admin's second bell, without a popup (realtime_handler.py marks the event).
// person: whose initials the notice shows, when the first line is not just their name.
export type Notice = { key: string; client: string; line: string; jobNumber: string; to: string; icon: IconName; person?: string; otherRep?: boolean };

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
type NewEmail = { id: string; client: string; subject: string; other_rep?: boolean };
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

/** The notices an event brings: none for most. A new kind of notice is added here, and to notice_events in
 *  backend/notice_store.py for phones and saving. */
export function noticesOf(event: RealtimeEvent): Notice[] {
  const one = (notice: Notice) => [{ ...notice, otherRep: !!event.other_rep }];
  const activity = event.type === "customer_activity" ? event.activity as ActivityRow | null | undefined : null;
  if (activity?.id) return one(activityNotice(activity));
  const row = event.type === CUSTOMER_PAGE_EVENT ? event.row as CustomerPageRow | null | undefined : null;
  if (row?.lead_id) return one(customerPageNotice(row));
  const meeting = event.type === "meeting_requested" ? event.meeting as MeetingRow | null | undefined : null;
  if (meeting?.id) return one(meetingNotice(meeting));
  if (event.type === "lead_activity_changed" && event.action === "created" && event.lead_id) return one(newLeadNotice(event as unknown as NewLead));
  if (event.type === "lead_assigned" && event.lead_id) return one(assignedNotice(event as unknown as NewLead));
  if (event.type === "email_state_changed") return ((event.emails || []) as NewEmail[]).map((email) => ({ ...emailNotice(email), otherRep: !!email.other_rep }));
  if (event.type === "lead_message" && event.notify) return one(leadMessageNotice(event as unknown as LeadMessage));
  return [];
}
