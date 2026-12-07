"""Optional webcam driving, loaded only when a player presses C.

One player:  hold both hands up, tilt them like a wheel to steer,
             pinch thumb + index on the right hand for throttle, left hand to brake.
Two players: stand side by side. The mirrored image is split down the middle:
             the person on the left drives P1 (left screen), on the right P2.
             Each person needs both hands inside their own half.

The gesture maths (assign_hands, read_player) is plain Python on (x, y) points
so it can be tested without a camera; see test_alpine_modes.py.
"""
import math
import sys
import threading
import time

LOST = (0., 0., 1.)            # no hands: steer straight, brake


def preload():
    """Import OpenCV + MediaPipe before Panda3D starts.

    On Windows, MediaPipe's DLLs fail to initialise if Panda3D's are loaded first
    ("DLL initialization routine failed"). Call this before importing alpine_gp.
    Returns False when the optional camera packages are not installed.
    """
    try:
        import cv2          # noqa: F401
        import mediapipe    # noqa: F401
        return True
    except Exception:
        return False


def pinch(points):
    """0 (open) .. 1 (thumb tip on index tip), scaled by the size of the hand."""
    scale = math.dist(points[0], points[5])
    gap = math.dist(points[4], points[8])
    return max(0., min(1., (.82 - gap / max(scale, .01)) / .22))


def hand_area(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


def assign_hands(hands, players):
    """Split detected hands between players.

    hands: list of 21-point hands in mirrored, normalised image coordinates.
    Returns one entry per player: (left_hand, right_hand) or None.
    Hands are given to the half of the image their wrist is in; inside a half the
    two biggest hands win (people further back are ignored) and are ordered by x.
    """
    halves = [[] for _ in range(players)]
    for hand in hands:
        index = min(players - 1, int(hand[0][0] * players))
        halves[index].append(hand)
    result = []
    for group in halves:
        if len(group) < 2:
            result.append(None)
            continue
        pair = sorted(sorted(group, key=hand_area, reverse=True)[:2], key=lambda h: h[0][0])
        result.append((pair[0], pair[1]))
    return result


def read_player(pair, aspect=4 / 3, max_angle=28.):
    """(steer, throttle, brake) from one player's two hands."""
    left, right = pair
    a, b = left[5], right[5]
    angle = math.degrees(math.atan2((b[1] - a[1]), (b[0] - a[0]) * aspect))
    steer = max(-1., min(1., angle / max_angle))
    if abs(steer) < .04:
        steer = 0.
    return steer, pinch(right), pinch(left)


class HandController:
    def __init__(self, camera_index=0, players=1):
        self.camera_index = camera_index
        self.players = players
        self.samples = [(0.,) + LOST for _ in range(players)]
        self.preview = None
        self.state = 'opening'
        self.detected_since = 0.
        self.detected = [False] * players
        self.message = "Đang mở camera…"
        self._stop = threading.Event()

    @property
    def sample(self):
        return self.samples[0]

    @property
    def ready(self):
        now = time.monotonic()
        return (not self._stop.is_set() and self.state == 'ready' and all(self.detected)
                and all(now - sample[0] < .5 for sample in self.samples))

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="hand-camera").start()

    def stop(self):
        self._stop.set()
        self.state = 'stopped'

    def _run(self):
        cap = tracker = None
        try:
            import cv2
            import mediapipe as mp
            if self._stop.is_set():
                return
            if not hasattr(mp, "solutions"):
                raise RuntimeError("Cần MediaPipe 0.10.21; xem requirements-camera.txt")
            # DirectShow also supports the virtual webcams commonly used on Windows.
            cap = cv2.VideoCapture(self.camera_index, cv2.CAP_DSHOW) if sys.platform == 'win32' else cv2.VideoCapture(self.camera_index)
            if not cap.isOpened() and sys.platform == 'win32':
                cap.release()
                cap = cv2.VideoCapture(self.camera_index)
            if not cap.isOpened():
                raise RuntimeError(f"Không mở được camera {self.camera_index}. Bấm CAM để đổi thiết bị hoặc chọn Bàn phím.")
            wide = self.players == 2
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280 if wide else 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720 if wide else 480)
            tracker = mp.solutions.hands.Hands(max_num_hands=2 * self.players, model_complexity=0,
                                               min_detection_confidence=.65, min_tracking_confidence=.6)
            self.state = 'ready'
            smooth = [[0., 0., 0.] for _ in range(self.players)]
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError("Mất kết nối camera; xe đang phanh. Bấm C để tắt camera")
                frame = cv2.flip(frame, 1)
                h, w = frame.shape[:2]
                result = tracker.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                hands = []
                for lm in result.multi_hand_landmarks or []:
                    hands.append([(p.x, p.y) for p in lm.landmark])
                    mp.solutions.drawing_utils.draw_landmarks(frame, lm, mp.solutions.hands.HAND_CONNECTIONS)
                now = time.monotonic()
                status = []
                for i, pair in enumerate(assign_hands(hands, self.players)):
                    state = smooth[i]
                    if pair is None:
                        self.detected[i] = False
                        smooth[i] = [0., 0., 1.]
                        self.samples[i] = (now,) + LOST
                        status.append(f"P{i + 1}: thiếu tay, đang phanh")
                        x = int((i + .5) / self.players * w) - 120
                        cv2.putText(frame, f"P{i + 1}: THIEU TAY", (max(4, x), 44),
                                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, (40, 40, 255), 3)
                        continue
                    steer, gas, brake = read_player(pair, w / h)
                    state[0] += (steer - state[0]) * .3
                    state[1] += (gas - state[1]) * .35
                    state[2] += (brake - state[2]) * .35
                    self.samples[i] = (now, *state)
                    self.detected[i] = True
                    status.append(f"P{i + 1}: OK")
                    # Box around the two hands that drive this car.
                    xs = [p[0] for hand in pair for p in hand]
                    ys = [p[1] for hand in pair for p in hand]
                    x0, y0 = int(min(xs) * w) - 12, int(min(ys) * h) - 12
                    x1, y1 = int(max(xs) * w) + 12, int(max(ys) * h) + 12
                    color = (40, 120, 255) if i == 0 else (255, 190, 60)
                    cv2.rectangle(frame, (x0, y0), (x1, y1), (60, 220, 90), 3)
                    cv2.putText(frame, f"P{i + 1}  lai {steer:+.1f}  ga {gas:.1f}  phanh {brake:.1f}",
                                (max(4, x0), max(28, y0 - 10)), cv2.FONT_HERSHEY_SIMPLEX, .8, color, 2)
                if all(self.detected):
                    self.detected_since = self.detected_since or now
                else:
                    self.detected_since = 0.
                if self.players == 2:
                    cv2.line(frame, (w // 2, 0), (w // 2, h), (255, 255, 255), 2)
                    self.message = ("CAMERA 2 NGƯỜI — trái: P1, phải: P2. Mỗi người giơ 2 tay trong nửa của mình.   "
                                    + "   ".join(status))
                else:
                    self.message = ("CAMERA — nghiêng 2 tay để lái; chụm cái + trỏ tay phải: ga, tay trái: phanh."
                                    if pair_ok(status) else
                                    "CAMERA — đưa đủ 2 tay vào khung hình. Đang phanh; vẫn dùng được bàn phím.")
                small = cv2.resize(frame, (320, 180) if self.players == 2 else (240, 180))
                rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
                self.preview = f"P6\n{small.shape[1]} {small.shape[0]}\n255\n".encode() + rgb.tobytes()
        except ImportError:
            self.state = 'error'
            self.message = "Thiếu thư viện camera. Xem requirements-camera.txt; vẫn chơi bàn phím được."
        except Exception as exc:
            self.state = 'error'
            self.message = str(exc)
        finally:
            self.detected = [False] * self.players
            self.samples = [(0.,) + LOST for _ in range(self.players)]
            if tracker is not None:
                tracker.close()
            if cap is not None:
                cap.release()


def pair_ok(status):
    return all(s.endswith("OK") for s in status)
