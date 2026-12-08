import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { API_BASE } from "./apiConfig";
import { authHeaders, useAuth } from "./AuthContext";
import { browserPricingLocation } from "./googlePlaces";

type Stop = { job_id: string; lead_id: string; number: string; client: string; kind: "pickup" | "delivery"; address: string; cuft: number; date: string; load: number };
type Trip = { id: string; number: number; miles: number; leave: string; back: string; problems: string[]; stops: Stop[] };
type MoveRow = { job_id: string; lead_id: string; number: string; client: string; cuft: number; pickup: string; delivery: string; window_start: string; window_end: string; reason: string };
type Data = { capacity: number; office_address: string; maps_key: string; unknown_addresses: string[]; trips: Trip[]; semi: MoveRow[]; unplanned: MoveRow[]; incomplete: MoveRow[] };

const shortDate = (value: string) => value ? new Date(value + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "";

// Dispatch > Long distance trips: the company's 26 ft trucks' loops out of its office and back, planned from its
// upcoming long distance moves. Leads and jobs are only read; the trips are kept apart.
export default function LongDistanceTripsPage() {
  const { token, user } = useAuth();
  const [companies, setCompanies] = useState<{ id: string; name: string }[]>([]);
  const [companyId, setCompanyId] = useState(() => localStorage.getItem("ld-trips.company") || "");
  const [data, setData] = useState<Data | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    fetch(`${API_BASE}/api/companies/mine`, { headers: authHeaders(token) })
      .then((res) => res.ok ? res.json() : [])
      .then((rows: { id: string; name: string }[]) => {
        setCompanies(rows);
        setCompanyId((current) => rows.some((row) => row.id === current) ? current : rows[0]?.id || "");
      });
  }, [token]);

  const call = useCallback(async (path: string, init?: RequestInit) => {
    const res = await fetch(`${API_BASE}/api/dispatch-trips${path}`, { ...init, headers: { "Content-Type": "application/json", ...authHeaders(token) } });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
    return body;
  }, [token]);

  // The trips; addresses not on the map yet are looked up first (once each), then the trips are read again.
  const load = useCallback(async () => {
    if (!companyId) return;
    setError("");
    try {
      let next = await call(`?company_id=${encodeURIComponent(companyId)}`) as Data;
      if (next.unknown_addresses.length && next.maps_key) {
        setBusy(`Finding ${next.unknown_addresses.length} addresses on the map...`);
        const items = [];
        for (const address of next.unknown_addresses) {
          try {
            const found = await browserPricingLocation(next.maps_key, address);
            items.push({ address, latitude: found.latitude, longitude: found.longitude });
          } catch { /* Not found: the move waits under "Can't plan". */ }
        }
        if (items.length) {
          await call("/locations", { method: "POST", body: JSON.stringify({ items }) });
          next = await call(`?company_id=${encodeURIComponent(companyId)}`) as Data;
        }
      }
      setData(next);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load the trips");
    } finally {
      setBusy("");
    }
  }, [call, companyId]);

  useEffect(() => { if (companyId) { localStorage.setItem("ld-trips.company", companyId); void load(); } }, [companyId, load]);

  async function act(label: string, path: string, body: object, method = "POST") {
    setBusy(label);
    setError("");
    try {
      setData(await call(path, { method, body: JSON.stringify(body) }) as Data);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Something went wrong");
    } finally {
      setBusy("");
    }
  }

  const moveTo = (jobId: string, to: string) => void act("Saving...", `/jobs/${encodeURIComponent(jobId)}`, { company_id: companyId, to }, "PUT");

  function moveSelect(jobId: string, current: string) {
    return (
      <select value={current} disabled={!!busy} aria-label="Move to" onChange={(event) => moveTo(jobId, event.target.value)}
        style={{ fontSize: 12, padding: "3px 4px", border: "1px solid #cbd5e1", borderRadius: 4 }}>
        {current === "" ? <option value="">Not planned</option> : null}
        {(data?.trips || []).map((trip) => <option key={trip.id} value={trip.id}>Truck {trip.number}</option>)}
        <option value="new">New truck</option>
        <option value="semi">Semi</option>
        {current !== "" ? <option value="">Not planned</option> : null}
      </select>
    );
  }

  const card = { background: "#fff", border: "1px solid #dbe4ef", borderRadius: 10, marginBottom: 14, overflow: "hidden" } as const;
  const cell = { padding: "7px 10px", borderTop: "1px solid #eef2f7", fontSize: 13, verticalAlign: "top" as const };
  const moveTable = (rows: MoveRow[], current: string, reason: boolean) => (
    <div style={{ overflowX: "auto" }}>
      <table style={{ width: "100%", borderCollapse: "collapse" }}>
        <tbody>
          {rows.map((row) => (
            <tr key={row.job_id}>
              <td style={cell}><Link to={`/leads/${row.lead_id}`}>{row.client || "Unnamed"}</Link><div style={{ color: "#64748b", fontSize: 11 }}>{row.number}</div></td>
              <td style={cell}>{row.pickup} → {row.delivery}</td>
              <td style={{ ...cell, whiteSpace: "nowrap" }}>{shortDate(row.window_start)}{row.window_end !== row.window_start ? ` – ${shortDate(row.window_end)}` : ""}</td>
              <td style={{ ...cell, whiteSpace: "nowrap" }}>{Math.round(row.cuft)} cu ft</td>
              {reason ? <td style={{ ...cell, color: "#b45309" }}>{row.reason}</td> : null}
              {current !== "incomplete" ? <td style={cell}>{moveSelect(row.job_id, current)}</td> : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  return (
    <div style={{ padding: "20px 24px", maxWidth: 1200, boxSizing: "border-box" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 4 }}>
        <h1 style={{ fontSize: 20, color: "#032d60", margin: 0 }}>Long distance trips</h1>
        <select value={companyId} onChange={(event) => setCompanyId(event.target.value)} aria-label="Company"
          style={{ fontSize: 13, padding: "5px 8px", border: "1px solid #cbd5e1", borderRadius: 6 }}>
          {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
        </select>
        <button className="slds-button" type="button" disabled={!!busy || !data} onClick={() => void act("Planning...", "/plan", { company_id: companyId })}
          style={{ padding: "6px 14px", border: "1px solid #0176d3", borderRadius: 6, background: "#0176d3", color: "#fff", fontWeight: 600 }}>Plan trips</button>
        <button className="slds-button" type="button" disabled={!!busy || !data}
          onClick={() => { if (window.confirm("Plan every trip again from the beginning? Moves you put on a truck by hand are planned again too.")) void act("Planning...", "/plan", { company_id: companyId, start_over: true }); }}
          style={{ padding: "6px 14px", border: "1px solid #cbd5e1", borderRadius: 6, background: "#fff", fontWeight: 600 }}>Start over</button>
        {data ? (
          <label style={{ fontSize: 12, color: "#475569", display: "flex", alignItems: "center", gap: 6 }}>
            26 ft truck holds
            <input type="number" defaultValue={data.capacity} disabled={user?.role !== "admin" || !!busy} min={500} step={50} key={data.capacity}
              onBlur={(event) => { const value = Number(event.target.value); if (value && value !== data.capacity) void act("Saving...", "/capacity", { cuft: value }, "PUT").then(load); }}
              style={{ width: 80, fontSize: 12, padding: "3px 6px", border: "1px solid #cbd5e1", borderRadius: 4 }} /> cu ft
          </label>
        ) : null}
      </div>
      <p style={{ margin: "0 0 14px", color: "#64748b", fontSize: 13 }}>
        Loops out of the office{data?.office_address ? ` (${data.office_address})` : ""} and back. Each move is picked up in its pickup window and delivered within 15 days; nothing west of Chicago. Miles are estimates.
      </p>
      {busy ? <p role="status" style={{ color: "#0b5cab", fontSize: 13 }}>{busy}</p> : null}
      {error ? <p role="alert" style={{ color: "#ba0517", fontSize: 13 }}>{error}</p> : null}
      {data && !data.office_address ? <p role="alert" style={{ color: "#ba0517", fontSize: 13 }}>Set this company's office address in Companies first: the trucks start and end there.</p> : null}

      {(data?.trips || []).map((trip) => (
        <section key={trip.id} style={card}>
          <header style={{ display: "flex", gap: 16, alignItems: "baseline", flexWrap: "wrap", padding: "10px 12px", background: "#f8fafc" }}>
            <strong style={{ color: "#032d60" }}>Truck {trip.number}</strong>
            <span style={{ fontSize: 13, color: "#334155" }}>Leaves {shortDate(trip.leave)} · Back {shortDate(trip.back)}</span>
            <span style={{ fontSize: 13, color: "#334155" }}>{trip.miles.toLocaleString()} miles</span>
            <span style={{ fontSize: 13, color: "#334155" }}>{trip.stops.length / 2} moves</span>
          </header>
          {trip.problems.length ? <ul style={{ margin: 0, padding: "6px 12px 6px 30px", background: "#fff7ed", color: "#9a3412", fontSize: 12 }}>{trip.problems.map((problem) => <li key={problem}>{problem}</li>)}</ul> : null}
          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse" }}>
              <tbody>
                {trip.stops.map((stop) => (
                  <tr key={`${stop.job_id}-${stop.kind}`}>
                    <td style={{ ...cell, whiteSpace: "nowrap", width: 70 }}>{shortDate(stop.date)}</td>
                    <td style={{ ...cell, whiteSpace: "nowrap", width: 80, fontWeight: 700, color: stop.kind === "pickup" ? "#0b5cab" : "#15803d" }}>{stop.kind === "pickup" ? "Pickup" : "Drop-off"}</td>
                    <td style={cell}>{stop.address}</td>
                    <td style={cell}><Link to={`/leads/${stop.lead_id}`}>{stop.client || "Unnamed"}</Link><div style={{ color: "#64748b", fontSize: 11 }}>{stop.number}</div></td>
                    <td style={{ ...cell, whiteSpace: "nowrap" }}>{stop.kind === "pickup" ? "+" : "−"}{Math.round(stop.cuft)} cu ft</td>
                    <td style={{ ...cell, whiteSpace: "nowrap", color: "#475569" }}>On truck: {stop.load} / {Math.round(data?.capacity || 0)}</td>
                    <td style={cell}>{stop.kind === "pickup" ? moveSelect(stop.job_id, trip.id) : null}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}

      {data?.unplanned.length ? <section style={card}><header style={{ padding: "10px 12px", background: "#f8fafc" }}><strong>Not planned yet ({data.unplanned.length})</strong> <span style={{ fontSize: 12, color: "#64748b" }}>Click Plan trips</span></header>{moveTable(data.unplanned, "", false)}</section> : null}
      {data?.semi.length ? <section style={card}><header style={{ padding: "10px 12px", background: "#f8fafc" }}><strong>Semi ({data.semi.length})</strong></header>{moveTable(data.semi, "semi", true)}</section> : null}
      {data?.incomplete.length ? <section style={card}><header style={{ padding: "10px 12px", background: "#f8fafc" }}><strong>Can't plan ({data.incomplete.length})</strong></header>{moveTable(data.incomplete, "incomplete", true)}</section> : null}
      {data && !data.trips.length && !data.unplanned.length && !data.semi.length && !data.incomplete.length ? <p style={{ color: "#64748b", fontSize: 13 }}>No upcoming booked long distance moves.</p> : null}
    </div>
  );
}
