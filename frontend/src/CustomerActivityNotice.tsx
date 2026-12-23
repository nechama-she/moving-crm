import { useEffect, useState, type CSSProperties } from "react";
import { useNavigate } from "react-router-dom";
import { authHeaders, useAuth } from "./AuthContext";
import { refreshMenuCounts } from "./menuCounts";
import { noticesOf, type Notice } from "./notices";
import { allowPhone, onPhoneNotificationTap, savePhone } from "./phoneNotifications";
import { openLeadChats, RealtimeEvent, useRealtimeUpdates } from "./useRealtimeUpdates";
import Icon from "./aurora/Icon";
import { initials } from "./aurora/initials";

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
  // Viewing the CRM as someone else leaves the phone with its own user.
  const { isImpersonating } = useAuth();
  useEffect(() => { if (!isImpersonating) void savePhone(token); }, [token, isImpersonating]);
  useEffect(() => onPhoneNotificationTap(navigate), [navigate]);
  const take = (event: RealtimeEvent) => {
    // A message whose chat box is open shows there.
    if (event.type !== "lead_message" || !openLeadChats.has(String(event.lead_id))) noticesOf(event).forEach(show);
    // A meeting or a lead's New stage changed: the side menu's numbers follow.
    if ((event.type === "lead_activity_changed" && event.action === "created" && event.lead_id)
      || ["meeting_requested", "meetings_changed", "lead_status_changed"].includes(event.type)) refreshMenuCounts(authHeaders(token));
  };
  useRealtimeUpdates(token, (event) => {
    // The customer's chat comes in the work queue's batch of message stream changes.
    if (event.type === "sales_work_queue_batch") ((event.events || []) as RealtimeEvent[]).forEach(take);
    else take(event);
  });
  const close = (key: string) => setNotices((current) => current.filter((item) => item.key !== key));
  const toggle = (button: HTMLElement) => {
    if (!isImpersonating) void allowPhone(token);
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
