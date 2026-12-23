import { API_BASE } from "./apiConfig";
import { authHeaders } from "./AuthContext";

// The CRM's notices as this phone's (or tablet's) own notifications, also when it is locked or the CRM is closed: the
// server sends them (backend/phone_push.py), pushWorker.ts shows them.
const isPhone = window.matchMedia("(pointer: coarse)").matches;
const canNotify = isPhone && "serviceWorker" in navigator && "Notification" in window && "PushManager" in window;

/** Gives the server this phone's address, once its user allowed notifications; again each time the CRM opens, which
 *  keeps it. */
export async function savePhone(token: string) {
  // An iPhone allows notifications only to a site added to the Home Screen as an app.
  if (isPhone && !document.querySelector("link[rel=manifest]")) {
    document.head.append(Object.assign(document.createElement("link"), { rel: "manifest", href: "/manifest.json" }));
  }
  if (!canNotify || Notification.permission !== "granted") return;
  try {
    await navigator.serviceWorker.register("/push-worker.js", { type: "module" });
    const { pushManager } = await navigator.serviceWorker.ready;
    const response = await fetch(`${API_BASE}/api/phone-notifications/key`, { headers: authHeaders(token) });
    if (!response.ok) throw new Error(`Key: ${response.status}`);
    const options = { userVisibleOnly: true, applicationServerKey: (await response.json()).key as string };
    const phone = await pushManager.subscribe(options).catch(async () => {
      // The phone holds an address made with an earlier key.
      await (await pushManager.getSubscription())?.unsubscribe();
      return pushManager.subscribe(options);
    });
    const saved = await fetch(`${API_BASE}/api/phone-notifications`, {
      method: "POST", headers: { ...authHeaders(token), "Content-Type": "application/json" }, body: JSON.stringify(phone),
    });
    if (!saved.ok) throw new Error(`Save: ${saved.status}`);
  } catch (error) { console.warn("Phone notifications are not on", error); }
}

/** Asks to allow notifications, the first time (browsers let a page ask only on a tap). */
export async function allowPhone(token: string) {
  if (canNotify && Notification.permission === "default" && await Notification.requestPermission() === "granted") await savePhone(token);
}

/** Signing out: this phone's address stops working, so the server drops it. */
export async function forgetPhone() {
  if (!canNotify) return;
  try {
    const worker = await navigator.serviceWorker.getRegistration();
    await (await worker?.pushManager.getSubscription())?.unsubscribe();
  } catch (error) { console.warn("Phone notifications are still on", error); }
}

// A tapped notification opens where it is handled: inside the open CRM, else (signed out) by loading the page.
const load = (to: string) => window.location.assign(to);
let open = load;
if (canNotify) navigator.serviceWorker.addEventListener("message", ({ data }) => { if (data?.notificationTo) open(data.notificationTo); });
export function onPhoneNotificationTap(go: (to: string) => void) {
  open = go;
  return () => { open = load; };
}
