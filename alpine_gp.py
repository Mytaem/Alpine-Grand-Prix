"""Turbo Racers | Alpine Grand Prix: window, input, cameras, HUD and sound.

The race itself (physics, AI, rules) lives in alpine_race.py and race_bots.py and
runs without this file; see simulate_race.py and the tests.

Flow:  menu -> briefing -> race (start lights, racing) -> results
       results: Enter / R race again, Tab change mode.
"""
import gc
import json
import math
import os
import time
from pathlib import Path

from panda3d.core import (AmbientLight, AntialiasAttrib, BitMask32, CardMaker, ClockObject,
                          ColorWriteAttrib, DepthOffsetAttrib, RenderState,
                          DirectionalLight, Filename, Fog, KeyboardButton, LineSegs, Material,
                          ModifierButtons, PNMImage, Point3, StringStream, TextNode, Texture,
                          TransparencyAttrib, Vec3, loadPrcFileData)
from direct.showbase.ShowBase import ShowBase
from direct.gui.OnscreenText import OnscreenText
from direct.gui.DirectGui import DirectButton, DGG

from alpine_race import CAR, MODES, Circuit, CornerTrial, GrandPrix, KeyboardSteer, limit
from race_bots import grid_for
from alpine_scene import Mesh, build_car, build_medal, build_signs, build_world, rgb
from alpine_audio import SoundKit
from alpine_effects import TrackEffects
from alpine_replay import Director, GhostLap, LapTracer, Recorder, Replay
from alpine_studio import Showroom, coat
from alpine_menu import RaceMenu
from alpine_assists import DrivingGuide, nearby_sides, speed_cue
from alpine_timing import ideal_lap, sector_rows
from driving_controls import beginner_controls, beginner_hand_controls

RECORDS = Path(__file__).with_name('records.json')
SETTINGS = Path(__file__).with_name('settings.json')
GHOST = Path(__file__).with_name('ghost.json')
DEFAULTS = {'difficulty': 'normal', 'laps': 3, 'volume': 8, 'fullscreen': False, 'camera': 2,
            'detail': False, 'assists': True, 'driving': 'beginner', 'input': 'keyboard'}
OPTIONS = (('detail', 'HUD chi tiết', (False, True), None), ('difficulty', 'ĐỘ KHÓ ĐỐI THỦ', ('easy', 'normal', 'hard'),
            {'easy': 'Dễ', 'normal': 'Tiêu chuẩn', 'hard': 'Khó'}),
           ('laps', 'SỐ VÒNG ĐUA', (1, 3, 5), None),
           ('volume', 'ÂM LƯỢNG', tuple(range(11)), None),
           ('fullscreen', 'TOÀN MÀN HÌNH', (False, True), {False: 'Tắt', True: 'Bật'}),
           ('camera', 'WEBCAM', (0, 1, 2, 3), None),
           ('assists', 'HỖ TRỢ LÁI', (False, True), {False: 'Tắt', True: 'Bật'}),
           ('driving', 'CÁCH LÁI', ('beginner', 'standard'),
            {'beginner': 'Dễ lái', 'standard': 'Tự điều khiển'}))
CAR_COLORS = ('c8281e', '1f5aa0', 'd9a521', 'c9ccce', '2f6a4c', '2b2e33')
PAINT_NAMES = ('Đỏ đua', 'Xanh biển', 'Vàng kim', 'Bạc', 'Xanh rêu', 'Than chì')

# Broadcast-style palette.
PANEL = (.055, .065, .075, .90)
PANEL_LIGHT = (.11, .125, .14, .92)
ACCENT = (.10, .57, .51, 1)
P1_COLOR, P2_COLOR = (.95, .33, .22, 1), (.36, .66, 1, 1)
WHITE, GREY, DIM = (1, 1, 1, 1), (.66, .70, .73, 1), (.42, .46, .50, 1)
GREEN, YELLOW, RED, PURPLE = (.30, .86, .45, 1), (1, .80, .20, 1), (1, .30, .25, 1), (.72, .48, 1, 1)
MEDAL_NAMES = ('Đồng', 'Bạc', 'Vàng')
MEDAL_COLORS = tuple(rgb(c) for c in ('cc895a', 'bacbd8', 'f3c655'))


def trial_seconds(ms):
    return f'{ms / 1000:.3f} s'.replace('.', ',')

def lap_clock(seconds):
    if not math.isfinite(seconds):
        return '-:--.---'
    return f'{int(seconds) // 60}:{seconds % 60:06.3f}'


def code(driver):
    return driver.name if driver.is_player else driver.name[:3].upper()


def angle_diff(a, b):
    return (a - b + math.pi) % math.tau - math.pi


def panel(parent, x, z, width, height, color):
    card = CardMaker('panel')
    card.set_frame(0, width, -height, 0)
    node = parent.attach_new_node(card.generate())
    node.set_pos(x, 0, z)
    node.set_color(*color)
    node.set_transparency(TransparencyAttrib.M_alpha)
    return node


class Label:
    """OnscreenText that only rebuilds its geometry when the text changes."""

    def __init__(self, font, parent, x, z, size, color=WHITE, align=TextNode.A_left, text='', shadow=True):
        self.text = text
        self.color = color
        self.node = OnscreenText(text=text, parent=parent, pos=(x, z), scale=size, fg=color,
                                 align=align, font=font, mayChange=True,
                                 shadow=(0, 0, 0, .6) if shadow else None)

    def set(self, text, color=None):
        if text != self.text:
            self.node.setText(text)
            self.text = text
        if color is not None and color != self.color:
            self.node.setFg(color)
            self.color = color

    def hide(self):
        self.node.hide()

    def show(self):
        self.node.show()


class Group:
    """Shows and hides nodes that live under different screen anchors."""

    def __init__(self, *nodes):
        self.nodes = nodes

    def show(self):
        for node in self.nodes:
            node.show()

    def hide(self):
        for node in self.nodes:
            node.hide()


class ChaseCam:
    """Low chase camera. Its yaw lags the car, so turn-in and slides are visible."""
    VIEWS = ((6.3, 2.05, .95), (9.0, 3.1, 1.15))     # distance, height, look height

    def __init__(self):
        self.pos = None
        self.yaw = 0.
        self.view = 0
        self.shake_phase = 0.

    def reset(self):
        self.pos = None

    def update(self, camera, lens, track, car, dt, base_fov):
        s = car.distance
        x, y, z = track.point(s, car.lane)
        car_yaw = track.direction(s) - car.heading
        if self.view == len(self.VIEWS):
            # Mount just ahead of the windscreen. The bonnet stays in frame
            # while the viewing angle follows the road grade over crests.
            fx, fy = math.cos(car_yaw), math.sin(car_yaw)
            grade = track.slope(s)
            camera.set_pos(x + fx*.72, y + fy*.72, z + 1.36 + .72*grade)
            camera.look_at(Point3(x + fx*32, y + fy*32, z + 1.36 + 32*(grade-.07)))
            lens.set_fov(base_fov + 8 + car.speed*.055)
            return
        if self.pos is None:
            self.yaw = car_yaw
        self.yaw += angle_diff(car_yaw, self.yaw) * (1 - math.exp(-dt / .22))
        dist, height, look_h = self.VIEWS[self.view]
        fx, fy = math.cos(self.yaw), math.sin(self.yaw)
        want = Vec3(x - fx * dist, y - fy * dist, z + height)
        want.z = max(want.z, track.height(s - dist) + 1.4)      # stay above the road over crests
        if self.pos is None:
            self.pos = Vec3(want)
        self.pos += (want - self.pos) * (1 - math.exp(-dt / .06))
        ax, ay, az = track.point(s + 12 + car.speed * .3, car.lane * .5)
        target = Point3((x + fx * 8 + ax) / 2, (y + fy * 8 + ay) / 2, max(z + look_h, az + .8))
        # Road texture through the suspension: kerbs buzz, gravel rumbles, impacts jolt.
        self.shake_phase += dt * (25 + car.speed)
        amp = (.025 * car.kerb + .06 * car.gravel) * min(1., car.speed / 20)
        if car.impact_timer > .9:
            amp += .015 * min(car.impact, 12)
        jitter = Vec3(math.sin(self.shake_phase * 1.7) * amp, 0, math.sin(self.shake_phase * 2.3) * amp)
        camera.set_pos(self.pos + jitter)
        camera.look_at(target)
        lens.set_fov(base_fov + car.speed * .10)


class PlayerHud:
    """Timing tower, lap timing, speed cluster, map, messages and start lights."""
    ROWS = 6

    def __init__(self, app, accent):
        self.app = app
        self.accent = accent
        bold, body = app.font, app.font_body
        self.root = app.aspect2d.attach_new_node('player hud')
        self.tl = self.root.attach_new_node('tower')
        self.tr = self.root.attach_new_node('timing')
        self.br = self.root.attach_new_node('speed')
        self.bl = self.root.attach_new_node('map')
        self.mid = self.root.attach_new_node('centre')
        self.top = self.root.attach_new_node('lights')
        # Timing tower.
        panel(self.tl, .03, -.03, .50, .085, ACCENT)
        self.title = Label(bold, self.tl, .055, -.088, .036, WHITE)
        self.lap = Label(bold, self.tl, .505, -.088, .036, WHITE, TextNode.A_right)
        self.rows = []
        for r in range(self.ROWS):
            z = -.115 - r * .062
            back = panel(self.tl, .03, z, .50, .058, PANEL)
            badge = panel(self.tl, .03, z, .065, .058, PANEL_LIGHT)
            pos = Label(bold, self.tl, .0625, z - .042, .032, WHITE, TextNode.A_center, shadow=False)
            name = Label(bold, self.tl, .115, z - .042, .032, WHITE, shadow=False)
            gap = Label(body, self.tl, .505, z - .042, .030, GREY, TextNode.A_right, shadow=False)
            self.rows.append((back, badge, pos, name, gap))
        # Lap timing.
        panel(self.tr, -.60, -.03, .57, .315, PANEL)
        panel(self.tr, -.60, -.03, .57, .006, accent)
        Label(body, self.tr, -.565, -.083, .028, GREY, text='VÒNG HIỆN TẠI', shadow=False)
        self.current = Label(bold, self.tr, -.565, -.165, .068, WHITE, shadow=False)
        Label(body, self.tr, -.565, -.218, .028, GREY, text='TỐT NHẤT', shadow=False)
        self.best = Label(bold, self.tr, -.07, -.218, .030, WHITE, TextNode.A_right, shadow=False)
        Label(body, self.tr, -.565, -.263, .028, GREY, text='VÒNG TRƯỚC', shadow=False)
        self.last = Label(bold, self.tr, -.22, -.263, .030, WHITE, TextNode.A_right, shadow=False)
        self.delta = Label(bold, self.tr, -.07, -.263, .030, GREY, TextNode.A_right, shadow=False)
        self.ghost_label = Label(body, self.tr, -.565, -.308, .028, GREY, shadow=False)
        self.ghost_delta = Label(bold, self.tr, -.07, -.308, .030, GREY, TextNode.A_right, shadow=False)
        # Sector timing stays below the existing lap/ghost panel in both layouts.
        self.sector_panel = self.tr.attach_new_node('sectors')
        panel(self.sector_panel, -.60, -.36, .57, .235, PANEL)
        Label(body, self.sector_panel, -.565, -.401, .025, GREY,
              text='CHẶNG    THỜI GIAN       SO VỚI TỐT NHẤT', shadow=False)
        self.sectors = []
        self.sector_badges = []
        for i in range(3):
            z = -.45 - i * .06
            self.sector_badges.append(Label(bold, self.sector_panel, -.565, z, .028, GREY,
                                            text=f'S{i + 1}', shadow=False))
            duration = Label(bold, self.sector_panel, -.27, z, .029, WHITE, TextNode.A_right, shadow=False)
            delta = Label(body, self.sector_panel, -.07, z, .028, GREY, TextNode.A_right, shadow=False)
            self.sectors.append((duration, delta))
        # Speed cluster: rpm segments with shift lights, speed, gear.
        panel(self.br, -.56, .34, .53, .31, PANEL)
        self.segments = [panel(self.br, -.535 + i * .0405, .315, .034, .03, (.2, .22, .24, 1)) for i in range(12)]
        self.speed = Label(bold, self.br, -.20, .135, .115, WHITE, TextNode.A_right, shadow=False)
        Label(body, self.br, -.19, .135, .03, GREY, text='KM/H', shadow=False)
        panel(self.br, -.535, .245, .12, .15, PANEL_LIGHT)
        self.gear = Label(bold, self.br, -.475, .14, .08, WHITE, TextNode.A_center, shadow=False)
        self.mode = Label(body, self.br, -.535, .062, .026, GREY, shadow=False)
        # Map and next corner.
        self.map = app.make_map(self.bl)
        self.corner_back = panel(self.mid, -.30, .57, .60, .065, PANEL)
        self.corner = Label(bold, self.mid, 0, .523, .03, WHITE, TextNode.A_center, shadow=False)
        self.coach_back = panel(self.mid, -.32, .66, .64, .08, PANEL)
        self.coach = Label(bold, self.mid, 0, .605, .034, GREEN, TextNode.A_center, shadow=False)
        self.side_left = Label(bold, self.mid, -1.2, -.22, .036, YELLOW,
                               TextNode.A_center, shadow=False)
        self.side_right = Label(bold, self.mid, 1.2, -.22, .036, YELLOW,
                                TextNode.A_center, shadow=False)
        # Message banner.
        self.banner = panel(self.mid, -.55, .47, 1.10, .17, PANEL)
        self.banner_bar = panel(self.mid, -.55, .47, .012, .17, ACCENT)
        self.notice = Label(bold, self.mid, 0, .375, .062, WHITE, TextNode.A_center, shadow=False)
        self.sub = Label(body, self.mid, 0, .325, .032, GREY, TextNode.A_center, shadow=False)
        # Five start lights in a housing.
        self.light_box = panel(self.top, -.37, .86, .74, .16, (.03, .03, .035, .95))
        self.lights = [panel(self.top, -.335 + i * .14, .835, .11, .11, (.16, .05, .05, 1)) for i in range(5)]

    def place(self, left, right, compact):
        scale = .80 if compact else 1.
        for node in (self.tl, self.tr, self.br, self.bl):
            node.set_scale(scale)
        self.tl.set_pos(left, 0, 1)
        self.tr.set_pos(right, 0, 1)
        self.br.set_pos(right, 0, -1)
        self.bl.set_pos(left, 0, -1)
        self.mid.set_pos((left + right) / 2, 0, 0)
        self.mid.set_scale(.85 if compact else 1.)
        self.top.set_pos((left + right) / 2, 0, 0)
        self.top.set_scale(.8 if compact else 1.)

    def show(self, visible):
        self.root.show() if visible else self.root.hide()

    def message(self, title, detail='', color=WHITE):
        if title or detail:
            self.banner.show()
            self.banner_bar.show()
            self.banner_bar.set_color(*(color if color != WHITE else ACCENT))
        else:
            self.banner.hide()
            self.banner_bar.hide()
        self.notice.set(title, color)
        self.sub.set(detail)


class Board:
    """Centre panel for menu, briefing, pause and results. Labels are pooled by key."""

    def __init__(self, app):
        self.app = app
        self.root = app.aspect2d.attach_new_node('board')
        self.root.set_bin('fixed', 10)
        self.back = panel(self.root, -.92, .78, 1.84, 1.56, (.045, .052, .06, .96))
        self.band = panel(self.root, -.92, .78, 1.84, .008, ACCENT)
        # Bars always draw below text, whatever order they were created in.
        self.bar_layer = self.root.attach_new_node('bars')
        self.bar_layer.set_bin('fixed', 11)
        self.text_layer = self.root.attach_new_node('text')
        self.text_layer.set_bin('fixed', 12)
        self.labels = {}
        self.bars = {}
        self.used = set()

    def begin(self):
        self.used = set()

    def text(self, key, x, z, size, text, color=WHITE, align=TextNode.A_left, bold=True):
        label = self.labels.get(key)
        if label is None:
            font = self.app.font if bold else self.app.font_body
            label = self.labels[key] = Label(font, self.text_layer, x, z, size, color, align, shadow=False)
        label.set(text, color)
        label.show()
        self.used.add(key)

    def bar(self, key, x, z, width, height, color):
        node = self.bars.get(key)
        if node is None:
            node = self.bars[key] = panel(self.bar_layer, x, z, width, height, color)
        node.set_color(*color)
        node.show()
        self.used.add(key)

    def end(self):
        for key, label in self.labels.items():
            if key not in self.used:
                label.hide()
        for key, node in self.bars.items():
            if key not in self.used:
                node.hide()


class AlpineGP(ShowBase):
    def __init__(self, auto=False, camera_index=None, bench=None, hands=False):
        self.bench = bench
        size = bench.get('size', '1280 720') if bench else '1280 720'
        loadPrcFileData('', f'window-title TURBO RACERS | Alpine Grand Prix\nwin-size {size}\n'
                        'framebuffer-multisample 1\nmultisamples 4\n'
                        f'sync-video {"false" if bench else "true"}\n'
                        'textures-power-2 none\nnotify-level-device error')
        super().__init__()
        self.disableMouse()
        self.clock = ClockObject.get_global_clock()
        # Keys are polled per player; modifiers must not swallow P1/P2 keys.
        self.mouseWatcherNode.set_modifier_buttons(ModifierButtons())
        self.buttonThrowers[0].node().set_modifier_buttons(ModifierButtons())
        self.track = Circuit()
        self.practice_index = 0
        self.trial_gates = None
        self.mode_key = 'gp'
        self.race = GrandPrix(self.track, 'gp')
        self.state = 'menu'
        self.paused = self.muted = False
        self.auto = self.used_auto = auto
        self.used_assisted = False
        self.hands = None
        self.preview_at = 0
        self.results_at = None
        self.records = self.load_records()
        self.settings = self.load_settings()
        if camera_index is not None:
            self.settings['camera'] = camera_index
        self.record_note = ''
        self.steer_filters = [KeyboardSteer(), KeyboardSteer()]
        self.chase = [ChaseCam(), ChaseCam()]
        self.flash = [('', 0.), ('', 0.)]
        self.race_recorder = Recorder()
        self.replay = None
        self.tracer = None
        self.ghost = GhostLap.load(GHOST)
        self.load_fonts()
        self.make_world()
        self.make_cameras()
        self.driving_guide = DrivingGuide(self.track)
        self.guide_roots = [self.render.attach_new_node(f'driving guide {i}') for i in range(2)]
        for i, root in enumerate(self.guide_roots):
            root.hide(BitMask32.all_on())
            root.show(BitMask32.bit(i + 1))
            root.set_light_off()
            root.set_depth_offset(2)
        self.guide_at = -1.
        self.director = Director(self.track)
        self.tracer = LapTracer(self.track)
        self.make_replay_ui()
        self.huds = [PlayerHud(self, P1_COLOR), PlayerHud(self, P2_COLOR)]
        self.factory_grid = tuple(zip(self.cars, self.nameplates))
        self.apply_paint()
        self.board = Board(self)
        self.medals = [build_medal(self.board.root, color) for color in MEDAL_COLORS]
        self.camera_names = tuple(f'Camera {i}' for i in range(4))
        self.nav = RaceMenu(self)
        if not bench:
            import threading
            threading.Thread(target=self.find_camera_names, daemon=True).start()
        self.had_focus = False
        self.divider = panel(self.aspect2d, -.003, 1, .006, 2, (.02, .02, .025, 1))
        self.cam_card = panel(self.a2dTopRight, -.60, -.33, .57, .43, WHITE)
        self.camera_tex = Texture()
        self.cam_card.set_texture(self.camera_tex)
        self.cam_card.hide()
        self.sound = SoundKit(self.loader)
        self.car_sounds = [self.sound.car(), self.sound.car(), self.sound.car()]
        for key, action in (('p', self.pause), ('r', self.request_restart), ('m', self.mute),
                            ('c', self.toggle_camera), ('t', self.toggle_auto), ('v', self.toggle_view),
                            ('tab', self.escape), ('escape', self.escape),
                            ('enter', self.confirm), ('space', self.confirm)):
            self.accept(key, action)
        self.accept('h', self.toggle_replay)
        self.accept('n', self.next_focus)
        self.accept('o', self.open_settings)
        self.accept('f11', self.toggle_fullscreen)
        self.accept('f2', self.toggle_assists)
        self.accept('f3', self.select_input, ['keyboard'])
        self.accept('f4', self.select_input, ['hands'])
        self.accept('f6', self.toggle_beginner)
        for key, move in (('arrow_up', (-1, 0)), ('arrow_down', (1, 0)), ('w', (-1, 0)), ('s', (1, 0)),
                          ('arrow_left', (0, -1)), ('arrow_right', (0, 1)), ('a', (0, -1)), ('d', (0, 1))):
            self.accept(key, self.settings_key, list(move))
        self.apply_settings()
        self.accept('aspectRatioChanged', self.layout)
        self.layout()
        self.configure_views()
        # Draw one throw-away racing-line strip in front of the camera so its shader and render
        # state are compiled before the lights go out (off-screen geometry is culled, not compiled).
        warm = Mesh('guide warm-up')
        warm.face([(-.2, 4., -1.), (.2, 4., -1.), (.2, 10., -1.), (-.2, 10., -1.)], GREEN)
        holder = self.camera.attach_new_node('guide warm-up')
        holder.set_light_off()
        holder.set_depth_offset(2)
        warm.attach(holder)
        self.graphicsEngine.render_frame()
        self.graphicsEngine.render_frame()
        holder.remove_node()
        self.render.prepare_scene(self.win.get_gsg())    # upload meshes and textures now, not mid-race
        gc.collect()
        gc.freeze()                                      # keep the collector off the long-lived scene
        if hands and not bench:
            self.settings['input'] = 'hands'
        if bench:
            self.start_bench()
        elif auto:
            self.pick_mode('gp', True, False)
            self.begin_race()
        else:
            self.nav.goto('menu')
        self.taskMgr.add(self.tick, 'grand-prix')

    # ---------------------------------------------------------------- setup
    def load_fonts(self):
        fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'

        def load(name):
            path = fonts / name
            if not path.is_file():
                return None
            filename = Filename.from_os_specific(str(path))
            filename.make_true_case()
            font = self.loader.loadFont(str(filename))
            font.set_pixels_per_unit(80)
            return font
        self.font = load('segoeuib.ttf')
        self.font_body = load('seguisb.ttf') or load('segoeui.ttf') or self.font

    def make_world(self):
        sky = (.70, .78, .84)
        self.setBackgroundColor(*sky)
        self.camLens.set_near_far(.2, 2300)
        self.render.set_antialias(AntialiasAttrib.M_auto)
        self.render.set_shader_auto()                         # per-pixel light + shadows
        fog = Fog('valley haze')
        fog.set_color(*sky)
        fog.set_exp_density(.0009)
        self.render.set_fog(fog)
        ambient = AmbientLight('sky')
        ambient.set_color((.46, .50, .56, 1))
        self.render.set_light(self.render.attach_new_node(ambient))
        sun = DirectionalLight('afternoon sun')
        sun.set_color((.92, .85, .74, 1))
        sun.set_shadow_caster(True, 2048, 2048)
        # Push caster depth back a little so surfaces do not shadow themselves (acne).
        sun.set_initial_state(RenderState.make(DepthOffsetAttrib.make(-24),
                                               ColorWriteAttrib.make(ColorWriteAttrib.C_off)))
        lens = sun.get_lens()
        lens.set_film_size(80, 80)
        lens.set_near_far(-60, 90)
        self.sun = self.render.attach_new_node(sun)
        self.sun.set_hpr(-43, -32, 0)
        self.render.set_light(self.sun)
        # A sun disc where the light comes from, with a soft halo.
        from alpine_effects import soft_texture
        glow = soft_texture()
        towards = -self.sun.get_quat().get_forward()
        for size, alpha in ((420, .45), (110, 1.), (55, 1.)):
            card = CardMaker('sun')
            card.set_frame(-.5, .5, -.5, .5)
            disc = self.render.attach_new_node(card.generate())
            disc.set_pos(towards * 1450)
            disc.set_scale(size)
            disc.set_billboard_point_eye()
            disc.set_texture(glow)
            disc.set_color(1, .96, .86, alpha)
            disc.set_transparency(TransparencyAttrib.M_alpha)
            disc.set_light_off()
            disc.set_fog_off()
            disc.set_shader_off()
            disc.set_depth_write(False)
        landscape = build_world(self.render, self.track)
        self.render.set_shader_input('landscape', landscape)
        signs = build_signs(self.render, self.track, self.font)
        signs.set_shader_off()
        text = TextNode('finish gantry')
        text.set_text('C O L   D U   L A C          G R A N D   P R I X')
        text.set_align(TextNode.A_center)
        if self.font:
            text.set_font(self.font)
        node = self.render.attach_new_node(text)
        node.set_pos(*self.track.point(.90, 0, 5.99))
        node.look_at(Point3(*self.track.point(5, 0, 5.99)))
        node.set_p(0)
        node.set_scale(.55)
        node.set_light_off()
        node.set_shader_off()
        self.effects = TrackEffects(self.render, self.track)
        self.wheel_spin = [0.] * len(CAR_COLORS)
        paint = Material('car paint')
        paint.set_specular((.55, .55, .55, 1))
        paint.set_shininess(55)
        sun.set_camera_mask(BitMask32.bit(5))
        self.ghost_node = self.render.attach_new_node('ghost car')
        ghost_body = build_car(self.ghost_node, 'cfe3ff')
        ghost_body.set_material(Material('ghost'))
        self.ghost_node.set_transparency(TransparencyAttrib.M_alpha)
        self.ghost_node.set_alpha_scale(.32)
        self.ghost_node.set_depth_write(False)
        self.ghost_node.hide(BitMask32.bit(5))
        self.ghost_node.hide()
        self.showroom = Showroom(self.render)
        self.cars = []
        self.nameplates = []
        for color in CAR_COLORS:
            pivot = self.render.attach_new_node('car')
            shadow = CardMaker('contact shadow')
            shadow.set_frame(-1.15, 1.15, -2.48, 2.48)
            blob = pivot.attach_new_node(shadow.generate())
            blob.set_p(-90)
            blob.set_z(.028)
            blob.set_texture(glow)
            blob.set_color(0, 0, 0, .55)
            blob.set_transparency(TransparencyAttrib.M_alpha)
            blob.set_light_off()
            blob.set_shader_off()
            blob.set_depth_write(False)
            blob.hide(BitMask32.bit(5))
            body = build_car(pivot, color)
            body.set_material(paint)
            coat(body)
            self.cars.append((pivot, body))
            label = TextNode('name')
            label.set_align(TextNode.A_center)
            label.set_text_color(1, 1, 1, .92)
            label.set_shadow(.05, .05)
            label.set_shadow_color(0, 0, 0, .8)
            if self.font:
                label.set_font(self.font)
            tag = pivot.attach_new_node(label)
            tag.set_pos(0, 0, 1.85)
            tag.set_scale(.30)
            tag.set_billboard_point_eye()
            tag.set_light_off()
            tag.set_shader_off()
            tag.set_fog_off()
            tag.set_bin('fixed', 0)
            tag.set_depth_test(False)
            self.nameplates.append(tag)

    def apply_paint(self):
        chosen = self.settings['paint']
        order = [chosen] + [i for i in range(len(CAR_COLORS)) if i != chosen]
        self.cars = [self.factory_grid[i][0] for i in order]
        self.nameplates = [self.factory_grid[i][1] for i in order]
        for hud in self.huds:
            for dot, i in zip(hud.map, order):
                dot.set_color(*rgb(CAR_COLORS[i]))
        self.showroom.set_paint(CAR_COLORS[chosen])

    def next_paint(self):
        self.settings['paint'] = (self.settings['paint'] + 1) % len(CAR_COLORS)
        self.apply_paint()
        self.save_settings()

    @property
    def paint_name(self):
        return PAINT_NAMES[self.settings['paint']]

    def make_cameras(self):
        self.primary_region = self.cam.node().get_display_region(0)
        self.cam_two = self.makeCamera(self.win, displayRegion=(.5, 1, 0, 1),
                                       lens=self.camLens.make_copy(), scene=self.render)
        self.cam_two.reparent_to(self.render)
        self.second_region = self.cam_two.node().get_display_region(0)
        self.second_region.set_active(False)
        self.cam.node().set_camera_mask(BitMask32.bit(1))
        self.cam_two.node().set_camera_mask(BitMask32.bit(2))

    def make_map(self, parent):
        root = parent.attach_new_node('map')
        panel(root, .03, .44, .44, .41, PANEL)
        Label(self.font_body, root, .06, .385, .026, GREY, text='COL DU LAC  ·  2,01 KM', shadow=False)
        coords = [self.map_point(self.track.point(s)) for s in range(0, int(self.track.length), 12)]
        lines = LineSegs()
        lines.set_thickness(3.5)
        lines.set_color(.80, .84, .86, 1)
        lines.move_to(*coords[0])
        for p in coords[1:] + coords[:1]:
            lines.draw_to(*p)
        root.attach_new_node(lines.create())
        for corner in self.track.corners:
            x, _, z = self.map_point(self.track.point(corner.apex, -40 if corner.turn == 'trái' else 40))
            Label(self.font_body, root, x, z - .008, .022, DIM, TextNode.A_center, f'T{corner.number}', shadow=False)
        start = self.map_point(self.track.point(0))
        panel(root, start[0] - .004, start[2] + .02, .008, .04, WHITE)
        return [panel(root, 0, 0, .018, .018, rgb(color)) for color in CAR_COLORS]

    @staticmethod
    def map_point(point):
        return .25 + point[0] * .00044, 0, .215 + point[1] * .00044

    def select_input(self, choice):
        if self.state != 'controls':
            return
        if choice == 'keyboard':
            if self.hands:
                self.hands.stop()
                self.hands = None
                self.cam_card.hide()
        elif choice == 'hands':
            if self.hands and self.hands.state == 'error':
                self.hands.stop()
                self.hands = None
            if not self.hands:
                self.toggle_camera(from_picker=True)
        self.settings['input'] = choice
        self.save_settings()

    def toggle_beginner(self):
        if self.state != 'controls':
            return
        self.settings['driving'] = 'standard' if self.settings['driving'] == 'beginner' else 'beginner'
        self.save_settings()

    def find_camera_names(self):
        import re
        import shutil
        import subprocess
        binary = shutil.which('ffmpeg')
        if not binary:
            return
        try:
            result = subprocess.run([binary, '-hide_banner', '-list_devices', 'true', '-f',
                                     'dshow', '-i', 'dummy'], capture_output=True, timeout=6,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.TimeoutExpired):
            return
        names = re.findall(r'"([^"]+)" \(video\)', result.stderr.decode('utf-8', 'replace'))
        if names:
            self.camera_names = tuple(names[:4])

    def device_name(self):
        index = self.settings['camera']
        return self.camera_names[index] if index < len(self.camera_names) else f'Camera {index}'

    def choose_camera(self, index):
        self.settings['camera'] = index
        self.nav.goto('controls')
        self.retry_camera()

    def hands_ready(self):
        return (self.hands and self.hands.ready and self.hands.detected_since
                and time.monotonic() - self.hands.detected_since >= .35)

    def retry_camera(self):
        self.stop_camera()
        self.select_input('hands')

    def stop_camera(self):
        if self.hands:
            self.hands.stop()
            self.hands = None
        self.cam_card.hide()

    def cycle_option(self, key):
        values = next(entry[2] for entry in OPTIONS if entry[0] == key)
        self.settings[key] = values[(values.index(self.settings[key]) + 1) % len(values)]
        self.apply_settings()
        self.save_settings()
        if self.state == 'controls' and key in ('difficulty', 'laps'):
            self.pick_mode(self.mode_key, False, False)

    def start_demo(self):
        self.pick_mode('gp', True, False)
        self.begin_race()

    def layout(self):
        aspect = self.getAspectRatio()
        if self.race.mode.players == 2:
            self.huds[0].place(-aspect, 0, True)
            self.huds[1].place(0, aspect, True)
        else:
            self.huds[0].place(-aspect, aspect, False)

    # ---------------------------------------------------------------- flow
    def next_practice_corner(self):
        self.practice_index = (self.practice_index + 1) % (len(self.track.corners) + 1)
        self.pick_mode('practice', False, False)

    def race_next_corner(self):
        self.practice_index = self.practice_index % len(self.track.corners) + 1
        self.pick_mode('practice', False, False)
        self.begin_race()

    def trial_best(self, corner):
        key = CornerTrial.record_key(corner, self.settings['driving'])
        best = self.records.get(key)
        return best if type(best) is int and best > 0 else None

    def gold_collection(self):
        targets = CornerTrial.TARGETS[self.settings['driving']]
        gold = sum(1 for c in self.track.corners
                   if (self.trial_best(c) or math.inf) <= targets[c.number - 1][-1])
        return f'Bộ sưu tập Vàng   {gold} / {len(self.track.corners)}'

    def build_trial_gates(self):
        if self.trial_gates is not None:
            self.trial_gates.remove_node()
            self.trial_gates = None
        trial = self.race.trial
        if not trial:
            return
        mesh = Mesh('corner timing gates')
        for mark, tint in ((trial.entry, rgb('35c9a3')), (trial.exit, rgb('f7bc53'))):
            for side in (-1, 1):
                mesh.box(*self.track.point(mark, side*6.7), .32,.32,4.9,rgb('29373d'))
                mesh.box(*self.track.point(mark, side*6.7, 1.2), .36,.36,2.2,tint)
            for face in (
                    ((-.22,-6.88,4.55), (-.22,6.88,4.55), (-.22,6.88,4.9), (-.22,-6.88,4.9)),
                    ((-.22,-6.88,4.9), (-.22,6.88,4.9), (.22,6.88,4.9), (.22,-6.88,4.9)),
                    ((.22,-6.88,4.9), (.22,6.88,4.9), (.22,6.88,4.55), (.22,-6.88,4.55))):
                mesh.face([self.track.point(mark+ds, lane, height) for ds,lane,height in face], tint)
            for k in range(-6, 7):
                mesh.face([self.track.point(mark+ds,k+dx,.045)
                           for ds,dx in ((0.,-.27),(0.,.27),(.22,.27),(.22,-.27))],tint)
        self.trial_gates = mesh.attach(self.render)
        self.trial_gates.set_light_off()

    def pick_mode(self, mode, auto, from_key):
        if from_key and self.state != 'modes':
            return
        self.mode_key = mode
        corner = self.track.corners[self.practice_index - 1] if mode == 'practice' and self.practice_index else None
        self.race = GrandPrix(self.track, mode, bots=grid_for(self.settings['difficulty']),
                              laps=None if mode == 'practice' else self.settings['laps'], practice_corner=corner)
        self.build_trial_gates()
        self.auto = auto and MODES[mode].players == 1
        if self.hands and self.hands.players != MODES[mode].players:
            self.stop_camera()
        self.state = 'brief' if auto or self.bench else 'controls'
        self.reset_view_state()
        if self.state == 'controls':
            self.select_input(self.settings['input'])
        self.nav.refresh()
        self.configure_views()
        self.layout()

    def begin_race(self):
        if self.state == 'controls':
            if self.settings['input'] == 'hands' and not self.hands_ready():
                return
            self.state = 'brief'
        self.restart_race()

    def confirm(self):
        if self.state == 'replay':
            if not self.replay.playing and self.replay.clock >= self.replay.end:
                self.replay.clock = self.replay.start
            self.replay.playing = not self.replay.playing
        elif self.state != 'race' and self.nav.screen == self.state:
            self.nav.activate()

    def request_restart(self):
        if self.state in ('race', 'paused'):
            self.paused = True
            self.state = 'paused'
            self.nav.ask('restart')
        elif self.state == 'results':
            self.restart_race()

    def restart_race(self):
        if self.state in ('menu', 'settings', 'controls'):
            return
        self.race.reset()
        self.reset_view_state()
        self.used_auto = self.auto
        self.used_assisted = self.settings['driving'] == 'beginner' and not self.auto
        if self.race.trial:
            self.previous_trial_best = self.trial_best(self.race.trial.corner)
        self.nav.goto('race')

    def reset_view_state(self):
        self.effects.reset()
        self.race_recorder.reset()
        self.tracer.reset()
        self.replay = None
        self.paused = False
        self.results_at = None
        self.record_note = ''
        for f in self.steer_filters:
            f.reset()
        for c in self.chase:
            c.reset()
        self.flash = [('', 0.), ('', 0.)]

    def escape(self):
        self.nav.back()

    def pause(self):
        if self.state == 'paused':
            self.nav.resume()
        elif self.state == 'race' and not self.race.finished:
            self.paused = True
            self.nav.goto('paused')

    def mute(self):
        self.muted = not self.muted

    def toggle_view(self):
        if self.state == 'replay':
            self.director.cycle()
            return
        for c in self.chase:
            c.view = (c.view + 1) % (len(c.VIEWS) + 1)
            c.reset()

    def toggle_auto(self):
        if self.state != 'race':
            return
        if self.race.mode.players == 2:
            self.flash[0] = ('Tự lái chỉ khả dụng ở chế độ một người chơi', 2.)
            return
        self.auto = not self.auto
        if self.auto and self.state == 'race':
            self.used_auto = True

    def toggle_camera(self, from_picker=False):
        if self.state not in ('controls','race'):
            return
        if self.state == 'controls' and not from_picker:
            self.select_input('keyboard' if self.hands else 'hands')
            return
        if self.hands:
            self.hands.stop()
            self.hands = None
            self.cam_card.hide()
            self.settings['input'] = 'keyboard'
            self.save_settings()
            return
        from hand_controls import HandController
        players = self.race.mode.players
        self.hands = HandController(self.settings['camera'], players)
        self.hands.start()
        self.settings['input'] = 'hands'
        self.save_settings()
        self.auto = False
        # Preview: top right in single player, centred across the divider in split screen.
        self.place_camera_preview()

    def place_camera_preview(self):
        if self.state == 'controls':
            self.cam_card.reparent_to(self.aspect2d)
            self.cam_card.set_bin('fixed', 18)
            self.cam_card.set_pos(.38,0,.735)
            self.cam_card.set_scale(.72)
        elif self.race.mode.players == 2:
            self.cam_card.reparent_to(self.a2dBottomCenter)
            self.cam_card.set_pos(-.36, 0, .98)
            self.cam_card.set_scale(.72 / .57, 1, .405 / .43)
        else:
            self.cam_card.reparent_to(self.a2dTopRight)
            self.cam_card.set_pos(-.60, 0, -.33)
            self.cam_card.set_scale(1)

    def configure_views(self):
        self.showroom.root.hide()
        split = self.race.mode.players == 2 and self.state == 'race'
        self.primary_region.set_dimensions(0, .5 if split else 1, 0, 1)
        self.second_region.set_active(split)
        racing = self.state == 'race'          # results: the table replaces the HUD
        self.huds[0].show(racing)
        self.huds[1].show(racing and split)
        self.divider.show() if split and racing else self.divider.hide()
        if self.hands:
            self.place_camera_preview()
        self.replay_ui.show() if self.state == 'replay' else self.replay_ui.hide()
        for i, (pivot, _) in enumerate(self.cars):
            pivot.show() if i < len(self.race.drivers) else pivot.hide()
            tag = self.nameplates[i]
            tag.show()
            if i < len(self.race.drivers):
                driver = self.race.drivers[i]
                tag.node().set_text(code(driver))
                if driver.is_player and self.state != 'replay':   # no tag on your own car
                    tag.hide(BitMask32.bit(1 + i))
                    if not split:
                        tag.hide()
            else:
                tag.hide()
        for hud in self.huds:
            for i, dot in enumerate(hud.map):
                dot.show() if i < len(self.race.drivers) else dot.hide()

    # ---------------------------------------------------------------- input
    def down(self, *buttons):
        watcher = self.mouseWatcherNode
        return any(watcher.is_button_down(b) for b in buttons)

    def player_controls(self, dt):
        controls = self.raw_player_controls(dt)
        if self.settings['driving'] == 'beginner' and not (self.auto or self.bench):
            if self.race.started:
                self.used_assisted = True
            return [beginner_controls(car, self.track, given,
                                      max_kmh=90. if self.hands else 130.)
                    for car, given in zip(self.race.players, controls)]
        return controls

    def raw_player_controls(self, dt):
        K, A = KeyboardButton, KeyboardButton.ascii_key
        race = self.race
        if race.mode.players == 2:
            layouts = ((A('a'), A('d'), A('w'), A('s')), (K.left(), K.right(), K.up(), K.down()))
            result = []
            for i, (lk, rk, gk, bk) in enumerate(layouts):
                if self.bench:
                    result.append(race.auto_inputs(i))
                    continue
                left, right = self.down(lk), self.down(rk)
                steer = self.steer_filters[i].update(dt, left, right, race.players[i].speed)
                gas, brake = self.down(gk), self.down(bk)
                if self.hands and not (left or right or gas or brake):
                    result.append(self.hand_input(i))      # each player's own half of the camera
                else:
                    result.append((steer, gas, brake))
            return result
        left = self.down(A('a'), K.left())
        right = self.down(A('d'), K.right())
        gas = self.down(A('w'), K.up())
        brake = self.down(A('s'), K.down(), K.space())
        pressed = left or right or gas or brake
        player = race.players[0]
        steer = self.steer_filters[0].update(dt, left, right, player.speed)
        if self.auto and pressed and race.started and not self.bench:
            self.auto = False                      # any driving key takes over
            self.flash[0] = ('Đã chuyển sang lái tay', 1.5)
        if self.auto or self.bench:
            if race.started:
                self.used_auto = True
            return [race.auto_inputs(0)]
        if self.hands and not pressed:
            return [self.hand_input(0)]
        return [(steer, gas, brake)]

    def hand_input(self, i):
        stamp, *controls = self.hands.samples[i]
        fresh = time.monotonic() - stamp < .5 and self.hands.state == 'ready'
        if self.settings['driving'] == 'beginner':
            return beginner_hand_controls(controls, fresh and self.hands.detected[i])
        return tuple(controls) if fresh else (0., 0., 1.)

    # ---------------------------------------------------------------- frame
    def tick(self, task):
        dt = min(.1, self.clock.get_dt())
        focused = self.win.get_properties().get_foreground()
        if not self.bench and self.had_focus and not focused and self.state in ('resume','race'):
            self.paused = True
            self.nav.goto('paused')
        self.had_focus = focused
        if self.state == 'resume' and (focused or self.bench):
            self.nav.resume_time -= dt
            if self.nav.resume_time <= 0:
                self.paused = False
                self.nav.goto('race')
        race = self.race
        if self.state in ('race', 'results') and not self.paused:
            controls = self.player_controls(dt)
            before = race.countdown
            race.update(dt * (self.bench.get('speed', 1) if self.bench else 1), *controls)
            self.race_recorder.capture(race)
            if self.mode_key == 'time' and self.state == 'race':
                self.trace_ghost(race)
            self.start_light_sound(before, race.countdown)
            if race.finished and self.state == 'race':
                if self.results_at is None:
                    self.results_at = task.time
                    self.on_finished()
                if task.time - self.results_at > 1.8 / (self.bench.get('speed', 1) if self.bench else 1):
                    self.state = 'results'
                    self.configure_views()
        for i in range(2):
            self.flash[i] = (self.flash[i][0], max(0., self.flash[i][1] - dt))
        if self.state == 'replay':
            self.replay.advance(dt)
            cars = self.replay.sample()
            step = dt * self.replay.speed if self.replay.playing else 0.
            self.draw_cars(step, cars, [cars[self.replay.focus]])
            if step:
                self.effects.update(step, cars)
            self.update_replay_ui()
        else:
            self.draw_cars(dt if self.state in ('race', 'results') and not self.paused else 0.)
            if self.state in ('race', 'results') and not self.paused:
                self.effects.update(dt, race.drivers)
        self.draw_ghost()
        self.update_driving_guides(task.time)
        self.update_cameras(dt, task.time)
        self.update_huds()
        self.update_board()
        self.update_sound()
        self.update_help(task.time)
        if self.bench:
            self.bench_tick(dt)
        return task.cont

    def update_driving_guides(self, now):
        active = self.settings['assists'] and self.state == 'race' and self.race.started
        for i, root in enumerate(self.guide_roots):
            root.hide(BitMask32.all_on())
            if active and i < len(self.race.players) and not self.race.players[i].finished:
                root.show(BitMask32.bit(i + 1))
        if not active or now - self.guide_at < .1:
            return
        self.guide_at = now
        colors = {'go': GREEN, 'lift': YELLOW, 'brake': RED}
        for car, root in zip(self.race.players, self.guide_roots):
            root.get_children().detach()
            if car.finished:
                continue
            mesh = Mesh('racing line')
            for start, end, cue in self.driving_guide.markers(car):
                if self.settings['driving'] == 'beginner' and not self.auto:
                    cap = (90. if self.hands else 130.) / 3.6
                    cue = speed_cue(car.speed, min(cap, self.driving_guide.target_speed(start)))
                points = [self.track.point(s, self.track.racing_line(s) + side, .055)
                          for s, side in ((start, -.20), (start, .20), (end, .20), (end, -.20))]
                mesh.face(points, colors[cue])
            mesh.attach(root)

    @staticmethod
    def lights_on(countdown):
        """Five red lights come on one by one, then all go out for the start."""
        if countdown <= 0:
            return 0
        return min(5, int((3. - countdown) / .55) + 1)

    def start_light_sound(self, before, after):
        if self.muted or self.bench:
            return
        if before > 0 and after <= 0:
            self.sound.go.play()
        elif after > 0 and self.lights_on(after) != self.lights_on(before):
            self.sound.beep.play()

    def draw_cars(self, dt, drivers=None, viewers=None):
        track, race = self.track, self.race
        drivers = drivers or race.drivers
        viewers = viewers or race.players
        for index, car in enumerate(drivers):
            pivot, body = self.cars[index]
            # Wheels roll with speed; the fronts show the real road-wheel angle.
            self.wheel_spin[index] = (self.wheel_spin[index] - math.degrees(car.speed * dt / .345)) % 360
            for wheel in body.get_python_tag('wheels'):
                wheel.set_p(self.wheel_spin[index])
            lock = min(CAR.max_lock, CAR.lock_grip_ratio * CAR.grip * CAR.wheelbase / max(car.speed, 1.) ** 2)
            for hub in body.get_python_tag('steering'):
                hub.set_h(-math.degrees(car.steer * lock) * 1.4)
            glow = .55 + .45 * car.braking
            body.get_python_tag('brake').set_color_scale(glow, glow, glow, 1)
            s = car.distance
            pivot.set_pos(*track.point(s, car.lane, .02))
            yaw = track.direction(s) - car.heading
            pivot.set_hpr(math.degrees(yaw) - 90, math.degrees(math.atan(track.slope(s))), 0)
            body.set_p(limit(car.long_acc * .18, -2.2, 1.6))
            body.set_r(limit(-car.lat_acc * .15, -2.8, 2.8))
            # Cars on their slow-down lap are ghosts: no contact, half transparent.
            faded = car.finished and not car.is_player
            pivot.set_transparency(TransparencyAttrib.M_alpha if faded else TransparencyAttrib.M_none)
            pivot.set_alpha_scale(.45 if faded else 1.)
            if not car.is_player:                     # tags only for nearby cars
                near = min(abs((car.distance - p.distance + track.length / 2) % track.length - track.length / 2)
                           for p in viewers)
                tag = self.nameplates[index]
                tag.set_alpha_scale(1. if near < 90 else 0.)
            for hud in self.huds:
                hud.map[index].set_pos(*self.map_point(track.point(s)))
                hud.map[index].set_scale(1.4 if car.is_player else 1.)
        # The sun's shadow map follows the first player.
        lead = viewers[0]
        self.sun.set_pos(*track.point(lead.distance + 25, lead.lane))

    def update_cameras(self, dt, now):
        race = self.race
        if self.state not in ('race','replay','results'):
            self.scenic_camera(now)
            return
        if self.state == 'replay':
            focus = self.replay.cars[self.replay.focus]
            pos, target, fov = self.director.shot(focus, dt)
            self.camera.set_pos(*pos)
            self.camera.look_at(Point3(*target))
            self.camLens.set_aspect_ratio(self.getAspectRatio())
            self.camLens.set_fov(fov)
            return
        split = race.mode.players == 2
        aspect = self.getAspectRatio() * (.5 if split else 1.)
        for i, car in enumerate(race.players):
            camera = self.camera if i == 0 else self.cam_two
            lens = self.camLens if i == 0 else self.cam_two.node().get_lens()
            lens.set_aspect_ratio(aspect)
            self.chase[i].update(camera, lens, self.track, car, dt, 52 if split else 60)

    def scenic_camera(self, now):
        race = self.race
        split = race.mode.players == 2 and self.state == 'brief'
        aspect = self.getAspectRatio() * (.5 if split else 1.)
        for lens in (self.camLens, self.cam_two.node().get_lens()):
            lens.set_aspect_ratio(aspect)
            lens.set_fov(55)
        if self.state in ('menu','garage','modes','controls','devices','guide') or (
                self.state == 'settings' and self.nav.return_to == 'menu'):
            self.showroom.frame(self, now, self.state in ('menu','garage'))
            return
        if self.state == 'brief':
            cameras = [self.camera] + ([self.cam_two] if split else [])
            sway = math.sin(now * .35) * 1.2
            for cam, car in zip(cameras, race.players):
                cam.set_pos(*self.track.point(car.distance - 9, car.lane * .6 + sway, 3.2))
                cam.look_at(Point3(*self.track.point(car.distance + 14, 0, .8)))
            return
        # Menu: slow flyover of the hairpin and the chapel.
        hairpin = self.track.corners[1]
        s = hairpin.entry - 120 + (now * 9) % 260
        self.camera.set_pos(*self.track.point(s - 25, 26, 14))
        self.camera.look_at(Point3(*self.track.point(s + 25, 0, 1)))
        self.sun.set_pos(*self.track.point(s, 0))

    # ---------------------------------------------------------------- HUD
    def driver_message(self, i, car):
        """(title, detail, colour) for the banner, most urgent first."""
        race = self.race
        if race.countdown > 0:
            return '', '', WHITE
        if race.elapsed < 1.3:
            return 'XUẤT PHÁT', '', GREEN
        if car.finished:
            if race.trial:
                return 'HOÀN THÀNH', race.trial.corner.label, GREEN
            rank = race.rank(car)
            waiting = ''
            if race.mode.players == 2 and not race.finished:
                other = race.players[1 - i]
                waiting = f'   ·   Chờ {other.name} hoàn thành'
            down = f'   ·   kém {car.laps_down} vòng' if car.laps_down else ''
            return 'ĐÃ VỀ ĐÍCH', f'Hạng {rank}/{len(race.drivers)}   ·   {lap_clock(car.finish_time)}{down}{waiting}', GREEN
        if self.flash[i][1] > 0:
            return self.flash[i][0].upper(), '', WHITE
        if self.hands and (not self.hands.detected[i] or time.monotonic() - self.hands.samples[i][0] >= .5):
            return 'CHƯA NHẬN ĐỦ TAY', 'Giơ hai tay trong khung hình.', YELLOW
        if self.settings['driving'] == 'beginner' and not self.auto and not self.hands and car.speed < 1.:
            gas_key = 'W' if i == 0 else 'mũi tên lên'
            return f'GIỮ {gas_key.upper()} ĐỂ CHẠY', '', GREEN
        if car.impact_timer > .5:
            if car.impact > 6:
                return 'VA CHẠM MẠNH', 'Xe mất tốc độ đáng kể', RED
            return ('VA CHẠM NHẸ' if car.impact_kind == 'car' else 'CHẠM RÀO CHẮN'), '', YELLOW
        if car.gravel and car.speed > 4:
            return 'RA KHỎI ĐƯỜNG ĐUA', 'Trở lại mặt đường nhựa.', YELLOW
        if car.slip > .55 and car.speed > 12:
            return 'THIẾU LÁI', 'Giảm tốc trước cua.', YELLOW
        if car.lap_times and race.elapsed - car.lap_started < 3:
            last = car.lap_times[-1]
            personal_best = last == min(car.lap_times) and len(car.lap_times) > 1
            title = 'VÒNG CUỐI' if car.laps_done == race.mode.laps - 1 else f'VÒNG {car.laps_done}'
            detail = f'Vòng {car.laps_done}: {lap_clock(last)}' + ('   ·   Vòng tốt nhất cá nhân' if personal_best else '')
            return title, detail, PURPLE if personal_best else WHITE
        return '', '', WHITE

    def update_huds(self):
        race = self.race
        if self.state != 'race':
            return
        split = race.mode.players == 2
        order = race.classification()
        leader = order[0]
        for i, car in enumerate(race.players):
            hud = self.huds[i]
            detailed = self.settings['detail']
            hud.tl.show() if race.mode.bots or split else hud.tl.hide()
            hud.tr.show() if detailed or self.mode_key == 'time' else hud.tr.hide()
            hud.sector_panel.show() if detailed else hud.sector_panel.hide()
            hud.bl.show() if detailed or self.mode_key != 'practice' else hud.bl.hide()
            hud.title.set(car.name if split else race.mode.title.upper())
            hud.lap.set(f'VÒNG {race.current_lap(car)}/{race.mode.laps}')
            self.fill_tower(hud, car, order, leader)
            # Lap timing.
            lap_time = 0. if not race.started or car.finished else race.elapsed - car.lap_started
            hud.current.set(lap_clock(car.finish_time if car.finished else lap_time))
            best = min(car.lap_times) if car.lap_times else math.inf
            hud.best.set(lap_clock(best), PURPLE if car.lap_times else WHITE)
            if car.lap_times:
                last = car.lap_times[-1]
                hud.last.set(lap_clock(last))
                previous = min(car.lap_times[:-1]) if len(car.lap_times) > 1 else math.inf
                if math.isfinite(previous):
                    delta = last - previous
                    hud.delta.set(f'{delta:+.3f}', GREEN if delta < 0 else RED)
                else:
                    hud.delta.set('')
            else:
                hud.last.set(lap_clock(math.inf))
                hud.delta.set('')
            if self.mode_key == 'time' and self.ghost.valid:
                hud.ghost_label.set('BÓNG MA')
                into = car.distance - car.laps_done * self.track.length
                ghost_time = self.ghost.time_at(into) if race.started and not car.finished else None
                if ghost_time is None:
                    hud.ghost_delta.set(lap_clock(self.ghost.lap_time), PURPLE)
                else:
                    delta = lap_time - ghost_time
                    hud.ghost_delta.set(f'{delta:+.2f}', GREEN if delta < 0 else RED)
            else:
                hud.ghost_label.set('')
                hud.ghost_delta.set('')
            active_sector = min(2, sum(value is not None for value in car.sector_splits))
            for k, ((duration, delta), (time_label, delta_label)) in enumerate(zip(sector_rows(car), hud.sectors)):
                active = race.started and not car.finished and k == active_sector
                current = car.sector_splits[k] is not None or car.finished
                hud.sector_badges[k].set(f'S{k + 1}' + (' ›' if active else ''), YELLOW if active else GREY)
                color = DIM if not current else GREY if duration is None else PURPLE if delta is not None and delta < -.0005 else WHITE
                time_label.set(f'{duration:.3f}' if duration is not None else '--.---', color)
                delta_label.set(f'{delta:+.3f}' if delta is not None else '—',
                                DIM if not current else GREEN if delta is not None and delta < -.0005
                                else RED if delta is not None and delta > .0005 else GREY)
            # Speed cluster.
            hud.speed.set(str(round(car.speed * 3.6)))
            hud.gear.set(str(car.gear) if car.speed > .5 or car.throttle else 'N')
            lit = int(limit((car.rpm - 3000) / 4600, 0, 1) * 12 + .5)
            flash = car.rpm > 7500 and int(self.clock.get_frame_time() * 12) % 2
            for k, seg in enumerate(hud.segments):
                if flash:
                    seg.set_color(*RED)
                elif k < lit:
                    seg.set_color(*(GREEN if k < 7 else YELLOW if k < 10 else RED))
                else:
                    seg.set_color(.2, .22, .24, 1)
            mode = 'TỰ LÁI' if (self.auto or self.bench) and not split else \
                   'CAMERA' if self.hands else 'BÀN PHÍM'
            hud.mode.set(mode + ('  ·  DỄ LÁI' if self.settings['driving'] == 'beginner' and not self.auto else ''))
            corner, distance = self.track.next_corner(car.distance)
            where = 'TRONG CUA' if distance <= 0 else f'{distance:.0f} M'
            hud.corner.set(f'T{corner.number}  {corner.name.upper()}  ·  CUA {corner.turn.upper()}  ·  {where}')
            if race.trial:
                trial = race.trial
                if trial.entry_time is None:
                    hud.corner.set(f'CỔNG VÀO   ·   {max(0, trial.entry-car.distance):.0f} M')
                else:
                    end = trial.exit_time if trial.exit_time is not None else race.elapsed
                    driving = self.settings['driving']
                    level = trial.medal_level(driving, self.previous_trial_best)
                    if level < len(MEDAL_NAMES):
                        goal, name = trial.targets(driving)[level], MEDAL_NAMES[level]
                    else:
                        goal, name = self.previous_trial_best, 'Kỷ lục'
                    hud.corner.set(f'{end-trial.entry_time:.2f} s   /   {name.upper()} {goal/1000:.2f} s')
            if self.settings['assists'] and race.started and not car.finished:
                hud.coach_back.show()
                target = self.driving_guide.target_speed(car.distance)
                if self.settings['driving'] == 'beginner' and not self.auto:
                    target = min(target, (90. if self.hands else 130.) / 3.6)
                cue = speed_cue(car.speed, target)
                action = {'go': 'TĂNG GA', 'lift': 'NHẢ GA', 'brake': 'PHANH'}[cue]
                color = {'go': GREEN, 'lift': YELLOW, 'brake': RED}[cue]
                hud.coach.set(f'{action}  ·  GỢI Ý {target * 3.6:.0f} KM/H', color)
                left, right = nearby_sides(car, self.track, race.drivers)
                hud.side_left.set('‹ XE TRÁI' if left else '', RED if left == 2 else YELLOW)
                hud.side_right.set('XE PHẢI ›' if right else '', RED if right == 2 else YELLOW)
            else:
                hud.coach_back.hide()
                hud.coach.set('')
                hud.side_left.set('')
                hud.side_right.set('')
            hud.message(*self.driver_message(i, car))
            on = self.lights_on(race.countdown)
            visible = race.countdown > 0
            hud.light_box.show() if visible else hud.light_box.hide()
            for k, light in enumerate(hud.lights):
                if visible:
                    light.show()
                    light.set_color(*((.95, .08, .06, 1) if k < on else (.16, .05, .05, 1)))
                else:
                    light.hide()

    def fill_tower(self, hud, car, order, leader):
        race = self.race
        if len(order) == 1:
            entries = [car]
        else:
            entries = order[:PlayerHud.ROWS]
            if car not in entries:                      # always show the player's own row
                entries = entries[:-1] + [car]
        for r, row in enumerate(hud.rows):
            back, badge, pos, name, gap = row
            if r >= len(entries):
                for item in (back, badge):
                    item.hide()
                for item in (pos, name, gap):
                    item.hide()
                continue
            for item in (back, badge):
                item.show()
            for item in (pos, name, gap):
                item.show()
            other = entries[r]
            mine = other is car
            color = P1_COLOR if other.name == 'P1' else P2_COLOR if other.name == 'P2' else WHITE
            back.set_color(*((.16, .17, .19, .95) if mine else PANEL))
            badge.set_color(*(hud.accent if mine else PANEL_LIGHT))
            pos.set(str(race.rank(other)))
            name.set(code(other), color)
            if len(order) == 1:
                gap.set(f'{other.laps_done}/{race.mode.laps} VÒNG')
            elif other is leader:
                gap.set('DẪN ĐẦU' if not other.finished else lap_clock(other.finish_time))
            elif other.finished and other.laps_down:
                gap.set(f'+{other.laps_down} VÒNG')
            elif other.finished and leader.finished:
                gap.set(f'+{other.finish_time - leader.finish_time:.3f}')
            else:
                behind = (race.progress(leader) - race.progress(other)) / max(other.speed, 20.)
                gap.set(f'+{behind:.1f}')

    def total_key(self):
        """Total-time records are kept per race distance."""
        return f'best_total_{self.race.mode.laps}'

    def on_finished(self):
        race = self.race
        if race.trial:
            duration = race.trial.duration_ms
            if duration is not None and not (self.used_auto or self.bench):
                best = self.trial_best(race.trial.corner)
                if best is None or duration < best:
                    self.records[CornerTrial.record_key(race.trial.corner, self.settings['driving'])] = duration
                    self.save_records()
            return
        if self.mode_key != 'time':
            return
        car = race.players[0]
        if self.used_auto or self.used_assisted:
            self.record_note = ('Có hỗ trợ'
                                if self.used_assisted else 'Tự lái')
            return
        notes = []
        if min(car.lap_times) < self.records.get('best_lap', math.inf):
            self.records['best_lap'] = min(car.lap_times)
            notes.append('vòng nhanh nhất')
        if car.finish_time < self.records.get(self.total_key(), math.inf):
            self.records[self.total_key()] = car.finish_time
            notes.append('tổng thời gian')
        self.save_records()
        self.record_note = ('KỶ LỤC MỚI: ' + ', '.join(notes)) if notes else 'Chưa vượt kỷ lục lái tay hiện tại.'

    # ---------------------------------------------------------------- board
    def update_board(self):
        board, race = self.board, self.race
        board.begin()
        for medal in self.medals:
            medal.hide()
        self.nav.refresh()
        home = self.state in ('menu', 'garage')
        offset = -max(0., self.getAspectRatio() - .98) if home else 0.
        board.root.set_x(offset)
        self.nav.root.set_x(offset)
        board.back.set_sx(.66 if home else 1.)
        board.band.set_sx(.66 if home else 1.)
        titles = {'menu':'Alpine Grand Prix', 'garage':'Gara', 'modes':'Chọn chế độ', 'controls':'Chuẩn bị',
                  'paused':'Tạm dừng', 'guide':'Hướng dẫn', 'settings':'Cài đặt', 'devices':'Chọn webcam',
                  'resume':str(max(1, math.ceil(self.nav.resume_time)))}
        if self.state == 'confirm_exit':
            title = {'finish_practice':'Kết thúc buổi tập?', 'leave':'Rời cuộc đua?', 'restart':'Chơi lại?', 'quit':'Thoát game?'}[self.nav.pending]
        else:
            title = titles.get(self.state)
        if title:
            board.text('nav_title', -.80, .52, .085, title)
            board.text('nav_context', -.80, .655, .032,
                       race.mode.title.upper() if self.state in ('controls','paused') else 'TURBO RACERS', GREEN)
        if self.state == 'menu':
            board.text('track_info',-.78,.345,.037,'Col du Lac    /    2,01 km',GREY)
        elif self.state == 'modes':
            board.text('mode_meta',-.78,.374,.032,'COL DU LAC    /    1–2 NGƯỜI',GREY)
        if self.state == 'controls':
            board.text('setup_race', -.80, .365, .032, 'CUỘC ĐUA', GREY)
            board.text('setup_input', .03, .365, .032, 'ĐIỀU KHIỂN', GREY)
            if self.mode_key == 'practice':
                board.text('trial_collection', -.78, -.18, .032, self.gold_collection(), GREY)
            if self.race.trial:
                trial = race.trial
                driving = self.settings['driving']
                best = self.trial_best(trial.corner)
                board.text('trial_length', -.78, .025, .033,
                           'Kỷ lục cá nhân   ' + (trial_seconds(best) if best else '—'), WHITE)
                level = trial.medal_level(driving, best)
                if level < len(MEDAL_NAMES):
                    board.text('trial_goal', -.78, -.065, .033,
                               f'{MEDAL_NAMES[level]}   {trial_seconds(trial.targets(driving)[level])}',
                               MEDAL_COLORS[level])
                else:
                    board.text('trial_goal', -.78, -.065, .033, 'Đã đạt Vàng', MEDAL_COLORS[-1])
            status = 'Sẵn sàng'
            if self.hands and not self.hands_ready():
                status = {'error':'Lỗi webcam · thử lại', 'opening':'Đang kết nối'}.get(self.hands.state,'Giơ đủ hai tay')
            board.text('setup_status', .03, -.49, .034, status, GREEN if status=='Sẵn sàng' else YELLOW)
        elif self.state == 'guide':
            for i,(name,keys) in enumerate((('Bàn phím','W / S   Ga / phanh      A / D   Lái      V   Góc nhìn'),
                ('Webcam','Nghiêng hai tay để lái. Chụm tay trái để phanh.'),
                ('Dễ lái','Giữ làn và hỗ trợ phanh. Webcam tự tăng ga.'),
                ('Hai người','P1 dùng WASD · P2 dùng phím mũi tên.'),
                ('Tạm dừng','Esc hoặc P · Chọn Rời cuộc đua để về menu.'))):
                board.text(f'guide{i}',-.78,.27-i*.15,.031,name,GREEN)
                board.text(f'keys{i}',-.43,.27-i*.15,.03,keys)
        elif self.state == 'confirm_exit' and self.nav.return_to == 'paused' and self.nav.pending != 'finish_practice':
            board.text('loss',-.78,.24,.042,'Tiến trình lượt này sẽ mất.',GREY)
        elif self.state == 'results':
            self.fill_results()
        board.end()
        board.root.show() if title or self.state == 'results' else board.root.hide()

    def fill_results(self):
        board, race = self.board, self.race
        players = race.players
        total = len(race.drivers)
        board.text('kicker', -.82, .66, .032, 'KẾT QUẢ CHUNG CUỘC  ·  ' + race.mode.title.upper(), ACCENT)
        if self.mode_key == 'practice':
            car = players[0]
            trial = race.trial
            if trial:
                self.fill_trial_results(trial)
                return
            else:
                board.text('title',-.82,.55,.085,'Hoàn thành buổi tập')
                stats = [('Thời gian',lap_clock(race.elapsed)), ('Số vòng',str(car.laps_done)),
                         ('Quãng đường',f'{max(0.,car.distance)/1000:.2f} km')]
            for i,(label,value) in enumerate(stats):
                board.text(f'pr_label{i}',-.78,.25-i*.18,.035,label,GREY)
                board.text(f'pr_value{i}',.24,.25-i*.18,.045,value)
        elif self.mode_key == 'time':
            car = players[0]
            board.text('title', -.82, .55, .085, lap_clock(car.finish_time))
            board.text('track', -.82, .465, .032, self.record_note,
                       PURPLE if 'MỚI' in self.record_note else GREY, bold=False)
            self.table_header(('VÒNG', 'THỜI GIAN', 'CHÊNH LỆCH', ''))
            best = min(car.lap_times)
            for r, lap in enumerate(car.lap_times):
                self.table_row(r, (str(r + 1), lap_clock(lap), 'tốt nhất' if lap == best else f'+{lap - best:.3f}', ''),
                               PURPLE if lap == best else WHITE, highlight=False)
            board.text('rec', -.82, -.45, .03, f'Kỷ lục lái tay:   vòng {lap_clock(self.records.get("best_lap", math.inf))}'
                       f'     ·     tổng {self.race.mode.laps} vòng {lap_clock(self.records.get(self.total_key(), math.inf))}', WHITE, bold=False)
            ideal = ideal_lap(car)
            if ideal is not None:
                board.text('ideal', -.82, -.53, .032, f'Vòng lý tưởng trong lượt đua:  {lap_clock(ideal)}', PURPLE)
        else:
            if len(players) == 2:
                a, b = players
                winner = min(players, key=lambda p: (-p.finish_progress, p.finish_time))
                loser = b if winner is a else a
                if a.finish_progress == b.finish_progress and a.finish_time == b.finish_time:
                    board.text('title', -.82, .55, .085, 'HÒA')
                else:
                    board.text('title', -.82, .55, .085, f'{winner.name} THẮNG ĐỐI ĐẦU',
                               P1_COLOR if winner is a else P2_COLOR)
                margin = (f'Cách biệt {loser.finish_time - winner.finish_time:.3f} giây'.replace('.', ',')
                          if not loser.laps_down else f'Cách biệt {loser.laps_down} vòng')
                if race.mode.bots:
                    margin += f'     ·     Xếp hạng chung: P1 hạng {race.rank(a)}/{total}, P2 hạng {race.rank(b)}/{total}'
                board.text('track', -.82, .465, .032, margin, GREY, bold=False)
            else:
                car = players[0]
                rank = race.rank(car)
                board.text('title', -.82, .55, .085, 'CHIẾN THẮNG' if rank == 1 else f'VỀ ĐÍCH THỨ {rank}/{total}',
                           GREEN if rank == 1 else WHITE)
                note = '     ·     Có sử dụng tự lái' if self.used_auto else ''
                board.text('track', -.82, .465, .032,
                           f'Tổng thời gian {lap_clock(car.finish_time)}     ·     vòng tốt nhất {lap_clock(min(car.lap_times))}{note}',
                           GREY, bold=False)
            self.table_header(('VT', 'TAY ĐUA', 'THỜI GIAN', 'VÒNG TỐT NHẤT'))
            order = race.classification()
            leader = order[0]
            fastest = min((min(d.lap_times) for d in order if d.lap_times), default=math.inf)
            for r, car in enumerate(order[:7]):
                color = P1_COLOR if car.name == 'P1' else P2_COLOR if car.name == 'P2' else WHITE
                if not car.finished:
                    result = 'đang đua'
                elif car.laps_down:
                    result = f'+{car.laps_down} vòng'
                elif car is leader:
                    result = lap_clock(car.finish_time)
                else:
                    result = f'+{car.finish_time - leader.finish_time:.3f}'
                best = min(car.lap_times) if car.lap_times else math.inf
                name = car.name if car.is_player else f'{car.name}  (AI)'
                self.table_row(r, (str(r + 1), name, result, lap_clock(best)), color, car.is_player,
                               best_color=PURPLE if best == fastest else GREY)

    COLS = (-.80, -.62, -.05, .40)

    def fill_trial_results(self, trial):
        board = self.board
        driving = self.settings['driving']
        duration = trial.duration_ms
        previous = self.previous_trial_best
        eligible = duration is not None and not (self.used_auto or self.bench)
        level = trial.medal_level(driving, duration) if eligible else 0
        board.text('trial_title', -.8, .51, .074, trial.corner.label)
        board.text('trial_clock', -.8, .29, .108, trial_seconds(duration) if duration is not None else 'Chưa hoàn tất')
        if level:
            medal = self.medals[level - 1]
            medal.set_h(20 * math.sin(self.clock.get_frame_time() * 1.7))
            medal.show()
            board.text('earned_medal', .57, .095, .045, MEDAL_NAMES[level-1].upper(),
                       MEDAL_COLORS[level-1], TextNode.A_center)
        if not eligible:
            note = 'Lượt tự lái' if self.used_auto or self.bench else 'Chưa qua cổng đích'
        elif previous is None:
            note = 'Thành tích đầu tiên'
        elif duration == previous:
            note = 'Bằng kỷ lục cá nhân'
        elif duration < previous:
            note = 'Kỷ lục mới   ·   Nhanh hơn ' + trial_seconds(previous - duration)
        else:
            note = 'Chậm hơn kỷ lục ' + trial_seconds(duration - previous)
        board.text('trial_delta', -.78, .14, .04, note,
                   GREEN if eligible and (previous is None or duration < previous) else GREY)
        targets = trial.targets(driving)
        for i, (name, target) in enumerate(zip(MEDAL_NAMES, targets)):
            x = -.78 + .53 * i
            color = MEDAL_COLORS[i] if i < level else GREY
            board.bar(f'tier_bar{i}', x, .008, .48, .008, color)
            board.text(f'tier_name{i}', x, -.083, .033, name.upper(), color)
            board.text(f'tier_time{i}', x, -.16, .041, trial_seconds(target))
        if eligible and level < len(targets):
            board.text('trial_next', -.78, -.29, .038,
                       f'Còn {trial_seconds(duration - targets[level])} để đạt {MEDAL_NAMES[level]}', WHITE)
        elif level == len(targets):
            board.text('collection_total', -.78, -.29, .038, self.gold_collection(), MEDAL_COLORS[-1])
        speeds = [f'{speed * 3.6:.0f} km/h' if speed is not None else '—'
                  for speed in (trial.entry_speed, trial.exit_speed)]
        board.text('trial_speeds', -.78, -.43, .035, f'Vào cua   {speeds[0]}       Ra cua   {speeds[1]}', GREY)

    def table_header(self, titles):
        board = self.board
        board.bar('head', -.84, .37, 1.68, .055, PANEL_LIGHT)
        for k, (x, title) in enumerate(zip(self.COLS, titles)):
            board.text(f'h{k}', x, .33, .026, title, GREY)

    def table_row(self, r, cells, color, highlight=False, best_color=GREY):
        board = self.board
        z = .30 - r * .075
        if highlight:
            board.bar(f'hl{r}', -.84, z, 1.68, .07, (.16, .17, .19, 1))
            board.bar(f'hs{r}', -.84, z, .008, .07, color)
        for k, (x, cell) in enumerate(zip(self.COLS, cells)):
            tone = best_color if k == 3 else (color if k in (0, 1) else WHITE)
            board.text(f'c{r}{k}', x, z - .048, .032, cell, tone, bold=k < 2)

    def update_help(self, now):
        visible = self.hands and (self.state == 'controls' or (self.state == 'race' and self.nav.preview))
        if not visible or not self.hands.preview:
            self.cam_card.hide()
        elif now - self.preview_at > .1:
            img = PNMImage()
            if img.read(StringStream(self.hands.preview)):
                self.camera_tex.load(img)
                self.cam_card.show()
            self.preview_at = now

    # ---------------------------------------------------------------- sound
    def update_sound(self):
        race = self.race
        if self.state == 'replay':
            focus = self.replay.cars[self.replay.focus]
            live = self.replay.playing and not self.muted and self.replay.speed <= 2
            self.car_sounds[0].update(focus, .9) if live else self.car_sounds[0].silence()
            self.car_sounds[0].engine.setPlayRate(min(2.7, max(.33, focus.rpm / 3000)) * min(1.5, self.replay.speed))
            for sound in self.car_sounds[1:]:
                sound.silence()
            return
        live = self.state in ('race', 'results') and not self.paused and not self.muted
        players = race.players
        split = len(players) == 2
        for i, sound in enumerate(self.car_sounds[:2]):
            if i < len(players) and live:
                sound.update(players[i], .75 if split else 1.)
            else:
                sound.silence()
        rival_sound = self.car_sounds[2]                  # nearest opponent, single player
        if live and not split and race.bots:
            me = players[0]
            near = min(race.bots, key=lambda b: abs(b.distance - me.distance))
            closeness = max(0., 1 - abs(near.distance - me.distance) / 40)
            rival_sound.update(near, .55 * closeness)
        else:
            rival_sound.silence()

    # ---------------------------------------------------------------- ghost
    def trace_ghost(self, race):
        """Record the player's laps; keep the fastest manual one as the ghost."""
        car = race.players[0]
        done = self.tracer.capture(race, car)
        if done and not (self.used_auto or self.used_assisted) and done[0] < self.ghost.lap_time and len(done[1]) > 10:
            self.ghost = GhostLap(*done)
            self.ghost.save(GHOST)
            self.flash[0] = (f'Bóng ma mới: {lap_clock(done[0])}', 2.5)

    def draw_ghost(self):
        race = self.race
        show = (self.state == 'race' and self.mode_key == 'time' and self.ghost.valid
                and race.started and not race.players[0].finished)
        pose = None
        if show:
            car = race.players[0]
            pose = self.ghost.pose(race.elapsed - car.lap_started)
        if pose is None:
            self.ghost_node.hide()
            return
        into, lane, heading = pose
        s = into + race.players[0].laps_done * self.track.length
        self.ghost_node.show()
        self.ghost_node.set_pos(*self.track.point(s, lane, .02))
        yaw = self.track.direction(s) - heading
        self.ghost_node.set_hpr(math.degrees(yaw) - 90, math.degrees(math.atan(self.track.slope(s))), 0)

    # ---------------------------------------------------------------- replay
    def make_replay_ui(self):
        top = self.a2dTopLeft.attach_new_node('replay badge')
        panel(top, .03, -.03, .30, .075, ACCENT)
        Label(self.font, top, .055, -.083, .036, WHITE, text='PHÁT LẠI', shadow=False)
        panel(top, .33, -.03, .87, .075, PANEL)
        self.replay_cam = Label(self.font_body, top, .355, -.083, .03, GREY, shadow=False)
        panel(top, .03, -.115, 1.17, .085, PANEL)
        self.replay_info = Label(self.font, top, .055, -.172, .034, WHITE, shadow=False)
        bottom = self.a2dBottomCenter.attach_new_node('replay timeline')
        panel(bottom, -.82, .27, 1.64, .19, PANEL)
        panel(bottom, -.78, .225, 1.56, .018, (.22, .24, .26, 1))
        self.replay_fill = panel(bottom, -.78, .225, 1.56, .018, ACCENT)
        self.replay_time = Label(self.font, bottom, -.78, .14, .032, WHITE, shadow=False)
        self.replay_speed = Label(self.font, bottom, .78, .14, .032, WHITE, TextNode.A_right, shadow=False)
        self.replay_hint = Label(self.font_body, bottom, 0, .095, .026, GREY, TextNode.A_center, shadow=False,
                                 text='Space  Phát / dừng     ← →  Tua     ↑ ↓  Tốc độ     '
                                      'N  Đổi xe     V  Góc nhìn')
        self.replay_ui = Group(top, bottom)
        self.replay_ui.hide()

    def toggle_replay(self):
        if self.state == 'results' and self.race_recorder.times:
            self.replay = Replay(self.race_recorder)
            self.replay.focus = 0
            self.director.current = None
            self.effects.particles.clear()
            self.state = 'replay'
            self.configure_views()
        elif self.state == 'replay':
            self.state = 'results'
            self.replay = None
            self.configure_views()

    def next_focus(self):
        if self.state == 'replay':
            self.replay.focus = (self.replay.focus + 1) % len(self.replay.cars)
            self.director.current = None

    def update_replay_ui(self):
        rp = self.replay
        focus = rp.cars[rp.focus]
        order = rp.order()
        rank = order.index(rp.focus) + 1
        i = max(0, min(len(rp.rec.times) - 1, int((rp.clock - rp.start) * 30)))
        progress = rp.rec.progress[i][rp.focus] if rp.rec.progress else focus.distance
        lap = max(1, int(progress // self.track.length) + 1)
        lap_text = str(lap) if self.mode_key == 'practice' else f'{min(lap, self.race.mode.laps)}/{self.race.mode.laps}'
        name = focus.name if focus.is_player else f'{focus.name} (AI)'
        self.replay_info.set(f'{name}     ·     HẠNG {rank}/{len(rp.cars)}     ·     VÒNG {lap_text}'
                             f'     ·     {round(focus.speed * 3.6)} KM/H     ·     SỐ {focus.gear}')
        self.replay_cam.set(Director.NAMES[self.director.mode])
        share = 0. if rp.duration <= 0 else (rp.clock - rp.start) / rp.duration
        self.replay_fill.set_scale(max(.001, share), 1, 1)
        self.replay_time.set(f'{lap_clock(rp.clock - rp.start)}  /  {lap_clock(rp.duration)}')
        state = 'TẠM DỪNG' if not rp.playing else f'{rp.speed:g}×'
        self.replay_speed.set(state)

    # ---------------------------------------------------------------- settings
    def open_settings(self):
        if self.state in ('menu','paused'):
            self.nav.return_to = self.state
            self.nav.goto('settings')

    def settings_key(self, row, step):
        if self.state == 'replay':
            if step:
                self.replay.seek(step * 5.)
            if row:
                speeds = (.25,.5,1.,2.,4.)
                self.replay.speed = speeds[max(0,min(4,speeds.index(self.replay.speed)-row))]
        elif self.state != 'race':
            self.nav.move(row or step)

    def apply_settings(self):
        volume = self.settings['volume'] / 10
        for manager in self.sfxManagerList:
            manager.set_volume(volume)
        if self.win.get_properties().get_fullscreen() != self.settings['fullscreen']:
            self.set_fullscreen(self.settings['fullscreen'])

    def toggle_fullscreen(self):
        self.settings['fullscreen'] = not self.settings['fullscreen']
        self.apply_settings()
        self.save_settings()

    def toggle_assists(self):
        if self.state not in ('race', 'settings', 'menu', 'brief'):
            return
        self.settings['assists'] = not self.settings['assists']
        self.guide_at = -1.
        self.save_settings()

    def set_fullscreen(self, full):
        from panda3d.core import WindowProperties
        props = WindowProperties()
        if full:
            props.set_size(self.pipe.get_display_width(), self.pipe.get_display_height())
        else:
            props.set_size(1280, 720)
        props.set_fullscreen(full)
        self.win.request_properties(props)

    def load_settings(self):
        settings = dict(DEFAULTS)
        settings['paint'] = 0
        try:
            stored = json.loads(SETTINGS.read_text(encoding='utf-8'))
            if type(stored.get('paint')) is int and stored['paint'] in range(len(CAR_COLORS)):
                settings['paint'] = stored['paint']
            for key, _, values, _ in OPTIONS:
                if stored.get(key) in values:
                    settings[key] = stored[key]
            if stored.get('input') in ('keyboard', 'hands'):
                settings['input'] = stored['input']
        except (OSError, ValueError, AttributeError):
            pass
        if self.bench:
            settings['fullscreen'] = False
        return settings

    def save_settings(self):
        if self.bench:
            return
        try:
            SETTINGS.write_text(json.dumps(self.settings, indent=2), encoding='utf-8')
        except OSError:
            pass

    # ---------------------------------------------------------------- records
    def load_records(self):
        try:
            records = json.loads(RECORDS.read_text(encoding='utf-8'))
            return records if isinstance(records, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_records(self):
        try:
            RECORDS.write_text(json.dumps(self.records, indent=2), encoding='utf-8')
        except OSError:
            pass

    # ---------------------------------------------------------------- bench
    def start_bench(self):
        b = self.bench
        self.pick_mode(b.get('mode', 'gp'), True, False)
        self.begin_race()
        self.bench_frames = []
        self.bench_clock = 0.
        self.bench_background = 0
        self.bench_shots = list(b.get('shots', []))

    def bench_tick(self, dt):
        b = self.bench
        dt = self.clock.get_dt()                  # real frame time, not the capped one
        props = self.win.get_properties()
        if props.get_minimized() or not props.get_foreground():
            self.bench_background += 1
        self.bench_clock += dt
        if self.bench_shots and self.bench_clock >= self.bench_shots[0][0]:
            _, path = self.bench_shots.pop(0)
            self.win.save_screenshot(Filename.from_os_specific(path))
        if self.bench_clock > b.get('warmup', 4):
            self.bench_frames.append(dt)
        if self.bench_clock > b.get('warmup', 4) + b.get('seconds', 20):
            frames = sorted(self.bench_frames)
            count = len(frames)
            avg = sum(frames) / count
            low = sum(frames[-max(1, count // 100):]) / max(1, count // 100)
            size = f'{self.win.get_x_size()}x{self.win.get_y_size()}'
            print(f'BENCH mode={self.mode_key} size={size} cars={len(self.race.drivers)} '
                  f'frames={count} avg_fps={1 / avg:.1f} avg_ms={avg * 1000:.2f} '
                  f'worst1%_ms={low * 1000:.2f} p95_ms={frames[int(count * .95)] * 1000:.2f} '
                  f'frames_without_focus={self.bench_background}', flush=True)
            self.userExit()

    def userExit(self):
        if self.hands:
            self.hands.stop()
        for sound in self.car_sounds:
            sound.stop()
        super().userExit()
