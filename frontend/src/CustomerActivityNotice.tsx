import { Fragment, useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { authHeaders, useAuth } from "./AuthContext";
import { refreshMenuCounts } from "./menuCounts";
import { noticesOf, type Notice } from "./notices";
import { allowPhone, onPhoneNotificationTap, savePhone } from "./phoneNotifications";
import { openLeadChats, RealtimeEvent, useRealtimeUpdates } from "./useRealtimeUpdates";
import Icon from "./aurora/Icon";
import { initials } from "./aurora/initials";

// The popup and the lists go over the whole page: inside the side menu (where the bells are) its scrollbar covers them,
// and on a phone they leave the screen with it.
const overPage = (content: ReactNode) => createPortal(content, document.querySelector(".aur-shell") || document.body);

/** For admins and sales reps (each sees the events sent to them), on every page: each new Customer Activity event, each new or moved Customer Page / Customer Chat
 *  row, each meeting request and each new lead, as a notice until closed. They wait under the side menu's bell (its
 *  number counts them); clicking one opens where it is handled. An admin has a second bell, for the leads of other
 *  reps: it only counts, without a popup or a phone notification. */
export default function CustomerActivityNotice({ token }: { token: string }) {
  const [notices, setNotices] = useState<Notice[]>([]);
  // The bell whose list is open (quiet: the second one), and where: beside it.
  const [open, setOpen] = useState<{ quiet: boolean; place: CSSProperties } | null>(null);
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
    if (!notice.otherRep) setPopup(notice);
  };
  // Viewing the CRM as someone else leaves the phone with its own user.
  const { user, isImpersonating } = useAuth();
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
  const toggle = (button: HTMLElement, quiet: boolean) => {
    if (!quiet && !isImpersonating) void allowPhone(token);
    if (open?.quiet === quiet) return setOpen(null);
    const rect = button.getBoundingClientRect();
    const width = Math.min(380, window.innerWidth - 16);
    setOpen({ quiet, place: { width, left: Math.max(8, Math.min(rect.right + 8, window.innerWidth - width - 8)), top: Math.max(8, Math.min(rect.top, window.innerHeight - 488)) } });
  };

  return <>
    {popup && !open ? overPage(<div className="activity-notices" role="status" aria-live="polite">
      <div className="activity-notice">
        <button type="button" className="activity-notice-open" onClick={() => { close(popup.key); setPopup(null); navigate(popup.to); }}>
          <strong>{popup.client || "Unnamed lead"}</strong>
          {popup.line ? <span>{popup.line}</span> : null}
          {popup.jobNumber ? <small>Job {popup.jobNumber}</small> : null}
        </button>
        <button type="button" className="activity-notice-close" aria-label="Close" onClick={() => setPopup(null)}><Icon name="close" size={14} /></button>
      </div>
    </div>) : null}
    {(user?.role === "admin" ? [false, true] : [false]).map((quiet) => {
      const title = quiet ? "Reps' notifications" : "Notifications";
      const list = notices.filter((notice) => !!notice.otherRep === quiet);
      const isOpen = open?.quiet === quiet;
      return <Fragment key={title}>
        <button type="button" className={`aur-nav-link aur-bell${isOpen ? " is-active" : ""}`} aria-expanded={isOpen} title={title}
          onClick={(event) => toggle(event.currentTarget, quiet)}>
          <Icon name={quiet ? "bellQuiet" : "bell"} /><span>{title}</span>
          {list.length ? <b className="aur-nav-count" aria-label={`${list.length} notifications`}>{list.length}</b> : null}
        </button>
        {isOpen ? overPage(<>
          <button type="button" className="notice-menu-scrim" aria-label="Close notifications" onClick={() => setOpen(null)} />
          <div className="notice-menu" style={open.place} role="dialog" aria-label={title} onKeyDown={(event) => { if (event.key === "Escape") setOpen(null); }}>
            <div className="notice-menu-head">
              <strong>{title}</strong>
              {list.length ? <b className="notice-menu-count">{list.length}</b> : null}
              {list.length ? <button type="button" className="notice-menu-clear" onClick={() => setNotices((current) => current.filter((item) => !!item.otherRep !== quiet))}>Clear all</button> : null}
            </div>
            {!list.length ? <p className="notice-menu-empty">No notifications.</p> : null}
            <div className="notice-menu-list">
              {list.map((notice) => <div key={notice.key} className="notice-menu-row">
                <button type="button" className="notice-menu-open" onClick={() => { close(notice.key); setOpen(null); navigate(notice.to); }}>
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
        </>) : null}
      </Fragment>;
    })}
  </>;
}
