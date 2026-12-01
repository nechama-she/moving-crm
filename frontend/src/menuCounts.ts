// The numbers on the side menu, for admins: Requested meetings and New leads. Set when the CRM opens (from /me), and
// again after a live update says one of them changed.
import { useSyncExternalStore } from "react";
import { API_BASE } from "./apiConfig";

export type MenuCounts = { requested_meetings: number; new_leads: number };

let counts: MenuCounts = { requested_meetings: 0, new_leads: 0 };
const listeners = new Set<() => void>();

export function setMenuCounts(next: Partial<MenuCounts> | null | undefined) {
  counts = { requested_meetings: Number(next?.requested_meetings) || 0, new_leads: Number(next?.new_leads) || 0 };
  listeners.forEach((listener) => listener());
}

// Reads them again (after a live update).
export function refreshMenuCounts(headers: Record<string, string>) {
  fetch(`${API_BASE}/api/auth/menu-counts`, { headers })
    .then((res) => res.ok ? res.json() : null)
    .then((data) => { if (data) setMenuCounts(data); })
    .catch(() => undefined);
}

export function useMenuCounts(): MenuCounts {
  return useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  }, () => counts);
}
