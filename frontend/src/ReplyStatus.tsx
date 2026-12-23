import { useState } from "react";

// The chat's (AI) reply on Messenger or Instagram: a check when the customer got it, an error sign when not; hovering,
// or a tap on a phone, shows why not (send_status and send_error, as the CRM saved the reply).
export default function ReplyStatus({ status, error }: { status?: unknown; error?: unknown }) {
  const [open, setOpen] = useState(false);
  if (status !== "sent" && status !== "not_sent") return null;
  const sent = status === "sent";
  const title = sent ? "Sent to the customer" : `Not sent: ${String(error || "unknown reason")}`;
  const color = sent ? "#2e844a" : "#ba0517";
  return <>
    {/* The padding makes it big enough for a finger; the margin takes it back, so the line keeps its height. */}
    <button type="button" aria-label={title} title={title} aria-expanded={open} onClick={() => setOpen(!open)}
      style={{ display: "inline-flex", verticalAlign: "middle", padding: 10, margin: "-10px -10px -10px -4px", minWidth: 0, minHeight: 0, border: 0, background: "none", color, cursor: "pointer" }}>
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {sent
          ? <path d="M3 8.5l3.2 3L13 4.5" />
          : <><circle cx="8" cy="8" r="6.5" /><path d="M8 4.5v4" /><path d="M8 11.2v.1" /></>}
      </svg>
    </button>
    {open ? <span style={{ display: "block", marginTop: 2, color, whiteSpace: "normal", overflowWrap: "anywhere" }}>{title}</span> : null}
  </>;
}
