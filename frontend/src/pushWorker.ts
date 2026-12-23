/// <reference lib="webworker" />
import { noticesOf } from "./notices";

// Runs on the phone by itself, with the CRM closed too: shows each notice the server sends (backend/phone_push.py).
// Built as /push-worker.js (vite.config.ts).
declare const self: ServiceWorkerGlobalScope;

self.addEventListener("push", (event) => {
  const notices = event.data ? noticesOf(event.data.json()) : [];
  event.waitUntil(Promise.all(notices.map((notice) => {
    // renotify: a newer notice in place of the one before still sounds.
    const options: NotificationOptions & { renotify: boolean } = {
      body: [notice.line, notice.jobNumber && `Job ${notice.jobNumber}`].filter(Boolean).join("\n"),
      tag: notice.key, renotify: true, data: notice.to,
    };
    return self.registration.showNotification(notice.client || "Unnamed lead", options);
  })));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const to = event.notification.data as string;
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async (pages) => {
    // Not a customer's page (/move/...), which can be open on the same phone.
    const page = pages.find((item) => !new URL(item.url).pathname.startsWith("/move/"));
    if (!page) return self.clients.openWindow(to);
    page.postMessage({ notificationTo: to });
    return page.focus();
  }));
});
