import { useEffect, useRef, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import './MainNavigation.css';

type Item = { label: string; to: string };
type Group = { label: string; items: Item[] };
const item = (label: string, to: string): Item => ({ label, to });

export default function MainNavigation({ role, mobile = false }: { role?: string; mobile?: boolean }) {
  const { pathname } = useLocation();
  const [open, setOpen] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => setOpen(null), [pathname]);
  useEffect(() => {
    const close = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(null); };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, []);
  const admin = role === 'admin', dispatch = role === 'dispatch', foreman = role === 'foreman', rep = role === 'sales_rep';
  const groups: Group[] = foreman ? [] : [
    ...(!dispatch ? [{ label: 'Sales', items: [
      ...(admin ? [item('Communications', '/chats')] : []),
      ...(admin || rep ? [item('Sales Work Queue', '/sales-work-queue')] : []),
      ...(admin ? [item('Pending Duplications', '/pending-duplications'), item('Outreach', '/outreach')] : []),
    ] }] : []),
    { label: 'Calendars', items: [
      item('Sales Calendar', '/sales-calendar'),
      ...(admin ? [item('Meetings Calendar', '/walkthrough-requests')] : []),
      ...(admin || dispatch ? [item('Dispatch Calendar', '/dispatch')] : []),
    ] },
    { label: 'Reports', items: [
      ...(admin ? [item('Booking Percentage', '/reports/booking-percentage'), item('Customer Page Bookings', '/reports/customer-page-bookings'), item('Stats', '/stats')] : []),
      ...(admin || rep ? [item('Leads report', '/reports/leads')] : []),
      item('Sales Performance', '/sales-performance'),
    ] },
  ].filter(group => group.items.length);
  const active = (to: string) => pathname === to || (to !== '/' && pathname.startsWith(to + '/'));
  const settingsActive = pathname.startsWith('/settings') || ['/admin-users', '/system-users', '/sales-reps', '/dispatch-users', '/foremen', '/assign-period', '/auto-assign-tracker', '/change-password'].includes(pathname);
  const link = (entry: Item) => <NavLink key={entry.to} to={entry.to} end={entry.to === '/'} className={entry.to === '/settings' ? (settingsActive ? 'active' : '') : undefined} onClick={() => setOpen(null)}>{entry.label}</NavLink>;
  return <div ref={root} className={`grouped-navigation ${mobile ? 'grouped-navigation-mobile' : ''}`} onKeyDown={event => {
    if (event.key === 'Escape') { root.current?.querySelector<HTMLButtonElement>('[aria-expanded="true"]')?.focus(); setOpen(null); }
  }}>
    {!dispatch && link(foreman ? item('My Jobs', '/dispatch') : item('Leads', '/'))}
    {groups.map(group => <div className="navigation-group" key={group.label}>
      {mobile ? <h3>{group.label}</h3> : <button type="button" className={["slds-button", group.items.some(entry => active(entry.to)) ? 'active' : ''].filter(Boolean).join(" ")} aria-expanded={open === group.label} aria-controls={`navigation-${group.label}`} onClick={() => setOpen(open === group.label ? null : group.label)}>{group.label}<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m3 4.5 3 3 3-3"/></svg></button>}
      {(mobile || open === group.label) && <div id={mobile ? undefined : `navigation-${group.label}`} className="navigation-group-links">{group.items.map(link)}</div>}
    </div>)}
    {!dispatch && !foreman && !rep && link(item('Pricing', '/pricing'))}
    {!rep && link(item('Settings', '/settings'))}
  </div>;
}
