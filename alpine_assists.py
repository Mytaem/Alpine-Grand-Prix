"""Read-only driving guidance, independent of the renderer and car controls."""
import math
from types import SimpleNamespace

from alpine_race import CAR, CAR_LENGTH, wrap
from race_bots import safe_speed


def speed_cue(speed, target):
    """Return a shared colour/action key for the road markers and HUD."""
    if speed > target + 2.:
        return 'brake'
    if speed > target - 2.:
        return 'lift'
    return 'go'


class DrivingGuide:
    """Cache a conservative braking envelope around the entire racing line."""

    def __init__(self, track):
        self.track = track
        count = max(2, math.ceil(track.length / 4.))
        self.spacing = track.length / count
        self.speeds = [safe_speed(SimpleNamespace(distance=i * self.spacing,
                                                  speed=CAR.gear_top[-1]),
                                  track, grip=.88, brake=10.) for i in range(count)]

    def target_speed(self, distance):
        position = (distance % self.track.length) / self.spacing
        index = int(position)
        phase = position - index
        a, b = self.speeds[index], self.speeds[(index + 1) % len(self.speeds)]
        return a + (b - a) * phase

    def markers(self, car, ahead=120., step=5.):
        """Dashed road segments ahead, each coloured for the player's speed."""
        for offset in range(5, int(ahead), max(2, int(step))):
            start = car.distance + offset
            end = start + 3.
            yield (start, end, speed_cue(car.speed, self.target_speed(start)))


def nearby_sides(car, track, field):
    """Left/right warnings: 0 clear, 1 alongside, 2 dangerously close.

    Use physical proximity across the finish line, including lapped cars.
    Finished cars are non-colliding and must not trigger a warning.
    """
    left = right = 0
    if car.finished:
        return left, right
    for rival in field:
        if rival is car or rival.finished:
            continue
        gap = abs(wrap(rival.distance - car.distance, track.length))
        side = rival.lane - car.lane
        if gap > CAR_LENGTH + 2. or abs(side) > 4.5:
            continue
        level = 2 if gap < CAR_LENGTH and abs(side) < 2.4 else 1
        if side <= .1:
            left = max(left, level)
        if side >= -.1:
            right = max(right, level)
    return left, right
