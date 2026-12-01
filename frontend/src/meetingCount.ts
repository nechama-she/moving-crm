// The number of Requested meetings on the side menu's Meetings: set when the CRM opens (from /me), and again after a
// live update says a meeting changed.
import { useSyncExternalStore } from "react";

let count = 0;
const listeners = new Set<() => void>();

export function setRequestedMeetings(next: number) {
  count = next;
  listeners.forEach((listener) => listener());
}

export function useRequestedMeetings() {
  return useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  }, () => count);
}
