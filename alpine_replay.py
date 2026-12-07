"""Race recording, replay, ghost laps and the replay camera director.

Pure Python (no Panda3D): recordings can be inspected and tested headless.
"""
import bisect
import json
import math

from alpine_race import Driver, wrap

RATE = 30.                     # samples per second
# Continuous values are interpolated; the rest are taken from the nearest sample.
SMOOTH = ('distance', 'lane', 'heading', 'speed', 'steer', 'braking', 'throttle',
          'long_acc', 'lat_acc', 'rpm', 'slip', 'kerb', 'gravel')
STEP = ('gear', 'impact_count', 'impact', 'impact_timer', 'shift_timer', 'finish_time')
FIELDS = SMOOTH + STEP


class Recorder:
    """Keeps a 30 Hz snapshot of every car for the replay."""

    def __init__(self):
        self.times = []
        self.frames = []
        self.names = []
        self.players = []
        self.progress = []

    def reset(self):
        self.__init__()

    def capture(self, race):
        if not race.started:
            return
        if self.times and race.elapsed - self.times[-1] < 1 / RATE - 1e-6:
            return
        if not self.names:
            self.names = [d.name for d in race.drivers]
            self.players = [d.is_player for d in race.drivers]
        self.times.append(race.elapsed)
        self.frames.append([tuple(getattr(d, f) for f in FIELDS) for d in race.drivers])
        self.progress.append([race.progress(d) for d in race.drivers])

    @property
    def duration(self):
        return self.times[-1] - self.times[0] if self.times else 0.


class Replay:
    """Plays a recording back as Driver objects the renderer already understands."""

    def __init__(self, recording):
        self.rec = recording
        self.cars = [Driver(name, 0., 0., is_player=player)
                     for name, player in zip(recording.names, recording.players)]
        self.start = recording.times[0] if recording.times else 0.
        self.end = recording.times[-1] if recording.times else 0.
        self.clock = self.start
        self.speed = 1.
        self.playing = True
        self.focus = 0

    @property
    def duration(self):
        return self.end - self.start

    def seek(self, seconds):
        self.clock = min(self.end, max(self.start, self.clock + seconds))

    def advance(self, dt):
        if self.playing:
            self.clock += dt * self.speed
            if self.clock >= self.end:
                self.clock = self.end
                self.playing = False

    def sample(self):
        """Update self.cars to the replay clock; returns them."""
        times = self.rec.times
        if not times:
            return self.cars
        i = max(0, min(len(times) - 2, bisect.bisect_right(times, self.clock) - 1))
        a, b = self.rec.frames[i], self.rec.frames[min(i + 1, len(times) - 1)]
        span = times[min(i + 1, len(times) - 1)] - times[i]
        f = 0. if span <= 0 else min(1., max(0., (self.clock - times[i]) / span))
        smooth = len(SMOOTH)
        for car, va, vb in zip(self.cars, a, b):
            for k, name in enumerate(FIELDS):
                if k < smooth:
                    value = va[k] + (vb[k] - va[k]) * f
                else:
                    value = va[k] if f < .5 else vb[k]
                setattr(car, name, value)
            car.gear = int(car.gear)
        return self.cars

    def order(self):
        """Running order at the replay clock (index list, leader first)."""
        times = self.rec.times
        if not times:
            return list(range(len(self.cars)))
        i = max(0, min(len(times) - 1, bisect.bisect_right(times, self.clock) - 1))
        progress = self.rec.progress[i]
        return sorted(range(len(progress)), key=lambda k: -progress[k])


class GhostLap:
    """Best manual lap as (lap time, distance into the lap, lane, heading) samples."""

    def __init__(self, lap_time=math.inf, samples=None):
        self.lap_time = lap_time
        self.samples = samples or []
        self._t = [s[0] for s in self.samples]
        self._d = [s[1] for s in self.samples]

    @property
    def valid(self):
        return len(self.samples) > 10 and math.isfinite(self.lap_time)

    def pose(self, t):
        """(distance into lap, lane, heading) at lap time t, or None after the end."""
        if not self.valid or t > self._t[-1]:
            return None
        i = max(0, min(len(self._t) - 2, bisect.bisect_right(self._t, t) - 1))
        a, b = self.samples[i], self.samples[i + 1]
        f = 0. if b[0] == a[0] else min(1., max(0., (t - a[0]) / (b[0] - a[0])))
        return tuple(a[k] + (b[k] - a[k]) * f for k in (1, 2, 3))

    def time_at(self, distance):
        """Lap time at which the ghost reached `distance` into the lap."""
        if not self.valid or distance < self._d[0] or distance > self._d[-1]:
            return None
        i = max(0, min(len(self._d) - 2, bisect.bisect_right(self._d, distance) - 1))
        a, b = self.samples[i], self.samples[i + 1]
        f = 0. if b[1] == a[1] else (distance - a[1]) / (b[1] - a[1])
        return a[0] + (b[0] - a[0]) * f

    def to_json(self):
        return {'lap_time': self.lap_time, 'samples': [[round(v, 4) for v in s] for s in self.samples]}

    @classmethod
    def from_json(cls, data):
        try:
            return cls(float(data['lap_time']), [tuple(map(float, s)) for s in data['samples']])
        except (KeyError, TypeError, ValueError):
            return cls()

    @classmethod
    def load(cls, path):
        try:
            return cls.from_json(json.loads(path.read_text(encoding='utf-8')))
        except (OSError, ValueError):
            return cls()

    def save(self, path):
        try:
            path.write_text(json.dumps(self.to_json()), encoding='utf-8')
        except OSError:
            pass


class LapTracer:
    """Collects one lap of samples for a car; hands back the finished lap."""

    def __init__(self, track):
        self.track = track
        self.reset()

    def reset(self):
        self.samples = []
        self.laps_seen = 0

    def capture(self, race, car):
        """Returns (lap_time, samples) when a lap has just been completed, else None."""
        if not race.started:
            return None
        done = None
        if car.laps_done != self.laps_seen:
            done = (car.lap_times[-1], self.samples)
            self.samples = []
            self.laps_seen = car.laps_done
        if car.finished:
            return done
        t = race.elapsed - car.lap_started
        if not self.samples or t - self.samples[-1][0] >= 1 / RATE - 1e-6:
            into = car.distance - car.laps_done * self.track.length
            self.samples.append((t, into, car.lane, car.heading))
        return done


class Director:
    """Picks replay camera positions: trackside TV, chase or helicopter."""
    MODES = ('tv', 'chase', 'heli')
    NAMES = {'tv': 'CAMERA TRUYỀN HÌNH', 'chase': 'CAMERA BÁM ĐUÔI', 'heli': 'CAMERA TRỰC THĂNG'}

    def __init__(self, track, spacing=110.):
        self.track = track
        count = int(track.length / spacing)
        self.posts = []
        for i in range(count):
            s = i * track.length / count
            side = -1 if track.curvature(s + 40) > 0 else 1     # outside of the coming bend
            self.posts.append((s, side))
        self.mode = 'tv'
        self.current = None
        self.hold = 0.

    def cycle(self):
        self.mode = self.MODES[(self.MODES.index(self.mode) + 1) % len(self.MODES)]
        self.current = None

    def shot(self, car, dt):
        """(camera position, look-at point, vertical fov) for the focused car."""
        track = self.track
        x, y, z = track.point(car.distance, car.lane, .9)
        if self.mode == 'heli':
            hx, hy, hz = track.point(car.distance - 30, car.lane - 25, 38)
            return (hx, hy, hz), (x, y, z), 38.
        if self.mode == 'chase':
            yaw = track.direction(car.distance) - car.heading
            cx = x - math.cos(yaw) * 7
            cy = y - math.sin(yaw) * 7
            return (cx, cy, max(z + 1.6, track.height(car.distance - 7) + 2.)), (x, y, z), 58.
        # TV: a trackside post just ahead of the car; switch when it falls behind.
        self.hold -= dt
        if self.current is not None:
            s, _ = self.posts[self.current]
            gap = wrap(s - car.distance, track.length)
            if gap < -35 and self.hold <= 0:
                self.current = None
        if self.current is None:
            ahead = [(wrap(s - car.distance, track.length), i) for i, (s, _) in enumerate(self.posts)]
            ahead = [item for item in ahead if 10 < item[0] < 200]
            self.current = min(ahead)[1] if ahead else 0
            self.hold = 2.5
        s, side = self.posts[self.current]
        cam = track.point(s, side * 17, 4.5)
        distance = math.dist(cam, (x, y, z))
        fov = max(7., min(55., math.degrees(2 * math.atan(6.5 / max(distance, 1.)))))
        return cam, (x, y, z), fov
