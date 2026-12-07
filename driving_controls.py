"""Beginner driving: hold a safe lane and brake for corners, without auto throttle."""
from alpine_race import ROAD_EDGE, limit
from race_bots import safe_speed, steer_towards


def beginner_controls(car, track, controls, max_kmh=130.):
    steer, gas, brake = controls
    # Steering requests a lane change; the stabiliser follows the road direction.
    target_lane = limit(car.lane + steer * 4.5, -ROAD_EDGE + 1.7, ROAD_EDGE - 1.7)
    stable_steer = steer_towards(car, track, target_lane)
    target_speed = min(max_kmh / 3.6, safe_speed(car, track, grip=.78, brake=8., line=False))
    overspeed = car.speed - target_speed
    assisted_brake = limit(overspeed / 3., 0., 1.)
    gas = min(float(gas), limit((target_speed - car.speed) / 3., 0., 1.))
    return stable_steer, 0. if brake or assisted_brake else gas, max(float(brake), assisted_brake)


def beginner_hand_controls(controls, tracking):
    """Two hands steer; cruise slowly only while valid hands remain visible."""
    if not tracking:
        return 0., 0., 1.
    steer, _, brake = controls
    brake = limit((brake - .15) / .85, 0., 1.)
    return steer, .8 if brake < .1 else 0., brake
