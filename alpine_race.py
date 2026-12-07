"""Col du Lac: circuit geometry, shared car physics and race rules.

This module never imports Panda3D, so races can be simulated and tested headless.
Units: metres, seconds, m/s, m/s^2.

Coordinates along the circuit (Frenet frame):
    distance  metres travelled along the centre line (keeps growing every lap)
    lane      lateral offset, positive = right of the centre line
    heading   car yaw relative to the track direction, positive = pointing right
"""
import bisect
import math
from dataclasses import dataclass, field

GRAVITY = 9.81
STEP = 1 / 120          # fixed physics step, identical at every frame rate
COUNTDOWN = 3.0

# ---- Track widths (metres from the centre line) -------------------------------------
ROAD_EDGE = 6.4         # asphalt ends, kerb starts
KERB_EDGE = 7.05        # kerb ends, gravel starts
WALL = 10.4             # guard rail
CAR_HALF_WIDTH = 1.0
CAR_LENGTH = 4.4


def limit(value, low, high):
    return max(low, min(high, value))


def wrap(gap, length):
    """Shortest signed distance on a loop."""
    return (gap + length / 2) % length - length / 2


@dataclass(frozen=True)
class Surface:
    name: str
    grip: float          # multiplies tyre grip
    drag: float          # constant rolling loss, m/s^2
    drag_per_speed: float


ASPHALT = Surface('asphalt', 1.00, 0.0, 0.0)
KERB = Surface('kerb', 0.90, 0.4, 0.0)
GRAVEL = Surface('gravel', 0.52, 2.6, 0.055)


def surface_at(lane):
    side = abs(lane)
    if side <= ROAD_EDGE:
        return ASPHALT
    if side <= KERB_EDGE:
        return KERB
    return GRAVEL


# ---- Car specification shared by players, bots and autopilot ------------------------
@dataclass(frozen=True)
class CarSpec:
    grip: float = 12.6              # lateral/longitudinal tyre limit on asphalt (~1.28 g)
    power: float = 360.0            # power-to-mass, m^2/s^3
    traction: float = 9.5           # max drive acceleration
    brake: float = 14.5             # max brake demand (grip still limits it)
    drag: float = 0.00072           # aerodynamic drag coefficient (a = k v^2)
    rolling: float = 0.15
    engine_brake: float = 1.1       # deceleration when lifting off the throttle
    wheelbase: float = 2.6
    max_lock: float = 0.42          # road-wheel angle at parking speed, rad
    lock_grip_ratio: float = 1.6    # full lock asks this multiple of grip at speed
    steer_rate: float = 3.6         # steering column speed, full range per second
    yaw_lag: float = 0.10           # yaw response time constant (inertia), s
    scrub: float = 3.4              # speed lost per unit of understeer, m/s^2
    gear_top: tuple = (17., 28., 39., 51., 64., 82.)  # m/s at 8000 rpm
    redline: float = 8000.
    shift_cut: float = 0.14         # power cut while changing up, s


CAR = CarSpec()


class Circuit:
    RES = 2.0          # metres per lookup-table cell
    LINE_LIMIT = 4.9   # racing line uses the road up to this offset

    def __init__(self, origin=230.0):
        raw = []
        for index in range(720):
            t = math.tau * index / 720
            raw.append((340 * math.cos(t) + 61 * math.cos(3 * t + .4),
                        250 * math.sin(t) + 47 * math.sin(2 * t - .3),
                        17 * math.sin(2 * t) + 7 * math.cos(3 * t)))
        # Put the start line on the straight at the top of the hill.
        travelled, start = 0., 0
        for i in range(720):
            if travelled >= origin:
                start = i
                break
            travelled += math.dist(raw[i], raw[(i + 1) % 720])
        points = raw[start:] + raw[:start]
        points.append(points[0])
        self.points = points
        self.marks = [0.]
        for a, b in zip(points, points[1:]):
            self.marks.append(self.marks[-1] + math.dist(a, b))
        self.length = self.marks[-1]
        self._build_tables()
        self.corners = self._find_corners()
        self._line, self._line_k = self._racing_line()

    # -- geometry ------------------------------------------------------------------
    def frame(self, distance):
        s = distance % self.length
        i = min(len(self.points) - 2, bisect.bisect_right(self.marks, s) - 1)
        a, b = self.points[i:i + 2]
        phase = (s - self.marks[i]) / (self.marks[i + 1] - self.marks[i])
        x, y, z = (v + phase * (w - v) for v, w in zip(a, b))
        dx, dy = b[0] - a[0], b[1] - a[1]
        norm = math.hypot(dx, dy)
        return x, y, z, dy / norm, -dx / norm

    def point(self, distance, lateral=0, height=0):
        x, y, z, rx, ry = self.frame(distance)
        return x + lateral * rx, y + lateral * ry, z + height

    def direction(self, distance):
        """World heading of the track in radians (atan2 of the tangent)."""
        *_, rx, ry = self.frame(distance)
        return math.atan2(rx, -ry)        # right vector is (ty, -tx)

    def _lookup(self, table, distance):
        x = (distance % self.length) / self.RES
        i = int(x)
        f = x - i
        n = len(table)
        return table[i % n] * (1 - f) + table[(i + 1) % n] * f

    def _build_tables(self):
        n = int(self.length / self.RES)
        self.RES = self.length / n
        heads = [self.direction(i * self.RES) for i in range(n)]
        raw = []
        for i in range(n):
            d = (heads[(i + 3) % n] - heads[(i - 3) % n] + math.pi) % math.tau - math.pi
            raw.append(d / (6 * self.RES))
        # Smooth over ~10 m so polygon corners do not jitter the physics.
        self._k = [sum(raw[(i + j) % n] for j in range(-2, 3)) / 5 for i in range(n)]
        self._z = [self.point(i * self.RES)[2] for i in range(n)]
        self._slope = [(self._z[(i + 1) % n] - self._z[(i - 1) % n]) / (2 * self.RES) for i in range(n)]

    def curvature(self, distance):
        """1/radius of the centre line; positive = left-hand bend."""
        return self._lookup(self._k, distance)

    bend = curvature

    def slope(self, distance):
        return self._lookup(self._slope, distance)

    def height(self, distance):
        return self._lookup(self._z, distance)

    def racing_line(self, distance):
        """Lateral offset of a minimum-curvature line: outside, apex, outside."""
        return self._lookup(self._line, distance)

    def line_curvature(self, distance):
        return self._lookup(self._line_k, distance)

    def _racing_line(self, before=75., after=90., exit_share=.9):
        """Classic line for every corner: outside at turn-in, inside at the apex,
        drifting back out on exit. Returns the offsets and the path curvature."""
        L, W = self.length, self.LINE_LIMIT
        keys = []
        for c in self.corners:
            inside = -1 if c.turn == 'trái' else 1
            apex = c.entry + ((c.exit - c.entry) % L) * .55
            keys += [((c.entry - before) % L, -inside * W), (apex % L, inside * W),
                     ((c.exit + after) % L, -inside * W * exit_share)]
        keys.sort()
        n = len(self._k)
        line = []
        for j in range(n):
            s = j * self.RES
            prev = max((k for k in keys if k[0] <= s), default=keys[-1])
            nxt = min((k for k in keys if k[0] > s), default=keys[0])
            f = ((s - prev[0]) % L) / (((nxt[0] - prev[0]) % L) or L)
            f = (1 - math.cos(math.pi * f)) / 2
            line.append(prev[1] * (1 - f) + nxt[1] * f)
        path = []
        for j in range(n):
            second = (line[(j + 4) % n] - 2 * line[j] + line[(j - 4) % n]) / (4 * self.RES) ** 2
            path.append(self._k[j] - second)
        # Use the local peak so speed planning is never caught out by a spike.
        peak = [max(abs(path[(j + d) % n]) for d in range(-4, 5)) for j in range(n)]
        return line, peak

    def _find_corners(self):
        names = {0: 'Lac', 1: 'Kẹp tóc', 2: 'Đỉnh Sapins', 3: 'Thác', 4: 'Nhà nguyện'}
        n = len(self._k)
        hot = [abs(k) > .0042 for k in self._k]
        start = next(i for i in range(n) if not hot[i])
        runs, current = [], None
        for j in range(n):
            i = (start + j) % n
            if not hot[i]:
                continue
            sign = math.copysign(1, self._k[i])
            if current and current[2] == sign and j - current[1] <= 14:
                current[1] = j          # gaps under ~28 m belong to the same corner
            else:
                if current:
                    runs.append(current)
                current = [j, j, sign]
        if current:
            runs.append(current)
        corners = []
        for a, b, sign in runs:
            idx = [(start + j) % n for j in range(a, b + 1)]
            apex = max(idx, key=lambda i: abs(self._k[i]))
            entry = idx[0] * self.RES
            corners.append(Corner(len(corners) + 1, names.get(len(corners), ''), entry,
                                  apex * self.RES, idx[-1] * self.RES,
                                  1 / abs(self._k[apex]), 'trái' if sign > 0 else 'phải'))
        corners.sort(key=lambda c: c.entry)
        return [Corner(i + 1, names.get(i, c.name), c.entry, c.apex, c.exit, c.radius, c.turn)
                for i, c in enumerate(corners)]

    def next_corner(self, distance):
        """(corner, metres to its entry). Inside a corner the distance is <= 0."""
        s = distance % self.length
        best = None
        for c in self.corners:
            exit_gap = (c.exit - s) % self.length
            entry_gap = wrap(c.entry - s, self.length)
            if entry_gap <= 0 and exit_gap < (c.exit - c.entry) % self.length + 1:
                return c, entry_gap
            gap = (c.entry - s) % self.length
            if best is None or gap < best[1]:
                best = (c, gap)
        return best


@dataclass(frozen=True)
class Corner:
    number: int
    name: str
    entry: float
    apex: float
    exit: float
    radius: float
    turn: str

    @property
    def label(self):
        return f'T{self.number} {self.name}'.strip()


# ---- Car ----------------------------------------------------------------------------
@dataclass
class Driver:
    name: str
    distance: float
    lane: float
    is_player: bool = False
    speed: float = 0.
    heading: float = 0.      # yaw relative to the track, rad
    yaw_rate: float = 0.     # rad/s, positive = turning right
    steer: float = 0.        # steering column position -1..1
    throttle: float = 0.     # applied inputs, for sound and HUD
    braking: float = 0.
    gear: int = 1
    rpm: float = 1000.
    shift_timer: float = 0.
    slip: float = 0.         # understeer: share of grip demanded beyond the limit
    lat_acc: float = 0.
    long_acc: float = 0.
    surface: str = 'asphalt'
    kerb: float = 0.         # 0..1 wheels on kerb
    gravel: float = 0.       # 0..1 wheels in gravel
    impact: float = 0.       # closing speed of the last impact, m/s
    impact_kind: str = ''
    impact_count: int = 0
    impact_timer: float = 0.
    stuck_timer: float = 0.
    recoveries: int = 0
    target_lane: float = 0.
    finish_time: float = math.inf
    finish_progress: float = 0.
    laps_down: int = 0
    lap_started: float = 0.
    lap_times: list = field(default_factory=list)
    sector_splits: list = field(default_factory=lambda: [None, None, None])
    sector_history: list = field(default_factory=list)
    memo: dict = field(default_factory=dict)

    @property
    def finished(self):
        return math.isfinite(self.finish_time)

    @property
    def laps_done(self):
        return len(self.lap_times)

    # Backwards-compatible name used by older HUD code.
    @property
    def cooldown(self):
        return self.impact_timer

    def hit(self, intensity, kind):
        if intensity < .7:
            return
        if self.impact_timer <= 0 or intensity > self.impact + 1:
            self.impact_count += 1
        self.impact = intensity
        self.impact_kind = kind
        self.impact_timer = 1.2

    def physics(self, track, h, steer_in, gas_in, brake_in, car=CAR):
        """Advance one fixed step. Same rules for every car on the grid."""
        gas, brake = limit(float(gas_in), 0, 1), limit(float(brake_in), 0, 1)
        self.throttle, self.braking = gas, brake
        delta = limit(float(steer_in), -1, 1) - self.steer
        self.steer += limit(delta, -car.steer_rate * h, car.steer_rate * h)
        self.shift_timer = max(0., self.shift_timer - h)
        self.impact_timer = max(0., self.impact_timer - h)
        v = self.speed

        # Each side of the car can be on a different surface.
        left, right = surface_at(self.lane - .85), surface_at(self.lane + .85)
        grip = car.grip * (left.grip + right.grip) / 2
        loss = (left.drag + right.drag) / 2 + v * (left.drag_per_speed + right.drag_per_speed) / 2
        self.kerb = ((left is KERB) + (right is KERB)) / 2
        self.gravel = ((left is GRAVEL) + (right is GRAVEL)) / 2
        self.surface = 'gravel' if self.gravel else 'kerb' if self.kerb else 'asphalt'

        # Longitudinal: engine through the gearbox, brakes, all capped by tyre grip.
        rpm_share = limit((self.rpm - 6000) / 5000, -1, 1)
        torque = .72 + .28 * (1 - rpm_share * rpm_share)
        drive = gas * min(car.traction, car.power * torque / max(v, 5.))
        if self.shift_timer > 0:
            drive *= .25
        wanted = drive - brake * car.brake * (1 if v > .3 else 0)
        long_force = limit(wanted, -grip, grip)
        resist = (car.drag * v * v + car.rolling + loss
                  + (car.engine_brake * (1 - gas) * min(1, v / 8))
                  + GRAVITY * track.slope(self.distance))

        # Lateral: steering asks for a yaw rate, tyres decide how much is possible.
        lock = min(car.max_lock, car.lock_grip_ratio * car.grip * car.wheelbase / max(v, 1.) ** 2)
        wanted_yaw = v * self.steer * lock / car.wheelbase
        combined = 1 - .72 * (long_force / grip) ** 2
        available = grip * math.sqrt(max(.08, combined)) * (1.04 - .06 * gas)
        demand = abs(v * wanted_yaw)
        slip = 0.
        if v > 1 and demand > available:
            slip = (demand - available) / available
            wanted_yaw = math.copysign(available / v, wanted_yaw)   # front washes wide
        self.yaw_rate += (wanted_yaw - self.yaw_rate) * (1 - math.exp(-h / car.yaw_lag))
        self.slip += (slip - self.slip) * (1 - math.exp(-h / .08))
        accel = long_force - resist - car.scrub * min(slip, 1.5)
        if v <= 0 and accel < 0:
            accel = 0.
        self.long_acc = accel
        self.speed = v = max(0., v + accel * h)

        # Move in track coordinates.
        k = track.curvature(self.distance)
        along = v * math.cos(self.heading) / max(.3, 1 + self.lane * k)
        self.heading = limit(self.heading + (self.yaw_rate + k * along) * h, -1.35, 1.35)
        self.lane += v * math.sin(self.heading) * h
        self.distance += along * h
        self.lat_acc = v * self.yaw_rate

        self._gearbox(car, gas)
        self._walls(h)
        self._unstick(h, gas)
        return along

    def _gearbox(self, car, gas):
        top = car.gear_top
        self.rpm = max(1000., car.redline * self.speed / top[self.gear - 1])
        if self.rpm > car.redline * .955 and self.gear < len(top):
            self.gear += 1
            self.shift_timer = car.shift_cut
        elif self.gear > 1 and car.redline * self.speed / top[self.gear - 2] < car.redline * (.80 if gas > .5 else .62):
            self.gear -= 1
        self.rpm = max(1000. + 1400 * gas * (self.speed < 3), car.redline * self.speed / top[self.gear - 1])

    def _walls(self, h):
        reach = WALL - CAR_HALF_WIDTH
        if abs(self.lane) <= reach:
            return
        side = math.copysign(1, self.lane)
        self.lane = side * reach
        normal = self.speed * math.sin(self.heading) * side   # towards the rail
        if normal <= 0:
            return
        along = self.speed * math.cos(self.heading)
        # Glancing touches cost a little; square hits cost a lot. Once per contact,
        # because after the bounce the car is no longer moving into the rail.
        along *= 1 - min(.62, .012 * normal + .006 * normal * normal)
        bounce = -normal * .2
        self.speed = math.hypot(along, bounce)
        self.heading = math.atan2(bounce * side, max(along, .1))
        self.yaw_rate *= .3
        self.hit(normal, 'wall')

    def _unstick(self, h, gas):
        stuck = self.speed < 2.5 and (gas > .4 or abs(self.lane) > KERB_EDGE) and not self.finished
        self.stuck_timer = self.stuck_timer + h if stuck else 0.
        if self.stuck_timer > 3.0:
            self.lane = limit(self.lane, -4.5, 4.5)
            self.heading = self.yaw_rate = 0.
            self.stuck_timer = 0.
            self.recoveries += 1


def collide(a, b, length):
    """Resolve one car-to-car contact. Speed changes only while the cars close in."""
    gap = wrap(b.distance - a.distance, length)
    dn = b.lane - a.lane
    over_s = CAR_LENGTH - abs(gap)
    over_n = 2 * CAR_HALF_WIDTH - abs(dn)
    if over_s <= 0 or over_n <= 0:
        return 0.
    restitution = .25
    if over_s * .45 < over_n:          # nose to tail
        rear, front = (a, b) if gap > 0 else (b, a)
        closing = rear.speed * math.cos(rear.heading) - front.speed * math.cos(front.heading)
        rear.distance -= over_s / 2
        front.distance += over_s / 2
        if closing <= 0:
            return 0.
        push = (1 + restitution) / 2 * closing
        rear.speed = max(0., rear.speed - push)
        front.speed += push * .85
        if closing > 6:                # a hard shove unsettles the car in front
            front.heading += .05 * math.copysign(1, (front.lane - rear.lane) or 1)
    else:                              # side by side
        left, right = (a, b) if dn > 0 else (b, a)
        left.lane -= over_n / 2
        right.lane += over_n / 2
        vl = left.speed * math.sin(left.heading)
        vr = right.speed * math.sin(right.heading)
        closing = vl - vr
        if closing <= 0:
            return 0.
        swap = (1 + restitution) / 2 * closing
        for car, lateral in ((left, vl - swap), (right, vr + swap)):
            if car.speed > 1:
                car.heading = math.asin(limit(lateral / car.speed, -.6, .6))
            car.speed *= 1 - min(.25, .012 * closing)
    for car in (a, b):
        car.hit(closing, 'car')
    return closing


class KeyboardSteer:
    """Turns on/off keys into a progressive steering input.

    Holding a key winds the wheel on gradually (slower at speed), so a short tap
    gives a small correction mid-corner and a long press gives full lock.
    Releasing returns the wheel to centre quickly.
    """

    def __init__(self):
        self.value = 0.

    def reset(self):
        self.value = 0.

    def update(self, dt, left, right, speed):
        want = int(bool(right)) - int(bool(left))
        if want == 0:
            rate = 5.0
        elif want * self.value < 0:
            rate = 6.0                       # counter-steer snaps across centre
        else:
            rate = 2.6 / (1 + speed / 40)    # ~0.4 s to full lock slowly, ~1 s at 200 km/h
        self.value += limit(want - self.value, -rate * dt, rate * dt)
        return self.value


# ---- Race rules ---------------------------------------------------------------------
@dataclass(frozen=True)
class RaceMode:
    title: str
    players: int
    bots: int
    laps: int
    goal: str


MODES = {
    'practice': RaceMode('Luyện tập', 1, 0, 0, 'Chạy tự do'),
    'gp': RaceMode('Grand Prix', 1, 5, 3,
                   'Đua cùng năm đối thủ AI, xuất phát từ vị trí cuối lưới. '
                   'Về đích thứ nhất để giành chiến thắng.'),
    'time': RaceMode('Đua tính giờ', 1, 0, 3,
                     'Chạy đơn trên đường đua trống. Vòng nhanh nhất và tổng thời gian '
                     'ở chế độ lái tay được lưu làm kỷ lục.'),
    'duel': RaceMode('Đối đầu', 2, 0, 3,
                     'Hai người chơi, màn hình chia đôi. '
                     'Người hoàn thành trước giành chiến thắng.'),
    'mixed': RaceMode('Đối đầu cùng AI', 2, 4, 3,
                      'Hai người chơi cùng bốn đối thủ AI. Kết quả đối đầu xét thứ tự về đích '
                      'giữa P1 và P2; thứ hạng chung xét trên toàn đoàn đua.'),
}


def grid_slot(index):
    """Staggered two-by-two grid behind the line (index 0 = pole)."""
    return -7. - 6. * index, (2.4 if index % 2 == 0 else -2.4)


GRID_SLOTS = 6


class CornerTrial:
    """Time only the interval between the entry and exit gates."""

    # Bronze, silver and gold, in milliseconds. Beginner targets allow for
    # webcam cruise at 90 km/h; standard targets follow the circuit's AI pace.
    TARGETS = {
        'beginner': ((5200, 4300, 3750), (8300, 7100, 6200),
                     (5100, 4200, 3650), (12000, 10000, 8800)),
        'standard': ((3900, 3200, 2650), (7100, 5900, 5000),
                     (2850, 2300, 1900), (7300, 6000, 5100)),
    }

    def targets(self, driving):
        return self.TARGETS[driving][self.corner.number - 1]

    @staticmethod
    def record_key(corner, driving):
        return f'col_du_lac_T{corner.number}_{driving}_ms'

    @property
    def duration_ms(self):
        if self.exit_time is None:
            return None
        return round(1000 * (self.exit_time - self.entry_time))

    def medal_level(self, driving, duration_ms):
        if duration_ms is None:
            return 0
        return sum(duration_ms <= target for target in self.targets(driving))

    def __init__(self, track, corner):
        self.corner = corner
        self.entry = corner.entry
        self.exit = self.entry + (corner.exit - corner.entry) % track.length
        self.start = self.entry - 90.
        self.entry_time = self.exit_time = None
        self.entry_speed = self.exit_speed = None

    def advance(self, car, old, speed_before, elapsed, h):
        if car.finished or car.distance <= old:
            return
        for gate, mark in (('entry', self.entry), ('exit', self.exit)):
            if old < mark <= car.distance:
                share = (mark - old) / (car.distance - old)
                when = elapsed + h * share
                speed = speed_before + (car.speed - speed_before) * share
                if gate == 'entry' and self.entry_time is None:
                    self.entry_time, self.entry_speed = when, speed
                elif gate == 'exit' and self.entry_time is not None:
                    self.exit_time, self.exit_speed = when, speed
                    car.finish_time, car.finish_progress = when, mark


class GrandPrix:
    def __init__(self, track, mode='gp', bots=None, laps=None, practice_corner=None):
        from dataclasses import replace
        self.track = track
        self.mode_key = mode
        self.mode = replace(MODES[mode], laps=laps) if laps else MODES[mode]
        self._bot_source = bots
        self.practice_corner = practice_corner if mode == 'practice' else None
        self.reset()

    def reset(self):
        from race_bots import BOT_GRID
        mode = self.mode
        self.trial = CornerTrial(self.track, self.practice_corner) if self.practice_corner else None
        self.elapsed, self.countdown, self._acc = 0., COUNTDOWN, 0.
        self.leader_finished = False
        self.steps = 0
        source = self._bot_source if self._bot_source is not None else BOT_GRID
        self.profiles = list(source[:mode.bots])
        # Bots fill the front of the grid, humans start behind them.
        self.bots = []
        for i, bot in enumerate(self.profiles):
            s, lane = grid_slot(i)
            self.bots.append(Driver(bot.name, s, lane))
        self.players = []
        for i in range(mode.players):
            s, lane = grid_slot(mode.bots + i)
            if mode.players == 1 and mode.bots == 0:
                lane = 0.
            if self.trial:
                s = self.trial.start
            self.players.append(Driver(f'P{i + 1}', s, lane, is_player=True))
        self.drivers = self.players + self.bots
        for driver in self.drivers:
            driver.target_lane = driver.lane

    # -- state -------------------------------------------------------------------
    @property
    def started(self):
        return self.countdown <= 0

    @property
    def finished(self):
        """All human players have taken the chequered flag."""
        return all(p.finished for p in self.players)

    @property
    def all_done(self):
        return all(d.finished for d in self.drivers)

    def progress(self, driver):
        return driver.finish_progress if driver.finished else driver.distance

    def classification(self):
        return sorted(self.drivers, key=lambda d: (-self.progress(d), d.finish_time))

    def rank(self, driver):
        return 1 + self.classification().index(driver)

    def neighbours(self, driver):
        """(car ahead, seconds), (car behind, seconds) in the running order."""
        order = self.classification()
        i = order.index(driver)
        ahead = behind = None
        if i > 0:
            other = order[i - 1]
            ahead = (other, (self.progress(other) - self.progress(driver)) / max(driver.speed, 15.))
        if i + 1 < len(order):
            other = order[i + 1]
            behind = (other, (self.progress(driver) - self.progress(other)) / max(other.speed, 15.))
        return ahead, behind

    def current_lap(self, driver):
        return min(self.mode.laps, driver.laps_done + 1)

    def auto_inputs(self, index=0):
        from race_bots import AUTOPILOT
        return AUTOPILOT.controls(self.players[index], self.track, self.drivers)

    # -- simulation --------------------------------------------------------------
    def update(self, dt, *player_inputs):
        if len(player_inputs) != len(self.players):
            raise ValueError('Each player needs a steering, throttle and brake input.')
        if self.all_done:
            return
        if self.countdown > 0:
            for player, (_, gas, _b) in zip(self.players, player_inputs):
                player.throttle = float(gas)       # free revs on the grid
                player.rpm += ((1000 + 6000 * float(gas)) - player.rpm) * min(1, dt * 6)
            wait = min(self.countdown, dt)
            self.countdown -= wait
            dt -= wait
            if dt <= 0:
                return
        self._acc += dt
        while self._acc >= STEP - 1e-9:
            self._acc -= STEP
            self.step(STEP, player_inputs)

    def step(self, h, player_inputs):
        from race_bots import AUTOPILOT
        self.steps += 1
        controls = []
        for car, given in zip(self.players, player_inputs):
            controls.append(self._cooldown_lap(car, AUTOPILOT) if car.finished else given)
        for bot, car in zip(self.profiles, self.bots):
            if car.finished:
                controls.append(self._cooldown_lap(car, bot))
            elif self.steps % 4 == 1 or 'last' not in car.memo:   # bots think at 30 Hz
                car.memo['last'] = bot.controls(car, self.track, self.drivers)
                controls.append(car.memo['last'])
            else:
                controls.append(car.memo['last'])
        old_positions = [car.distance for car in self.drivers]
        if self.trial:
            speed_before = self.players[0].speed
        for car, control in zip(self.drivers, controls):
            car.physics(self.track, h, *control)
        racing = [d for d in self.drivers if not d.finished]
        for i, a in enumerate(racing):
            for b in racing[i + 1:]:
                collide(a, b, self.track.length)
        # Contacts can push a car across a timing line too.
        for car, old in zip(self.drivers, old_positions):
            if self.trial:
                self.trial.advance(car, old, speed_before, self.elapsed, h)
                continue
            self._check_sectors(car, old, h)
            self._check_line(car, old, h)
        self.elapsed += h

    def _cooldown_lap(self, car, bot):
        steer, gas, brake = bot.controls(car, self.track, [car])
        if car.speed > 30:
            gas, brake = 0., max(brake, .25)
        return steer, gas, brake

    def _check_sectors(self, car, old, h):
        """Interpolate crossing times at thirds of the circuit, once per sector."""
        if car.finished or car.distance <= old:
            return
        base = car.laps_done * self.track.length
        for i in range(3):
            mark = base + (self.track.length if i == 2 else (i + 1) * self.track.length / 3)
            if car.sector_splits[i] is None and old < mark <= car.distance:
                car.sector_splits[i] = self.elapsed + h * (mark - old) / (car.distance - old) - car.lap_started

    def _check_line(self, car, old, h):
        if car.finished:
            return
        line = (car.laps_done + 1) * self.track.length
        if not (old < line <= car.distance):
            return
        moved = max(car.distance - old, 1e-6)
        crossing = self.elapsed + h * (line - old) / moved
        car.lap_times.append(crossing - car.lap_started)
        # Keep an entry for every lap, including incomplete telemetry after a reset/teleport.
        splits = car.sector_splits
        car.sector_history.append(tuple(
            splits[i] - (splits[i - 1] if i else 0.)
            if splits[i] is not None and (i == 0 or splits[i - 1] is not None) else None
            for i in range(3)))
        car.sector_splits = [None, None, None]
        car.lap_started = crossing
        if self.mode_key != 'practice' and (car.laps_done >= self.mode.laps or self.leader_finished):
            car.finish_time = crossing
            car.finish_progress = line
            car.laps_down = self.mode.laps - car.laps_done
            self.leader_finished = True
