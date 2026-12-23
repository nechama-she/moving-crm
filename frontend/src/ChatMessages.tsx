import ConnectChatModal from "./ConnectChatModal";
import EmailComposer, { type LeadFile } from "./EmailComposer";
import ToggleSwitch from "./ToggleSwitch";
import { useEffect, useState, useRef } from "react";
import { API_BASE } from "./apiConfig";
import { useAuth, authHeaders } from "./AuthContext";
import { useSearchParams } from "react-router-dom";
import { openLeadChats, useRealtimeUpdates } from "./useRealtimeUpdates";
import MessageAttachments, { MessageAttachment, attachmentUrl } from "./MessageAttachments";
import ReplyStatus from "./ReplyStatus";

interface Message {
  user_id?: string;
  timestamp: number;
  message_id: string;
  text: string;
  role?: string;
  platform?: string;
  page_id?: string;
  // Email fields
  subject?: string;
  from_address?: string;
  // SMS fields
  direction?: string;
  sales_name?: string;
  phone_number?: string;
  company_name?: string;
  number_id?: string;
  answered?: boolean;
  reason?: string;
  attachments?: MessageAttachment[];
  // The chat's (AI) reply: whether it was sent, and why not (ReplyStatus).
  send_status?: string;
  send_error?: string;
}

interface Props {
  leadId: string;
  // The lead's Messenger id (facebook_user_id) and Instagram id (instagram_user_id): the only link to its chats.
  userId: string;
  instagramUserId?: string;
  userName: string;
  phoneNumber: string;
  // The lead's saved inbox URL: kept, not used (the inbox link is built from the Facebook ID).
  inboxUrl: string;
  aircallNumberId: string;
  repAircallNumberId: string;
  companyPhone: string;
  repPhone: string;
  companyName: string;
  // How many emails the lead has (from the lead), shown on the Email tab before its emails are read.
  emailCount?: number;
  // The lead's email address: a new email from the Email tab goes to it.
  leadEmail?: string;
  // The lead's files an email can attach (its Files), read by onLoadLeadFiles when the email asks for them.
  leadFiles?: LeadFile[];
  leadFilesLoading?: boolean;
  onLoadLeadFiles?: () => void;
  // The lead's chat switch (off: meta-webhook does not call the chat for its Messenger and Instagram messages).
  messengerChatEnabled?: boolean;
}

const TABS = [
  { key: "messenger", label: "Messenger" },
  { key: "instagram", label: "Instagram" },
  { key: "email", label: "Email" },
  { key: "messages", label: "Messages" },
  { key: "calls", label: "Calls" },
  // The customer's and the rep's chats with the assistant on the customer page (admins, read-only).
  { key: "customer_page_bot", label: "Customer page bot" },
] as const;

export default function ChatMessages({ leadId, userId, instagramUserId = "", userName, phoneNumber, aircallNumberId, repAircallNumberId, companyPhone, repPhone, companyName, emailCount = 0, leadEmail = "", leadFiles = [], leadFilesLoading = false, onLoadLeadFiles = () => {}, messengerChatEnabled = true }: Props) {
  const { token, user } = useAuth();
  const [chatEnabled, setChatEnabled] = useState(messengerChatEnabled);
  const [chatSwitchSaving, setChatSwitchSaving] = useState(false);
  const [chatSwitchError, setChatSwitchError] = useState("");
  const toggleMessengerChat = async () => {
    if (chatSwitchSaving) return;
    const enabled = !chatEnabled;
    setChatSwitchSaving(true);
    setChatSwitchError("");
    try {
      const res = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/messenger-chat`, {
        method: "PUT",
        headers: { ...authHeaders(token), "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      setChatEnabled(enabled);
    } catch (err: unknown) {
      setChatSwitchError(err instanceof Error ? err.message : "Could not save");
    } finally {
      setChatSwitchSaving(false);
    }
  };
  const [connectChannel, setConnectChannel] = useState<"messenger" | "instagram" | null>(null);
  // The lead's ids, changed by Connect and Disconnect.
  const [messengerId, setMessengerId] = useState(userId);
  const [instagramId, setInstagramId] = useState(instagramUserId);
  const [disconnecting, setDisconnecting] = useState(false);
  const [connectionError, setConnectionError] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [companySmsMessages, setCompanySmsMessages] = useState<Message[]>([]);
  const [repSmsMessages, setRepSmsMessages] = useState<Message[]>([]);
  // A rep sees and texts only on their own number, never the company number.
  const isRep = user?.role === "sales_rep";
  const [smsNumberTab, setSmsNumberTab] = useState<"company" | "rep">(isRep ? "rep" : "company");
  const [companyCalls, setCompanyCalls] = useState<Message[]>([]);
  const [repCalls, setRepCalls] = useState<Message[]>([]);
  const [callNumberTab, setCallNumberTab] = useState<"company" | "rep">(isRep ? "rep" : "company");
  const [pageBotCustomer, setPageBotCustomer] = useState<Message[]>([]);
  const [pageBotRep, setPageBotRep] = useState<Message[]>([]);
  const [pageBotTab, setPageBotTab] = useState<"customer" | "rep">("customer");
  const [pageBotError, setPageBotError] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  // A notice of a new message opens the lead on its chat's tab (?chat=messenger, instagram or messages).
  const [searchParams] = useSearchParams();
  const askedTab = TABS.find((tab) => tab.key === searchParams.get("chat"))?.key;
  const [activeTab, setActiveTab] = useState<string>(askedTab || "messenger");
  // The lead's emails (its company's Gmail): read the first time the Email tab opens.
  const emailsLoaded = useRef("");
  useEffect(() => {
    if (activeTab !== "email" || emailsLoaded.current === leadId) return;
    emailsLoaded.current = leadId;
    fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/emails`, { headers: authHeaders(token) })
      .then((res) => { if (!res.ok) throw new Error(`HTTP ${res.status}`); return res.json() as Promise<{ messages: Message[] }>; })
      .then((data) => setMessages((previous) => [...previous.filter((message) => message.platform !== "email"), ...data.messages]))
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Could not load emails"));
  }, [activeTab, leadId, token]);
  const [replyText, setReplyText] = useState("");
  // The email being written from the Email tab: a new one, or a reply in an email's thread.
  const [composer, setComposer] = useState<{ to: string; subject: string; replyTo: string | null } | null>(null);
  const [sending, setSending] = useState(false);
  // Message templates, filled in with this lead's details: loaded each time the list opens.
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const [templates, setTemplates] = useState<{ id: string; name: string; text: string }[] | null>(null);
  const [templatesError, setTemplatesError] = useState("");
  const composerRef = useRef<HTMLDivElement>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadNotice, setDownloadNotice] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);
  const messageListRef = useRef<HTMLDivElement>(null);
  // The reply box grows with its text (line breaks and wrapped lines), up to about 8 lines, then scrolls.
  const replyBoxRef = useRef<HTMLTextAreaElement>(null);
  // A phone or tablet (iPhone included): Enter breaks the line, and the text is 16px so Safari does not zoom in on tap.
  const touchScreen = typeof window !== "undefined" && window.matchMedia("(pointer: coarse)").matches;
  // The template list closes on a click or tap anywhere outside the reply area.
  useEffect(() => {
    if (!templatesOpen) return;
    const close = (event: PointerEvent) => {
      if (composerRef.current && !composerRef.current.contains(event.target as Node)) setTemplatesOpen(false);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [templatesOpen]);

  // Also on a tab change: the box is shown again (Calls has none) and must fit the text it still holds.
  useEffect(() => {
    const box = replyBoxRef.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 200)}px`;
  }, [replyText, activeTab]);
  const tabPickedRef = useRef(!!askedTab);

  // Live: each new message of the lead (the customer's, a rep's or the chat's) shows in its tab as it comes, and no
  // notice is shown for it while this chat box is open.
  useEffect(() => {
    openLeadChats.add(leadId);
    return () => { openLeadChats.delete(leadId); };
  }, [leadId]);
  useRealtimeUpdates(token, (event) => {
    if (event.type !== "lead_message" || event.lead_id !== leadId) return;
    const message = event.message as Message;
    const upsert = (list: Message[]) => list.some((m) => m.message_id === message.message_id)
      ? list.map((m) => m.message_id === message.message_id ? message : m)
      : [...list, message];
    if (event.channel !== "sms") setMessages(upsert);
    else if (String(message.number_id) === aircallNumberId) setCompanySmsMessages(upsert);
    else if (String(message.number_id) === repAircallNumberId) setRepSmsMessages(upsert);
  });

  useEffect(() => {
    const fetches: Promise<void>[] = [];

    // Each of the lead's ids: its Messenger and its Instagram messages (each tab shows its own platform's).
    for (const metaId of new Set([userId, instagramUserId].filter(Boolean))) {
      for (const platform of ["messenger", "instagram"]) {
        fetches.push(
          fetch(`${API_BASE}/api/meta/${platform}/${encodeURIComponent(metaId)}`, { headers: authHeaders(token) })
            .then((res) => {
              if (!res.ok) throw new Error(`HTTP ${res.status}`);
              return res.json();
            })
            .then((data) => setMessages((prev) => [...prev, ...(data.messages || [])]))
        );
      }
    }

    if (phoneNumber && aircallNumberId && !isRep) {
      fetches.push(
        fetch(`${API_BASE}/api/sms/${encodeURIComponent(phoneNumber)}?aircall_number_id=${encodeURIComponent(aircallNumberId)}`, { headers: authHeaders(token) })
          .then((res) => {
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            return res.json();
          })
          .then((data) => setCompanySmsMessages(data.messages || []))
      );
    }

    if (phoneNumber && repAircallNumberId) {
      fetches.push(
        fetch(`${API_BASE}/api/sms/${encodeURIComponent(phoneNumber)}?aircall_number_id=${encodeURIComponent(repAircallNumberId)}`, { headers: authHeaders(token) })
          .then((res) => {
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            return res.json();
          })
          .then((data) => setRepSmsMessages(data.messages || []))
      );
    }

    const loadCalls = (destination: string, setter: (items: Message[]) => void) => {
      if (!phoneNumber || !destination) return;
      fetches.push(
        fetch(`${API_BASE}/api/chats/calls/history?phone=${encodeURIComponent(phoneNumber)}&company_number=${encodeURIComponent(destination)}&lead_id=${encodeURIComponent(leadId)}`, { headers: authHeaders(token) })
          .then((res) => {
            if (!res.ok) throw new Error(`Calls HTTP ${res.status}`);
            return res.json();
          })
          .then((data) => setter((data.calls || []).map((call: Message) => ({ ...call, platform: "calls", role: String(call.direction || "").toLowerCase() === "inbound" ? "user" : "agent" }))))
      );
    };
    // A rep's calls are only those on their own number.
    if (isRep) loadCalls(repPhone, setRepCalls);
    else {
      loadCalls(companyPhone, setCompanyCalls);
      if (repPhone && repPhone.replace(/\D/g, "") !== companyPhone.replace(/\D/g, "")) loadCalls(repPhone, setRepCalls);
    }

    if (fetches.length === 0) {
      setLoading(false);
      return;
    }

    Promise.all(fetches)
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [leadId, userId, instagramUserId, phoneNumber, companyName, companyPhone, repPhone, aircallNumberId, repAircallNumberId, token, isRep]);

  useEffect(() => {
    if (user?.role !== "admin") return;
    const controller = new AbortController();
    fetch(`${API_BASE}/api/chats/lead/${encodeURIComponent(leadId)}/customer-page-bot`, { headers: authHeaders(token), signal: controller.signal })
      .then((res) => {
        if (!res.ok) throw new Error(`Customer page bot HTTP ${res.status}`);
        return res.json();
      })
      .then((data) => {
        setPageBotCustomer(data.customer || []);
        setPageBotRep(data.rep || []);
      })
      .catch((reason) => { if (!controller.signal.aborted) setPageBotError(reason instanceof Error ? reason.message : "Could not load the customer page bot chat"); });
    return () => controller.abort();
  }, [leadId, token, user?.role]);

  // Combine conversation messages + SMS (tagged with platform)
  const allMessages: Message[] = [
    ...messages,
    ...companySmsMessages.map((m) => ({
      ...m,
      platform: "messages",
      role: m.direction === "received" ? "user" : "agent",
    })),
    ...repSmsMessages.map((m) => ({
      ...m,
      platform: "messages",
      role: m.direction === "received" ? "user" : "agent",
    })),
    ...companyCalls,
    ...repCalls,
    ...pageBotCustomer,
    ...pageBotRep,
  ];

  // Auto-select first tab with data (only once)
  useEffect(() => {
    if (tabPickedRef.current) return;
    if (allMessages.length > 0) {
      const platforms = new Set(allMessages.map((m) => m.platform?.toLowerCase()));
      const firstWithData = TABS.find((t) => platforms.has(t.key));
      if (firstWithData) {
        setActiveTab(firstWithData.key);
        tabPickedRef.current = true;
      }
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages, companySmsMessages, repSmsMessages, companyCalls, repCalls, pageBotCustomer, pageBotRep]);

  const selectedSmsMessages = smsNumberTab === "company" ? companySmsMessages : repSmsMessages;
  const filtered = activeTab === "messages"
    ? selectedSmsMessages.map((m) => ({
        ...m,
        platform: "messages",
        role: m.direction === "received" ? "user" : "agent",
      }))
    : activeTab === "calls"
      ? (callNumberTab === "company" ? companyCalls : repCalls)
    : activeTab === "customer_page_bot"
      ? (pageBotTab === "customer" ? pageBotCustomer : pageBotRep)
    : allMessages.filter((m) => (m.platform?.toLowerCase() || "") === activeTab);

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const list = messageListRef.current;
      if (list) list.scrollTop = list.scrollHeight;
    });
    return () => cancelAnimationFrame(frame);
  }, [activeTab, smsNumberTab, callNumberTab, pageBotTab, filtered.length, loading]);

  if (loading)
    return <p style={{ padding: 16, color: "#888" }}>Loading messages…</p>;
  if (error)
    return <p style={{ padding: 16, color: "red" }}>Error: {error}</p>;

  const attachments = Array.from(new Map(filtered.flatMap(message => message.attachments || [])
    .filter(attachment => /^https?:\/\//i.test(attachmentUrl(attachment)))
    .map(attachment => [attachmentUrl(attachment), attachment])).values());

  async function downloadAllAttachments() {
    if (downloading) return;
    setDownloading(true);
    setDownloadNotice("");
    let failed = 0;
    for (const [index, attachment] of attachments.entries()) {
      setDownloadNotice(`Preparing attachment ${index + 1} of ${attachments.length}...`);
      try {
        const response = await fetch(attachmentUrl(attachment));
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const blob = await response.blob();
        const extension = ({ "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "video/mp4": "mp4", "video/quicktime": "mov", "application/pdf": "pdf" } as Record<string, string>)[blob.type.split(";")[0]];
        const filename = new URL(attachmentUrl(attachment)).pathname.split("/").pop() || "attachment";
        const objectUrl = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = objectUrl;
        link.download = `${activeTab}-${index + 1}-${extension ? `attachment.${extension}` : filename}`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60000);
      } catch {
        failed += 1;
      }
    }
    setDownloadNotice(failed
      ? `${failed} of ${attachments.length} attachments could not be downloaded. The source may have expired or blocked downloads.`
      : `Downloads started for ${attachments.length} attachments. Allow multiple downloads if your browser asks.`);
    setDownloading(false);
  }

  // Disconnect clears the lead's id for the channel; its messages leave the lead's chat.
  async function disconnectChat(channel: "messenger" | "instagram") {
    const clientId = channel === "messenger" ? messengerId : instagramId;
    setDisconnecting(true); setConnectionError("");
    try {
      const response = await fetch(`${API_BASE}/api/communication-associations`, {
        method: "DELETE", headers: { ...authHeaders(token), "Content-Type": "application/json" },
        body: JSON.stringify({ channel, client_identifier: clientId, company_identifier: "", lead_id: leadId }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || "Could not disconnect chat");
      setMessages(previous => previous.filter(message => message.user_id !== clientId));
      if (channel === "messenger") setMessengerId(""); else setInstagramId("");
    } catch (reason) { setConnectionError(reason instanceof Error ? reason.message : "Could not disconnect chat"); }
    finally { setDisconnecting(false); }
  }

  // Count per platform for badge
  // The Facebook Inbox link: the base URL and the lead's Facebook ID.
  const messengerInboxLinks = messengerId ? [`https://www.facebook.com/latest/${encodeURIComponent(messengerId)}`] : [];

  const counts: Record<string, number> = {};
  for (const m of allMessages) {
    const p = m.platform?.toLowerCase() || "";
    counts[p] = (counts[p] || 0) + 1;
  }
  if (emailsLoaded.current !== leadId) counts.email = emailCount;

  // Determine if reply is possible on the active tab
  const canReply =
    (activeTab === "messenger" && !!messengerId) ||
    (activeTab === "messages" && !!phoneNumber && !!(smsNumberTab === "company" ? aircallNumberId : repAircallNumberId));

  // Replies go from the page the lead's Messenger chat is on.
  const messengerPageId = messages.find((m) => m.platform === "messenger" && m.user_id === messengerId && m.page_id)?.page_id || "";

  // A picked template fills the reply box (asking first when it already has text), ready to edit and send.
  const pickTemplate = (text: string) => {
    if (replyText.trim() && replyText !== text && !window.confirm("Replace the message you are writing with this template?")) return;
    setReplyText(text);
    setTemplatesOpen(false);
    // Focused during the tap itself (an iPhone opens the keyboard only then); the caret goes to the end once filled.
    replyBoxRef.current?.focus();
    requestAnimationFrame(() => replyBoxRef.current?.setSelectionRange(text.length, text.length));
  };

  const toggleTemplates = async () => {
    if (templatesOpen) { setTemplatesOpen(false); return; }
    setTemplatesOpen(true);
    setTemplates(null);
    setTemplatesError("");
    try {
      const res = await fetch(`${API_BASE}/api/leads/${encodeURIComponent(leadId)}/message-templates`, { headers: authHeaders(token) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { items?: { id: string; name: string; text: string }[] };
      setTemplates(Array.isArray(data.items) ? data.items : []);
    } catch (err: unknown) {
      setTemplatesError(err instanceof Error ? err.message : "Could not load templates");
    }
  };

  const handleSendReply = async () => {
    if (!replyText.trim() || sending) return;
    setSending(true);
    try {
      const body: Record<string, string> = { message: replyText.trim() };
      if (activeTab === "messages") {
        body.aircall_number_id = smsNumberTab === "company" ? aircallNumberId : repAircallNumberId;
      } else {
        body.page_id = messengerPageId;
      }
      const endpoint = activeTab === "messages"
        ? `${API_BASE}/api/sms/${encodeURIComponent(phoneNumber)}`
        : `${API_BASE}/api/meta/messenger/${encodeURIComponent(messengerId)}`;
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { ...authHeaders(token), "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      // The reply shows when the saved message comes back live (useRealtimeUpdates above).
      setReplyText("");
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Send failed";
      alert(`Failed to send: ${message}`);
    } finally {
      setSending(false);
    }
  };

  return (
    <div>
      {composer && <EmailComposer leadId={leadId} token={token} to={composer.to} subject={composer.subject} replyTo={composer.replyTo}
        leadFiles={leadFiles} leadFilesLoading={leadFilesLoading} onLoadLeadFiles={onLoadLeadFiles}
        onClose={() => setComposer(null)} onSent={(email) => { setMessages((previous) => [...previous, email]); setComposer(null); }} />}
      {connectChannel && <ConnectChatModal leadId={leadId} channel={connectChannel} token={token} onClose={() => setConnectChannel(null)} onConnected={(client, history, company) => {
        // The chat's id replaces the lead's id for the channel: the replaced chat's messages leave the lead's chat.
        const replaced = connectChannel === "messenger" ? messengerId : instagramId;
        const kept = connectChannel === "messenger" ? instagramId : messengerId;
        setMessages(previous => [
          ...previous.filter(message => !(replaced && replaced !== kept && message.user_id === replaced) && message.user_id !== client),
          ...history.map(message => ({ ...message, text: message.text || "", message_id: message.message_id || `${message.timestamp}`, user_id: client, page_id: company, platform: connectChannel })),
        ]);
        if (connectChannel === "messenger") setMessengerId(client); else setInstagramId(client);
        setConnectChannel(null);
      }} />}
      {(user?.role === "admin" || isRep) && (activeTab === "messenger" || activeTab === "instagram") && (() => {
        // Connection switch: on = the lead has a chat id for the channel. Turning it on opens the chat picker; turning it off disconnects.
        const channel = activeTab;
        const connectedId = channel === "messenger" ? messengerId : instagramId;
        const name = channel === "messenger" ? "Messenger" : "Instagram";
        return <div className="crm-chat-link-row">
          <ToggleSwitch checked={!!connectedId} disabled={disconnecting}
            title={connectedId ? `Connected to ${connectedId}. Click to disconnect.` : `Click to connect a ${name} chat.`}
            onChange={() => { if (connectedId) void disconnectChat(channel); else setConnectChannel(channel); }}
            label={disconnecting ? "Disconnecting..." : connectedId ? `${name} connected` : `${name} not connected`} />
          {connectedId && <button type="button" className="crm-chat-link-change" disabled={disconnecting} onClick={() => setConnectChannel(channel)}>Change chat</button>}
        </div>;
      })()}
      {connectionError && <p role="alert">{connectionError}</p>}
      {/* Tabs */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 0, borderBottom: "2px solid #e0e0e0", marginBottom: 0 }}>
        {TABS.filter((tab) => tab.key !== "customer_page_bot" || user?.role === "admin").map((tab) => {
          const count = counts[tab.key] || 0;
          const isActive = activeTab === tab.key;
          return (
            <button className="slds-button"
              key={tab.key}
              onClick={() => { setActiveTab(tab.key); setTemplatesOpen(false); }}
              style={{
                padding: "10px 20px",
                border: "none",
                borderBottom: isActive ? "2px solid #1976d2" : "2px solid transparent",
                marginBottom: -2,
                background: "none",
                cursor: "pointer",
                fontSize: 14,
                fontWeight: isActive ? 600 : 400,
                color: isActive ? "#1976d2" : "#666",
              }}
            >
              {tab.label}
              {count > 0 && (
                <span
                  style={{
                    marginLeft: 6,
                    fontSize: 11,
                    background: isActive ? "#1976d2" : "#ccc",
                    color: "#fff",
                    borderRadius: 10,
                    padding: "1px 7px",
                  }}
                >
                  {count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {activeTab === "messages" && !isRep && (
        <div style={{ display: "flex", gap: 8, padding: "10px 12px", border: "1px solid #e0e0e0", borderTop: "none", background: "#fff" }}>
          <button className="slds-button"
            type="button"
            onClick={() => setSmsNumberTab("company")}
            style={{
              padding: "7px 14px", borderRadius: 6,
              border: smsNumberTab === "company" ? "1px solid #1976d2" : "1px solid #ccc",
              background: smsNumberTab === "company" ? "#e3f2fd" : "#fff",
              color: smsNumberTab === "company" ? "#1976d2" : "#555",
              fontWeight: smsNumberTab === "company" ? 600 : 400, cursor: "pointer",
            }}
          >
            Company Number ({companySmsMessages.length})
          </button>
          <button className="slds-button"
            type="button"
            onClick={() => setSmsNumberTab("rep")}
            disabled={!repAircallNumberId}
            style={{
              padding: "7px 14px", borderRadius: 6,
              border: smsNumberTab === "rep" ? "1px solid #1976d2" : "1px solid #ccc",
              background: smsNumberTab === "rep" ? "#e3f2fd" : "#fff",
              color: !repAircallNumberId ? "#aaa" : smsNumberTab === "rep" ? "#1976d2" : "#555",
              fontWeight: smsNumberTab === "rep" ? 600 : 400,
              cursor: repAircallNumberId ? "pointer" : "default",
            }}
          >
            Assigned Rep Number ({repSmsMessages.length})
          </button>
        </div>
      )}

      {activeTab === "calls" && !isRep && (
        <div style={{ display: "flex", gap: 8, padding: "10px 12px", border: "1px solid #e0e0e0", borderTop: "none", background: "#fff" }}>
          <button className="slds-button" type="button" onClick={() => setCallNumberTab("company")} style={{ padding: "7px 14px", borderRadius: 6, border: callNumberTab === "company" ? "1px solid #1976d2" : "1px solid #ccc", background: callNumberTab === "company" ? "#e3f2fd" : "#fff", color: callNumberTab === "company" ? "#1976d2" : "#555", fontWeight: callNumberTab === "company" ? 600 : 400, cursor: "pointer" }}>Company Number ({companyCalls.length})</button>
          <button className="slds-button" type="button" onClick={() => setCallNumberTab("rep")} disabled={!repPhone} style={{ padding: "7px 14px", borderRadius: 6, border: callNumberTab === "rep" ? "1px solid #1976d2" : "1px solid #ccc", background: callNumberTab === "rep" ? "#e3f2fd" : "#fff", color: !repPhone ? "#aaa" : callNumberTab === "rep" ? "#1976d2" : "#555", fontWeight: callNumberTab === "rep" ? 600 : 400, cursor: repPhone ? "pointer" : "default" }}>Assigned Rep Number ({repCalls.length})</button>
        </div>
      )}

      {activeTab === "customer_page_bot" && (
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8, padding: "10px 12px", border: "1px solid #e0e0e0", borderTop: "none", background: "#fff" }}>
          <button className="slds-button" type="button" onClick={() => setPageBotTab("customer")} style={{ padding: "7px 14px", borderRadius: 6, border: pageBotTab === "customer" ? "1px solid #1976d2" : "1px solid #ccc", background: pageBotTab === "customer" ? "#e3f2fd" : "#fff", color: pageBotTab === "customer" ? "#1976d2" : "#555", fontWeight: pageBotTab === "customer" ? 600 : 400, cursor: "pointer" }}>Customer ({pageBotCustomer.length})</button>
          <button className="slds-button" type="button" onClick={() => setPageBotTab("rep")} style={{ padding: "7px 14px", borderRadius: 6, border: pageBotTab === "rep" ? "1px solid #1976d2" : "1px solid #ccc", background: pageBotTab === "rep" ? "#e3f2fd" : "#fff", color: pageBotTab === "rep" ? "#1976d2" : "#555", fontWeight: pageBotTab === "rep" ? 600 : 400, cursor: "pointer" }}>Rep ({pageBotRep.length})</button>
          <span style={{ fontSize: 12, color: "#64748b" }}>Chat with the assistant on the customer page. Read-only.</span>
          {pageBotError && <span role="alert" style={{ fontSize: 12, color: "#ba0517" }}>{pageBotError}</span>}
        </div>
      )}

      {/* External link bar — sticky above messages */}
      {(activeTab === "messenger" || activeTab === "instagram") && (
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 16, padding: "8px 12px", background: "#e3f2fd", border: "1px solid #e0e0e0", borderTop: "none", fontSize: 13 }}>
          {activeTab === "messenger" && messengerInboxLinks.map((url, index) => <a key={url} href={url} target="_blank" rel="noopener noreferrer" style={{ color: "#1976d2", fontWeight: 600 }}>
            Open in Facebook Inbox{messengerInboxLinks.length > 1 ? ` (${index + 1})` : ""} →
          </a>)}
          {/* The lead's chat switch: on, each Messenger and Instagram message from the customer goes to the chat. */}
          <span style={{ marginLeft: "auto", display: "inline-flex", alignItems: "center", gap: 8 }}>
            {chatSwitchError && <span role="alert" style={{ fontSize: 12, color: "#ba0517" }}>{chatSwitchError}</span>}
            <ToggleSwitch checked={chatEnabled} disabled={chatSwitchSaving} onChange={() => void toggleMessengerChat()}
              title={chatEnabled ? "Messenger and Instagram messages go to the chat. Click to turn it off." : "Messenger and Instagram messages do not go to the chat. Click to turn it on."}
              label={chatEnabled ? "Chat on" : "Chat off"} />
          </span>
        </div>
      )}

      {attachments.length > 0 && (
        <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", padding: "8px 12px", border: "1px solid #e0e0e0", borderTop: "none" }}>
          <button type="button" className="slds-button slds-button_neutral" disabled={downloading} onClick={() => void downloadAllAttachments()}>
            {downloading ? "Downloading..." : `Download all attachments (${attachments.length})`}
          </button>
          {downloadNotice && <span role="status" style={{ fontSize: 12 }}>{downloadNotice}</span>}
        </div>
      )}

      {activeTab === "email" && (
        <div style={{ display: "flex", justifyContent: "flex-end", padding: "8px 12px", border: "1px solid #e0e0e0", borderTop: "none" }}>
          <button type="button" className="slds-button slds-button_brand" disabled={!leadEmail.trim()}
            title={leadEmail.trim() ? undefined : "This lead has no email address"}
            onClick={() => setComposer({ to: leadEmail.trim(), subject: "", replyTo: null })}>New email</button>
        </div>
      )}

      {/* Messages */}
      <div
        ref={messageListRef}
        className="chat-message-list"
        style={{
          maxHeight: 500,
          overflowY: "auto",
          border: "1px solid #e0e0e0",
          borderTop: "none",
          borderRadius: "0 0 8px 8px",
          padding: 16,
          background: "#f9f9f9",
        }}
      >
        {filtered.length === 0 ? (
          <p style={{ color: "#888", textAlign: "center", padding: 24 }}>
            No {TABS.find((t) => t.key === activeTab)?.label} records.
          </p>
        ) : (
          filtered.map((msg, i) => {
            const isClient = msg.role === "user" || msg.direction === "received";
            // In the rep's chat with the assistant, the person writing is the rep.
            const senderName = isClient
              ? (activeTab === "customer_page_bot" && pageBotTab === "rep" ? "Rep" : userName)
              : msg.sales_name || (msg.role ? msg.role.charAt(0).toUpperCase() + msg.role.slice(1) : "Agent");
            // If timestamp < 1e12, it's in seconds — convert to ms
            const tsMs = msg.timestamp < 1e12 ? msg.timestamp * 1000 : msg.timestamp;
            const ts = new Date(tsMs).toLocaleString("en-US", {
              month: "short",
              day: "numeric",
              hour: "2-digit",
              minute: "2-digit",
            });

            return (
              <div
                key={msg.message_id || i}
                style={{
                  display: "flex",
                  flexDirection: "column",
                  alignItems: isClient ? "flex-start" : "flex-end",
                  marginBottom: 12,
                }}
              >
                <div
                  style={{
                    fontSize: 11,
                    color: "#888",
                    marginBottom: 2,
                    paddingLeft: isClient ? 8 : 0,
                    paddingRight: isClient ? 0 : 8,
                  }}
                >
                  {senderName} · {ts}<ReplyStatus status={msg.send_status} error={msg.send_error} />
                </div>
                <div
                  style={{
                    maxWidth: "75%",
                    padding: "10px 14px",
                    borderRadius: 12,
                    background: isClient ? "#e3f2fd" : "#e8f5e9",
                    border: isClient ? "1px solid #bbdefb" : "1px solid #c8e6c9",
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                    fontSize: 14,
                    lineHeight: 1.5,
                  }}
                >
                  {activeTab === "calls" ? <><strong>{String(msg.direction || "").toLowerCase() === "inbound" ? "Inbound call" : "Outbound call"}</strong><div style={{ color: "#64748b", fontSize: 12 }}>{msg.answered ? "Answered" : "Not answered"}{msg.reason ? ` · ${msg.reason}` : ""}</div></> : <>{msg.text ? <div>{msg.text}</div> : null}<MessageAttachments attachments={msg.attachments} /></>}
                </div>
                {activeTab === "email" && (
                  <button type="button" className="slds-button" style={{ fontSize: 12, marginTop: 2 }}
                    onClick={() => setComposer({ to: isClient && msg.from_address ? msg.from_address : leadEmail.trim(),
                      subject: /^re:/i.test(msg.subject || "") ? msg.subject || "" : `Re: ${msg.subject || ""}`.trim(), replyTo: msg.message_id })}>Reply</button>
                )}
              </div>
            );
          })
        )}
        <div ref={bottomRef} />
      </div>

      {/* Reply input */}
      {canReply && (
        <div ref={composerRef} style={{ position: "relative", display: "flex", flexDirection: "column", gap: 8, padding: "12px 0", borderTop: "1px solid #e0e0e0" }}>
          {templatesOpen && (
            <div role="listbox" aria-label="Message templates" style={{ position: "absolute", left: 0, right: 0, bottom: "100%", marginBottom: 4, maxHeight: 280, overflowY: "auto", background: "#fff", border: "1px solid #d8dde6", borderRadius: 8, boxShadow: "0 6px 18px rgba(15,23,42,.12)", zIndex: 5 }}>
              {templatesError ? <div style={{ padding: 12, fontSize: 13, color: "#ba0517" }}>{templatesError}</div>
                : templates === null ? <div style={{ padding: 12, fontSize: 13, color: "#64748b" }}>Loading templates...</div>
                : templates.length === 0 ? <div style={{ padding: 12, fontSize: 13, color: "#64748b" }}>No templates yet. An admin can add them in Settings, Message templates.</div>
                : templates.map((template) => (
                  <button key={template.id} type="button" role="option" aria-selected={false}
                    onClick={() => pickTemplate(template.text)}
                    style={{ display: "block", width: "100%", textAlign: "left", padding: "10px 12px", border: "none", borderBottom: "1px solid #eef1f5", background: "#fff", cursor: "pointer" }}>
                    <span style={{ display: "block", fontSize: 13, fontWeight: 600, color: "#0f172a" }}>{template.name}</span>
                    <span style={{ display: "block", fontSize: 12, color: "#64748b", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{template.text}</span>
                  </button>
                ))}
            </div>
          )}
          <textarea
            value={replyText}
            onChange={(e) => setReplyText(e.target.value)}
            // As in messaging apps: on a computer Enter sends and Shift+Enter breaks the line; on a touch screen Enter
            // breaks the line and the Send button sends. Enter while a keyboard is composing a word only finishes it.
            onKeyDown={(e) => {
              if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || touchScreen) return;
              e.preventDefault();
              handleSendReply();
            }}
            placeholder={`Reply via ${activeTab === "messages" ? "SMS" : "Messenger"}…`}
            disabled={sending}
            ref={replyBoxRef}
            rows={3}
            style={{
              width: "100%",
              minWidth: 0,
              padding: "10px 14px",
              borderRadius: 8,
              border: "1px solid #ccc",
              fontSize: touchScreen ? 16 : 14,
              fontFamily: "inherit",
              lineHeight: 1.4,
              resize: "none",
              overflowY: "auto",
              boxSizing: "border-box",
              outline: "none",
            }}
          />
          {/* The text box takes the whole width; its actions sit under it. */}
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
            <button type="button" className="slds-button" onClick={() => void toggleTemplates()} aria-expanded={templatesOpen} title="Insert a template"
              style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "10px 12px", borderRadius: 8, border: "1px solid #ccc", background: templatesOpen ? "#e3f2fd" : "#fff", color: "#1976d2", fontSize: 13, fontWeight: 600, cursor: "pointer" }}>
              <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" /><path d="M14 3v6h6M8 13h8M8 17h5" /></svg>
              Templates
            </button>
            <button className="slds-button"
              onClick={handleSendReply}
              disabled={sending || !replyText.trim()}
              style={{
                padding: "10px 20px",
                borderRadius: 8,
                border: "none",
                background: sending || !replyText.trim() ? "#ccc" : "#1976d2",
                color: "#fff",
                fontSize: 14,
                fontWeight: 600,
                cursor: sending || !replyText.trim() ? "default" : "pointer",
              }}
            >
              {sending ? "Sending…" : "Send"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
