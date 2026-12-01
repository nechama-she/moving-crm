// A meeting's time as the Meetings Calendar and the meeting notices show it: the scheduled time, else the requested
// window (such as "Nov 30, 2026, 4:00 PM - 6:00 PM"), else the request's first line.
export type MeetingTime = { availability: string; scheduled_at?: string | null };

export function requestDates(meeting: MeetingTime) {
  return meeting.availability.match(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z/g) || [];
}

export function appointment(meeting: MeetingTime) {
  const dates = requestDates(meeting);
  if (meeting.scheduled_at) return new Date(meeting.scheduled_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  if (dates.length) {
    const start = new Date(dates[0]!);
    return `${start.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}${dates[1] ? ' - ' + new Date(dates[1]).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : ''}`;
  }
  return meeting.availability.split(';')[0] || '—';
}
