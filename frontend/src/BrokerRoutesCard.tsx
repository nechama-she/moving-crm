import { states, type PickupArea } from './PickupAreasCard';

// A broker's areas, in the company form: per area the move type, the pickup states, and the movers that get
// the broker's leads there.
export type BrokerRoute = { id: string; move_type: string; areas: PickupArea[]; mover_ids: string[] };

export default function BrokerRoutesCard({ routes, movers, disabled, onChange }: {
  routes: BrokerRoute[]; movers: { id: string; name: string }[]; disabled: boolean; onChange: (routes: BrokerRoute[]) => void;
}) {
  const update = (index: number, patch: Partial<BrokerRoute>) => onChange(routes.map((route, i) => i === index ? { ...route, ...patch } : route));
  return <div className="broker-routes">
    {routes.map((route, index) => <div className="broker-route" key={route.id || `new-${index}`}>
      <div className="broker-route-head">
        <label className="companies-field">
          Move type
          <select value={route.move_type} disabled={disabled} onChange={event => update(index, { move_type: event.target.value })}>
            <option value="All">Local and long distance</option>
            <option value="Local">Local</option>
            <option value="Long Distance">Long distance</option>
          </select>
        </label>
        <button className="companies-btn is-small is-danger" type="button" disabled={disabled} onClick={() => onChange(routes.filter((_, i) => i !== index))}>Remove area</button>
      </div>
      <div className="broker-route-states" role="group" aria-label="Pickup states">
        <span>Pickup states</span>
        {states.map(state => {
          const on = route.areas.some(area => area.state === state);
          return <button key={state} type="button" aria-pressed={on} disabled={disabled} className={on ? 'is-on' : undefined}
            onClick={() => update(index, { areas: on ? route.areas.filter(area => area.state !== state)
              : [...route.areas, { state, zip_codes: [] }].sort((x, y) => x.state.localeCompare(y.state)) })}>{state}</button>;
        })}
      </div>
      <fieldset className="broker-route-movers" disabled={disabled}>
        <legend>Movers</legend>
        {movers.map(mover => <label key={mover.id}>
          <input type="checkbox" checked={route.mover_ids.includes(mover.id)}
            onChange={event => update(index, { mover_ids: event.target.checked ? [...route.mover_ids, mover.id] : route.mover_ids.filter(id => id !== mover.id) })} />
          {mover.name}
        </label>)}
        {!movers.length && <p>No mover companies yet.</p>}
      </fieldset>
    </div>)}
    {!routes.length && <p className="broker-routes-empty">No areas yet.</p>}
    <button className="companies-btn is-small" type="button" disabled={disabled}
      onClick={() => onChange([...routes, { id: '', move_type: 'All', areas: [], mover_ids: [] }])}>Add area</button>
  </div>;
}
