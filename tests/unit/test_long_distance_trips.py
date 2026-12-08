"""Long distance trips: moves share loops out of DC when every rule holds; too big or too far west go on the Semi list."""
import sys
from datetime import date
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / 'backend')]

DC = (38.9, -77.0)
NYC, PHILLY, ATLANTA, ORLANDO, CHARLOTTE, DENVER = (40.7, -74.0), (39.95, -75.16), (33.75, -84.39), (28.54, -81.38), (35.23, -80.84), (39.74, -104.99)


def move(job, pickup, delivery, day, cuft=500, window=2):
    from long_distance_trips import Move
    start = date(2027, 1, day)
    return Move(job_id=job, lead_id=job, number=job, client=job, cuft=cuft, pickup=job + 'p', delivery=job + 'd',
                window_start=start, window_end=date(2027, 1, day + window), earliest_delivery=start,
                pickup_point=pickup, delivery_point=delivery)


def test_moves_share_one_loop_and_the_rest_go_to_semi():
    from long_distance_trips import plan_trips
    moves = {m.job_id: m for m in [
        move('ny-fl', NYC, ORLANDO, 4), move('pa-ga', PHILLY, ATLANTA, 5), move('ga-nc', ATLANTA, CHARLOTTE, 9),
        move('huge', NYC, ORLANDO, 4, cuft=2000), move('west', NYC, DENVER, 4)]}
    trips, semi, new = plan_trips({}, list(moves), moves, DC, 1700)
    assert sorted(semi) == ['huge', 'west']
    assert len(new) == 1 and sorted(trips[new[0]]) == ['ga-nc', 'ny-fl', 'pa-ga']


def test_a_full_truck_opens_a_second_trip():
    from long_distance_trips import order_trip, plan_trips
    moves = {m.job_id: m for m in [move('a', NYC, ORLANDO, 4, cuft=1000), move('b', PHILLY, ATLANTA, 4, cuft=1000)]}
    trips, semi, new = plan_trips({}, list(moves), moves, DC, 1700)
    assert semi == [] and len(new) == 2
    for jobs in trips.values():
        assert order_trip(jobs, moves, DC, 1700).problems == []
