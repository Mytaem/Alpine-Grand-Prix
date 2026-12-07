"""Opponents for Col du Lac. Edit BOT_GRID, or write your own strategy.

A strategy is any object with
    name: str
    controls(car, track, field) -> (steer, gas, brake)
        steer  -1 (left) .. 1 (right)      gas, brake  0 .. 1

`car` is your alpine_race.Driver (distance, lane, speed, heading, slip, memo ...),
`track` the Circuit and `field` every car in the race. Bots use the same physics
as players: they only choose inputs. Helpers below do the hard parts:

    steer_towards(car, track, lane)       steering that follows a lateral target
    safe_speed(car, track, grip, brake)   fastest speed that can still make every
                                          bend inside the braking horizon
    traffic(car, track, field)            nearby cars with signed gaps
    pedals(car, target_speed)             throttle/brake that hold a speed

Example - a bot that drives the centre line at 80% pace:

    class Sunday:
        name = 'Sunday'
        def controls(self, car, track, field):
            target = .8 * safe_speed(car, track, grip=.85, brake=10)
            return (steer_towards(car, track, 0.), *pedals(car, target))

    BOT_GRID = (Sunday(), *BOT_GRID[1:])
"""
import math
from dataclasses import dataclass

from alpine_race import CAR, ROAD_EDGE, limit, wrap


# ---- Helpers shared by every strategy -----------------------------------------------
def steer_towards(car, track, lane, preview=None, car_spec=CAR):
    """Steering input that brings the car onto `lane` a short distance ahead."""
    v = max(car.speed, 4.)
    preview = preview or 7. + .34 * v
    wanted_heading = math.atan2(lane - car.lane, preview)
    k = track.curvature(car.distance)
    along = v * math.cos(car.heading) / max(.3, 1 + car.lane * k)
    yaw = 2.6 * (wanted_heading - car.heading) - k * along
    lock = min(car_spec.max_lock,
               car_spec.lock_grip_ratio * car_spec.grip * car_spec.wheelbase / v ** 2)
    return limit(yaw * car_spec.wheelbase / (v * lock), -1, 1)


def safe_speed(car, track, grip=.95, brake=12., horizon=None, line=True, car_spec=CAR):
    """Highest speed from which every bend ahead can be taken.

    grip   share of tyre grip the driver dares to use at the apex
    brake  deceleration (m/s^2) the driver counts on when braking; numbers above
           ~12.5 brake later than the car can really manage
    """
    lateral = grip * car_spec.grip
    horizon = horizon or max(60., car.speed ** 2 / (2 * brake) + 40.)
    best = car_spec.gear_top[-1]
    d = 0.
    while d <= horizon:
        s = car.distance + d
        k = track.line_curvature(s) if line else abs(track.curvature(s))
        corner = math.sqrt(lateral / max(abs(k), 1e-4))
        reach = math.sqrt(corner * corner + 2 * brake * max(0., d - 4.))
        best = min(best, reach)
        d += 4. if d < 40 else 8.
    return best


def traffic(car, track, field, behind=30., ahead=70.):
    """[(gap, rival)] sorted by gap; gap > 0 means the rival is in front."""
    found = []
    for rival in field:
        if rival is car or rival.finished:
            continue
        gap = wrap(rival.distance - car.distance, track.length)
        if -behind < gap < ahead:
            found.append((gap, rival))
    found.sort(key=lambda item: item[0])
    return found


def pedals(car, target, ease=2.5):
    """Throttle and brake that converge on `target` m/s."""
    error = target - car.speed
    if error >= 0:
        return limit(error / ease + .15, 0, 1), 0.
    return 0., limit(-error / 3., 0, 1)


# ---- The standard racing driver -----------------------------------------------------
@dataclass(frozen=True)
class Bot:
    name: str
    grip: float = .94          # share of grip used at the apex (corner speed)
    brake: float = 12.0        # braking the driver counts on (higher = later)
    exit_rate: float = 1.6     # how fast the throttle comes back after a bend, 1/s
    line: float = 1.0          # 1 = full racing line, 0 = centre of the road
    aggression: float = .5     # willingness to pass and to hold position side by side
    pace: float = 1.0          # overall speed multiplier on straights

    def controls(self, car, track, field):
        memo = car.memo
        target = self.line * track.racing_line(car.distance + 4 + car.speed * .35)
        limit_speed = safe_speed(car, track, self.grip, self.brake, line=self.line > .5)
        limit_speed = min(limit_speed, CAR.gear_top[-1] * self.pace)
        target, limit_speed, mode = self.racecraft(car, track, field, target, limit_speed)
        memo['mode'] = mode
        steer = steer_towards(car, track, target)
        gas, brake = pedals(car, limit_speed)
        # Throttle comes back progressively after braking: the exit style.
        cap = memo.get('gas_cap', 1.)
        if brake > .05 or car.slip > .25:
            cap = .25
        else:
            cap = min(1., cap + self.exit_rate / 30)
        memo['gas_cap'] = cap
        gas = min(gas, cap)
        if car.slip > .35:          # running wide: ease off so the front bites
            gas *= .5
        return steer, gas, brake

    def racecraft(self, car, track, field, target, limit_speed):
        mode = 'line'
        nearby = traffic(car, track, field)
        side_cars = [(gap, r) for gap, r in nearby if abs(gap) < 7.]
        # 1. Lapping: let much faster cars that are a lap ahead go by.
        for gap, rival in nearby:
            if -30 < gap < -4 and rival.distance - car.distance > track.length / 2 \
                    and rival.speed > car.speed - 2:
                away = 1 if rival.lane < car.lane else -1
                return away * 4.5, limit_speed * .93, 'yield'
        # 2. Car directly ahead.
        lead = next(((gap, r) for gap, r in nearby
                     if 0 < gap < 45 and abs(r.lane - car.lane) < 2.6), None)
        if lead:
            gap, rival = lead
            closing = car.speed - rival.speed
            plan = car.memo.get('pass')
            if plan is None and (closing > 1.5 - self.aggression or gap < 12):
                plan = self.choose_side(car, track, field, rival)
                car.memo['pass'] = plan
            if plan is not None:
                target = limit(rival.lane + plan * 3.3, -ROAD_EDGE + 1.4, ROAD_EDGE - 1.4)
                mode = 'pass'
            else:
                # No room: tuck in behind and wait for the next chance.
                follow = rival.speed + limit((gap - 9.) * .45, -6., 6.)
                limit_speed = min(limit_speed, follow)
                mode = 'follow'
        else:
            car.memo.pop('pass', None)
        # 3. Side by side: never steer into the other car, give it a car's width.
        for gap, rival in side_cars:
            gap_n = car.lane - rival.lane
            if abs(gap_n) < 3.4:
                away = 1 if gap_n >= 0 else -1
                if (target - rival.lane) * away < 3.1:
                    target = rival.lane + away * 3.1
                mode = 'side'
                # A cautious driver who is half a car behind concedes the corner.
                if self.aggression < .4 and gap > .5:
                    limit_speed = min(limit_speed, max(rival.speed - 1., limit_speed * .7))
        target = limit(target, -ROAD_EDGE + 1.1, ROAD_EDGE - 1.1)
        return target, limit_speed, mode

    def choose_side(self, car, track, field, rival):
        """Pick the side with room; prefer the inside of the next bend."""
        corner, distance = track.next_corner(car.distance)
        inside = -1 if corner.turn == 'trái' else 1
        options = (inside, -inside) if distance < 160 else \
                  ((1, -1) if rival.lane < 0 else (-1, 1))
        for side in options:
            lane = rival.lane + side * 3.3
            if abs(lane) > ROAD_EDGE - 1.2:
                continue
            blocked = any(other is not rival and other is not car and not other.finished
                          and -6 < wrap(other.distance - car.distance, track.length) < 30
                          and abs(other.lane - lane) < 2.4 for other in field)
            # Cautious drivers do not start a move inside the braking zone.
            if distance < 70 and self.aggression < .4:
                continue
            if not blocked:
                return side
        return None


# Distinct characters (identical cars, different drivers).
BOT_GRID = (
    Bot('Comet', grip=.96, brake=12.0, exit_rate=1.8, line=1.0, aggression=.6),
    # Viper: brakes very late and dives in, but pays for it with a slow, wide exit.
    Bot('Viper', grip=.98, brake=15.0, exit_rate=.8, line=.9, aggression=.9),
    # Atlas: cautious, early braking, smooth and very consistent.
    Bot('Atlas', grip=.86, brake=9.5, exit_rate=2.6, line=1.0, aggression=.2),
    Bot('Lynx', grip=.92, brake=11.5, exit_rate=1.4, line=.8, aggression=.5, pace=.97),
    Bot('Nova', grip=.89, brake=10.5, exit_rate=1.2, line=.6, aggression=.35, pace=.95),
)
DIFFICULTY = {
    # name: (grip, brake, exit_rate, pace) multipliers applied to every opponent
    'easy': (.93, .88, .85, .94),
    'normal': (1., 1., 1., 1.),
    'hard': (1.03, 1.06, 1.25, 1.),
}


def grid_for(difficulty='normal'):
    """BOT_GRID with every driver scaled to a difficulty level."""
    from dataclasses import replace
    grip, brake, exit_rate, pace = DIFFICULTY[difficulty]
    return tuple(replace(bot, grip=bot.grip * grip, brake=bot.brake * brake,
                         exit_rate=bot.exit_rate * exit_rate, pace=bot.pace * pace)
                 if isinstance(bot, Bot) else bot for bot in BOT_GRID)


AUTOPILOT = Bot('Auto', grip=.95, brake=12.0, exit_rate=2.0, line=1.0, aggression=.5)
