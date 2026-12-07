"""Procedural sound for Turbo Racers. Every sample is synthesised here, so the game
ships no third-party audio (nothing to license or credit)."""
import math
import random
import tempfile
import wave
from array import array
from pathlib import Path

RATE = 22050
ENGINE_BASE_RPM = 3000.     # the engine loop is recorded at this rpm


def _write(folder, name, samples):
    path = Path(folder) / f'{name}.wav'
    peak = max(1e-6, max(abs(v) for v in samples))
    data = array('h', (int(26000 * v / peak) for v in samples))
    with wave.open(str(path), 'wb') as out:
        out.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        out.writeframes(data.tobytes())
    return path


def _loop_fade(samples, overlap=900):
    """Cross-fade the tail into the head so a loop has no click."""
    n = len(samples)
    out = samples[:n - overlap]
    for i in range(overlap):
        f = i / overlap
        out[i] = out[i] * f + samples[n - overlap + i] * (1 - f)
    return out


def synthesise(folder):
    rng = random.Random(4)
    files = {}
    # Engine: four-cylinder firing at 100 Hz (3000 rpm) with an uneven sub-harmonic.
    grain = [rng.uniform(-1, 1) for _ in range(441)]
    engine = []
    for i in range(RATE):
        phase = math.tau * 100 * i / RATE
        v = sum(math.sin(k * phase + .7 * k) / k ** .85 for k in range(1, 11))
        v += .45 * math.sin(phase / 2) + .25 * grain[i % 441]
        engine.append(v)
    files['engine'] = _write(folder, 'engine', engine)
    # Tyre squeal: a wobbling 950 Hz tone over hiss; whole cycles so it loops cleanly.
    squeal = []
    smooth = 0.
    for i in range(RATE):
        t = i / RATE
        phase = math.tau * (950 * t - 40 / (math.tau * 7) * math.cos(math.tau * 7 * t))
        smooth += (rng.uniform(-1, 1) - smooth) * .35
        squeal.append(math.sin(phase) * .8 + .35 * math.sin(2 * phase) + .5 * smooth)
    files['tyre'] = _write(folder, 'tyre', squeal)
    # Gravel: low rumbling noise with crackle.
    gravel, low = [], 0.
    for i in range(RATE + 900):
        low += (rng.uniform(-1, 1) - low) * .06
        crackle = rng.uniform(-1, 1) if rng.random() < .03 else 0.
        gravel.append(low * 3 + .6 * crackle)
    files['gravel'] = _write(folder, 'gravel', _loop_fade(gravel))
    # Kerb: 16 thumps per second; play rate follows speed.
    kerb = []
    for i in range(RATE):
        t = (i % (RATE // 16)) / RATE
        kerb.append(math.sin(math.tau * 85 * t) * math.exp(-t * 55) + .1 * rng.uniform(-1, 1) * math.exp(-t * 90))
    files['kerb'] = _write(folder, 'kerb', kerb)
    # Impacts: a short knock and a heavy crash.
    knock = []
    for i in range(int(RATE * .18)):
        t = i / RATE
        knock.append((math.sin(math.tau * 170 * t) + .6 * rng.uniform(-1, 1)) * math.exp(-t * 32))
    files['knock'] = _write(folder, 'knock', knock)
    crash = []
    low = 0.
    for i in range(int(RATE * .8)):
        t = i / RATE
        low += (rng.uniform(-1, 1) - low) * .25
        ring = .35 * (math.sin(math.tau * 430 * t) + math.sin(math.tau * 687 * t)) * math.exp(-t * 6)
        crash.append((1.3 * low + .9 * math.sin(math.tau * 55 * t)) * math.exp(-t * 7) + ring)
    files['crash'] = _write(folder, 'crash', crash)
    # Start lights.
    for name, freq, length in (('beep', 660, .22), ('go', 990, .6)):
        tone = [math.sin(math.tau * freq * i / RATE) * min(1, (length * RATE - i) / 800)
                for i in range(int(RATE * length))]
        files[name] = _write(folder, name, tone)
    return files


class SoundKit:
    """Loads the synthesised sounds once; CarSound instances share the files."""

    def __init__(self, loader):
        from panda3d.core import Filename
        self.loader = loader
        # Keep generated files on the game's drive: restricted Windows profiles
        # can let Python write TEMP while Panda3D cannot read that location.
        self.folder = tempfile.TemporaryDirectory(prefix='turboracers-',
                                                   dir=Path(__file__).resolve().parent)
        self.files = {k: Filename.from_os_specific(str(v)) for k, v in synthesise(self.folder.name).items()}
        self.beep = self.load('beep')
        self.go = self.load('go')

    def load(self, name, loop=False, volume=1.):
        sound = self.loader.loadSfx(self.files[name])
        sound.setLoop(loop)
        sound.setVolume(volume)
        return sound

    def car(self):
        return CarSound(self)


class CarSound:
    def __init__(self, kit):
        self.engine = kit.load('engine', True, 0)
        self.tyre = kit.load('tyre', True, 0)
        self.gravel = kit.load('gravel', True, 0)
        self.kerb = kit.load('kerb', True, 0)
        self.knock = kit.load('knock')
        self.crash = kit.load('crash')
        self.loops = (self.engine, self.tyre, self.gravel, self.kerb)
        for sound in self.loops:
            sound.play()
        self.seen = 0

    def update(self, car, volume):
        """volume: 0 mutes, 1 is full mix for the player's own car."""
        rpm = car.rpm
        self.engine.setPlayRate(min(2.7, max(.33, rpm / ENGINE_BASE_RPM)))
        cut = .55 if car.shift_timer > 0 else 1.     # the gear change is audible
        self.engine.setVolume(volume * (.07 + .17 * car.throttle) * cut)
        moving = min(1., car.speed / 12)
        squeal = min(.55, max(0., car.slip - .05) * .7) * moving
        self.tyre.setVolume(volume * squeal)
        self.tyre.setPlayRate(.9 + .2 * min(1., car.slip))
        self.gravel.setVolume(volume * .7 * car.gravel * min(1., car.speed / 25))
        self.gravel.setPlayRate(.7 + .5 * min(1., car.speed / 50))
        self.kerb.setVolume(volume * .6 * car.kerb * moving)
        self.kerb.setPlayRate(max(.3, min(2.5, car.speed / 30)))
        if car.impact_count != self.seen:
            self.seen = car.impact_count
            if volume > 0:
                hit = self.crash if car.impact > 6 else self.knock
                hit.setVolume(volume * min(1., .25 + car.impact / 9))
                hit.play()

    def silence(self):
        for sound in self.loops:
            sound.setVolume(0)

    def stop(self):
        for sound in self.loops + (self.knock, self.crash):
            sound.stop()
