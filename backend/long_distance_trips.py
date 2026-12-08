"""Long distance trips for a company's 26 ft trucks: loops out of its office and back, with as many of its upcoming
long distance moves picked up and dropped off along the way as fit.

Each move: picked up inside its pickup window (move date to pickup window end), dropped off no earlier than the
customer can receive it and within DELIVERY_DAYS of its pickup, never more than the truck holds on board. A move
bigger than a truck, or picked up or dropped off west of Chicago (WEST_LIMIT), goes on the Semi list. Miles: straight line between the saved locations times ROAD_FACTOR;
days: MILES_PER_DAY of driving and STOP_DAYS at each stop.

Leads and jobs are only read. The trips are their own tables (dispatch_trips, dispatch_trip_jobs) and the addresses'
map points theirs (trip_locations)."""
import json
import math
from dataclasses import dataclass, field
from datetime import date, timedelta

DELIVERY_DAYS = 15
ROAD_FACTOR = 1.2
MILES_PER_DAY = 500
STOP_DAYS = 0.5
DEFAULT_TRUCK_CUFT = 1700
# The trucks go no further west than Chicago (its longitude).
WEST_LIMIT = -87.7
TRUCK_SETTING = "dispatch_trips.truck_cuft"


@dataclass
class Move:
    job_id: str
    lead_id: str
    number: str
    client: str
    cuft: float
    pickup: str
    delivery: str
    window_start: date
    window_end: date
    earliest_delivery: date
    pickup_point: tuple | None = None
    delivery_point: tuple | None = None


@dataclass
class Plan:
    """A trip's stops in order, with what the truck does at each, and whether every rule holds."""
    stops: list = field(default_factory=list)  # [(job_id, "pickup" | "delivery")]
    miles: float = 0.0
    schedule: list = field(default_factory=list)  # per stop: (arrive day, load after)
    problems: list = field(default_factory=list)
    start: float = 0.0
    end: float = 0.0


def location_key(address):
    return " ".join(str(address or "").lower().split())


def miles_between(a, b):
    """Road miles, estimated: the straight line between two map points times ROAD_FACTOR."""
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h)) * ROAD_FACTOR


def _day(value):
    return value.toordinal()


def simulate(stops, moves, office, capacity):
    """Drives the stops in order from the office and back: miles, when each stop is reached and the load after it,
    and every rule broken. The truck leaves the office so it reaches its first pickup on that move's first day."""
    plan = Plan(stops=list(stops))
    if not stops:
        return plan
    points = [moves[job].pickup_point if kind == "pickup" else moves[job].delivery_point for job, kind in stops]
    first = moves[stops[0][0]]
    clock = _day(first.window_start) - miles_between(office, points[0]) / MILES_PER_DAY
    plan.start = clock
    here, load, picked = office, 0.0, {}
    for (job, kind), point in zip(stops, points):
        move = moves[job]
        if point[1] < WEST_LIMIT:
            plan.problems.append(f"{move.client}: {'pickup' if kind == 'pickup' else 'drop-off'} is west of Chicago")
        leg = miles_between(here, point)
        plan.miles += leg
        clock += leg / MILES_PER_DAY
        if kind == "pickup":
            clock = max(clock, _day(move.window_start))
            if clock > _day(move.window_end) + 0.999:
                plan.problems.append(f"{move.client}: picked up after the pickup window")
            picked[job] = clock
            load += move.cuft
            if load > capacity + 1e-6:
                plan.problems.append(f"Over {capacity:,.0f} cu ft after picking up {move.client}")
        else:
            clock = max(clock, _day(move.earliest_delivery))
            if job not in picked:
                plan.problems.append(f"{move.client}: dropped off before it is picked up")
            elif clock > picked[job] + DELIVERY_DAYS + 0.999:
                plan.problems.append(f"{move.client}: delivered more than {DELIVERY_DAYS} days after pickup")
            load -= move.cuft
        plan.schedule.append((clock, load))
        clock += STOP_DAYS
        here = point
    back = miles_between(here, office)
    plan.miles += back
    plan.end = clock + back / MILES_PER_DAY
    return plan


def best_insertion(stops, move, moves, office, capacity):
    """The cheapest place to add the move's pickup and drop-off to the stops with every rule holding: (plan, added
    miles), or None."""
    base = simulate(stops, moves, office, capacity).miles if stops else 0.0
    best = None
    for i in range(len(stops) + 1):
        for j in range(i + 1, len(stops) + 2):
            candidate = list(stops)
            candidate.insert(i, (move.job_id, "pickup"))
            candidate.insert(j, (move.job_id, "delivery"))
            plan = simulate(candidate, moves, office, capacity)
            if plan.problems:
                continue
            added = plan.miles - base
            if best is None or added < best[1]:
                best = (plan, added)
    return best


def order_trip(job_ids, moves, office, capacity):
    """A trip's stops for its moves: each added where it costs the fewest miles with every rule holding, by pickup
    date; one that cannot hold any rule goes last (its problems shown)."""
    stops = []
    for job in sorted(job_ids, key=lambda job: (moves[job].window_start, job)):
        found = best_insertion(stops, moves[job], moves, office, capacity)
        stops = found[0].stops if found else stops + [(job, "pickup"), (job, "delivery")]
    return simulate(stops, moves, office, capacity)


def plan_trips(trips, unplanned, moves, office, capacity):
    """Puts each unplanned move (by pickup date) on the trip where it adds the fewest miles with every rule holding,
    else on a new trip; one bigger than a truck goes to the Semi list. trips: {trip key: [job ids]}, changed in place.
    Returns (trips, semi job ids, new trip keys in order)."""
    semi, new_keys = [], []
    orders = {key: order_trip(jobs, moves, office, capacity).stops for key, jobs in trips.items()}
    for job in sorted(unplanned, key=lambda job: (moves[job].window_start, job)):
        move = moves[job]
        if move.cuft > capacity or too_far_west(move):
            semi.append(job)
            continue
        best = None
        for key, stops in orders.items():
            found = best_insertion(stops, move, moves, office, capacity)
            if found and (best is None or found[1] < best[2]):
                best = (key, found[0], found[1])
        if best:
            trips[best[0]].append(job)
            orders[best[0]] = best[1].stops
        else:
            key = f"new-{len(new_keys) + 1}"
            new_keys.append(key)
            trips[key] = [job]
            orders[key] = [(job, "pickup"), (job, "delivery")]
    return trips, semi, new_keys


def too_far_west(move):
    return min(move.pickup_point[1], move.delivery_point[1]) < WEST_LIMIT


def from_day(value):
    return date.fromordinal(int(math.floor(value)))


# ---------------------------------------------------------------------------
# The company's moves and trips
# ---------------------------------------------------------------------------
def truck_capacity(db):
    from models import AppSetting
    row = db.get(AppSetting, TRUCK_SETTING)
    try:
        return float(row.value) if row and row.value else float(DEFAULT_TRUCK_CUFT)
    except ValueError:
        return float(DEFAULT_TRUCK_CUFT)


def upcoming_moves(db, company_id):
    """The company's booked long distance moves picked up from today on (its own jobs, or the ones it dispatches),
    with what planning needs. Moves without a volume or a pickup and delivery address are returned apart."""
    from sqlalchemy import func
    from models import Lead, LeadJob, job_number
    from move_types import normalize_move_type
    from routes.leads import _parse_booked_move_date
    today = date.today()
    rows = (db.query(LeadJob, Lead).join(Lead, Lead.id == LeadJob.lead_id)
            .filter(func.coalesce(LeadJob.dispatch_company_id, LeadJob.company_id) == company_id,
                    func.lower(Lead.status).in_(("booked", "scheduled"))).all())
    moves, missing = {}, []
    for job, lead in rows:
        if normalize_move_type(lead.move_type) != "Long Distance":
            continue
        start = _parse_booked_move_date(job.move_date)
        if not start or start < today:
            continue
        end = max(job.pickup_window_end or start, start)
        storage = json.loads(job.customer_packing_package or "{}").get("storage_date") or ""
        earliest = _parse_booked_move_date(storage) if storage else None
        move = Move(job_id=job.id, lead_id=lead.id, number=job_number(lead, job), client=lead.full_name or "",
                    cuft=float(lead.volume or 0), pickup=(job.pickup_zip or "").strip(), delivery=(job.delivery_zip or "").strip(),
                    window_start=start, window_end=end, earliest_delivery=max(earliest or start, start))
        if move.cuft <= 0 or not move.pickup or not move.delivery:
            missing.append(move)
        else:
            moves[job.id] = move
    return moves, missing


def attach_points(db, moves, office_address):
    """The saved map points of the moves' addresses and the office; returns the office point (or None) and the
    addresses without one yet."""
    from models import TripLocation
    keys = {location_key(address) for move in moves.values() for address in (move.pickup, move.delivery)}
    keys.add(location_key(office_address))
    points = {row.address: (row.latitude, row.longitude) for row in db.query(TripLocation).filter(TripLocation.address.in_(keys))}
    for move in moves.values():
        move.pickup_point = points.get(location_key(move.pickup))
        move.delivery_point = points.get(location_key(move.delivery))
    unknown = sorted({address for move in moves.values() for address in (move.pickup, move.delivery)
                      if location_key(address) not in points} | ({office_address} if location_key(office_address) not in points else set()))
    return points.get(location_key(office_address)), [address for address in unknown if address]
