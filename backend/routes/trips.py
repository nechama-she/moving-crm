"""Dispatch > Long distance trips: the company's trips, planned from its upcoming long distance moves
(long_distance_trips.py). Leads and jobs are only read; trips are kept in their own tables."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from long_distance_trips import (TRUCK_SETTING, attach_points, from_day, location_key, order_trip, plan_trips,
                                 too_far_west, truck_capacity, upcoming_moves)
from models import AppSetting, Company, DispatchTrip, DispatchTripJob, TripLocation, User

router = APIRouter(prefix="/api/dispatch-trips", tags=["Dispatch trips"])


def _company(user, db, company_id):
    from routes.leads import _get_user_company_ids
    if user.role not in ("admin", "dispatch"):
        raise HTTPException(403, "Dispatch access required")
    if company_id not in _get_user_company_ids(user, db):
        raise HTTPException(403, "Not allowed for this company")
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(404, "Company not found")
    return company


def _state(db, company):
    """The company's moves (with their map points), its trips and Semi list as saved, the office point and the
    addresses still to look up."""
    moves, missing = upcoming_moves(db, company.id)
    office, unknown = attach_points(db, moves, company.office_address or "")
    # A move whose address is not on the map yet (or could not be found) waits apart; the others are planned.
    for job in [job for job, move in moves.items() if not move.pickup_point or not move.delivery_point]:
        missing.append(moves.pop(job))
    rows = db.query(DispatchTripJob).filter(DispatchTripJob.company_id == company.id).all()
    trips = {trip.id: [] for trip in db.query(DispatchTrip).filter(DispatchTrip.company_id == company.id)}
    semi, placed = [], set()
    for row in rows:
        if row.job_id not in moves:
            continue  # Picked up already, no longer booked, or no longer long distance: off the plan.
        placed.add(row.job_id)
        if row.semi:
            semi.append(row.job_id)
        elif row.trip_id in trips:
            trips[row.trip_id].append(row.job_id)
    return moves, missing, office, unknown, trips, semi, placed


def _stop_row(move, kind, arrive, load):
    return {"job_id": move.job_id, "lead_id": move.lead_id, "number": move.number, "client": move.client,
            "kind": kind, "address": move.pickup if kind == "pickup" else move.delivery, "cuft": move.cuft,
            "date": from_day(arrive).isoformat(), "load": round(load)}


def _move_row(move, reason=""):
    return {"job_id": move.job_id, "lead_id": move.lead_id, "number": move.number, "client": move.client, "cuft": move.cuft,
            "pickup": move.pickup, "delivery": move.delivery, "window_start": move.window_start.isoformat(),
            "window_end": move.window_end.isoformat(), "reason": reason}


def _semi_reason(move, capacity):
    if move.cuft > capacity:
        return "Bigger than a 26 ft truck"
    if move.pickup_point and move.delivery_point and too_far_west(move):
        return "West of Chicago"
    return "Put here by dispatch"


@router.get("")
def trips(company_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The company's trips (stops in order, dates, miles, load), its Semi list, the moves not planned yet, and the
    addresses the page must look up on the map first."""
    from routes.public_moves import setting
    company = _company(user, db, company_id)
    capacity = truck_capacity(db)
    moves, missing, office, unknown, trip_jobs, semi, placed = _state(db, company)
    result = {"capacity": capacity, "office_address": company.office_address or "", "maps_key": setting("GOOGLE_MAPS_BROWSER_KEY"),
              "unknown_addresses": unknown, "trips": [],
              "semi": [_move_row(moves[job], _semi_reason(moves[job], capacity)) for job in semi],
              "unplanned": [_move_row(move) for job, move in moves.items() if job not in placed],
              "incomplete": [_move_row(move, "No volume" if move.cuft <= 0 else "No pickup or delivery address"
                                       if not move.pickup or not move.delivery else "Address not found on the map") for move in missing]}
    if office is None:
        return result
    numbers = {trip.id: trip.number for trip in db.query(DispatchTrip).filter(DispatchTrip.company_id == company.id)}
    for trip_id, jobs in sorted(trip_jobs.items(), key=lambda item: numbers[item[0]]):
        if not jobs:
            continue
        plan = order_trip(jobs, moves, office, capacity)
        result["trips"].append({
            "id": trip_id, "number": numbers[trip_id], "miles": round(plan.miles), "leave": from_day(plan.start).isoformat(),
            "back": from_day(plan.end).isoformat(), "problems": plan.problems,
            "stops": [_stop_row(moves[job], kind, arrive, load) for (job, kind), (arrive, load) in zip(plan.stops, plan.schedule)]})
    return result


class LocationsBody(BaseModel):
    class Item(BaseModel):
        address: str = Field(min_length=1, max_length=500)
        latitude: float = Field(ge=-90, le=90)
        longitude: float = Field(ge=-180, le=180)
    items: list[Item] = Field(max_length=500)


@router.post("/locations")
def save_locations(body: LocationsBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The map points the page looked up for addresses (saved by address, for every company)."""
    if user.role not in ("admin", "dispatch"):
        raise HTTPException(403, "Dispatch access required")
    for item in body.items:
        key = location_key(item.address)
        row = db.get(TripLocation, key)
        if row is None:
            db.add(TripLocation(address=key, latitude=item.latitude, longitude=item.longitude))
        else:
            row.latitude, row.longitude = item.latitude, item.longitude
    db.commit()
    return {"saved": len(body.items)}


class PlanBody(BaseModel):
    company_id: str
    # Start over: every trip and the Semi list are planned again from the beginning.
    start_over: bool = False


@router.post("/plan")
def plan(body: PlanBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Plans the moves not on a trip or the Semi list yet (all of them when starting over): each on the trip where it
    adds the fewest miles with every rule holding, else a new trip; one bigger than a truck on the Semi list."""
    company = _company(user, db, body.company_id)
    if body.start_over:
        db.query(DispatchTripJob).filter(DispatchTripJob.company_id == company.id).delete()
        db.query(DispatchTrip).filter(DispatchTrip.company_id == company.id).delete()
        db.flush()
    moves, _, office, unknown, trip_jobs, _, placed = _state(db, company)
    if office is None:
        raise HTTPException(409, "The company's office address is not on the map. Set it in Companies, then reload the page.")
    trip_jobs, semi, new_keys = plan_trips(trip_jobs, [job for job in moves if job not in placed], moves, office, truck_capacity(db))
    number = max([trip.number for trip in db.query(DispatchTrip).filter(DispatchTrip.company_id == company.id)] or [0])
    created = {}
    for key in new_keys:
        number += 1
        trip = DispatchTrip(company_id=company.id, number=number)
        db.add(trip)
        db.flush()
        created[key] = trip.id
    for key, jobs in trip_jobs.items():
        for job in jobs:
            if job not in placed:
                db.merge(DispatchTripJob(job_id=job, company_id=company.id, trip_id=created.get(key, key), semi=False))
    for job in semi:
        db.merge(DispatchTripJob(job_id=job, company_id=company.id, trip_id=None, semi=True))
    db.commit()
    return trips(company.id, user, db)


class MoveBody(BaseModel):
    company_id: str
    # A trip's id, "new" (a new trip), "semi" or "" (back to not planned).
    to: str = Field(max_length=36)


@router.put("/jobs/{job_id}")
def move_job(job_id: str, body: MoveBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Dispatch moves a move to another trip, a new one, the Semi list, or back to not planned. Its trip's stops are
    put in order again; a rule that no longer holds is shown on the trip."""
    company = _company(user, db, body.company_id)
    row = db.get(DispatchTripJob, job_id)
    if body.to == "":
        if row:
            db.delete(row)
    else:
        trip_id, semi = None, body.to == "semi"
        if body.to == "new":
            number = max([trip.number for trip in db.query(DispatchTrip).filter(DispatchTrip.company_id == company.id)] or [0]) + 1
            trip = DispatchTrip(company_id=company.id, number=number)
            db.add(trip)
            db.flush()
            trip_id = trip.id
        elif not semi:
            trip = db.get(DispatchTrip, body.to)
            if trip is None or trip.company_id != company.id:
                raise HTTPException(404, "Trip not found")
            trip_id = trip.id
        db.merge(DispatchTripJob(job_id=job_id, company_id=company.id, trip_id=trip_id, semi=semi))
    db.commit()
    return trips(company.id, user, db)


class CapacityBody(BaseModel):
    cuft: float = Field(gt=100, le=10000)


@router.put("/capacity")
def set_capacity(body: CapacityBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """How many cu ft a 26 ft truck holds, for every company's trips."""
    if user.role != "admin":
        raise HTTPException(403, "Admin access required")
    row = db.get(AppSetting, TRUCK_SETTING)
    if row is None:
        db.add(AppSetting(key=TRUCK_SETTING, value=str(body.cuft)))
    else:
        row.value = str(body.cuft)
    db.commit()
    return {"cuft": body.cuft}
