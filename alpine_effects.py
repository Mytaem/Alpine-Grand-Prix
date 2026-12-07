"""Visual feedback on the track: skid marks, tyre smoke and gravel dust.

Everything is generated in code. Skid marks live in one dynamic mesh (one draw
call); particles come from a fixed pool of soft billboards.
"""
import math
import random

from panda3d.core import (CardMaker, Geom, GeomNode, GeomTriangles, GeomVertexData,
                          GeomVertexFormat, GeomVertexWriter, OmniBoundingVolume, PNMImage, Point3, Texture,
                          TransparencyAttrib, Vec3)


class SkidMarks:
    WIDTH = .22

    def __init__(self, parent, capacity=1600):
        self.capacity = capacity
        self.data = GeomVertexData('skid marks', GeomVertexFormat.get_v3c4(), Geom.UH_dynamic)
        self.data.set_num_rows(capacity * 4)
        tris = GeomTriangles(Geom.UH_static)
        for i in range(capacity):
            b = i * 4
            tris.add_vertices(b, b + 1, b + 2)
            tris.add_vertices(b, b + 2, b + 3)
        geom = Geom(self.data)
        geom.add_primitive(tris)
        node = GeomNode('skid marks')
        node.add_geom(geom)
        node.set_bounds(OmniBoundingVolume())       # vertices move; never cull the trail
        self.node = parent.attach_new_node(node)
        self.node.set_transparency(TransparencyAttrib.M_alpha)
        self.node.set_light_off()
        self.node.set_shader_off()
        self.node.set_depth_write(False)
        self.node.set_depth_offset(2)
        self.node.node().set_final(True)
        self.next = 0
        self.trails = {}
        self.clear()

    def clear(self):
        vertex = GeomVertexWriter(self.data, 'vertex')
        color = GeomVertexWriter(self.data, 'color')
        for _ in range(self.capacity * 4):
            vertex.add_data3(0, 0, -500)
            color.add_data4(0, 0, 0, 0)
        self.trails.clear()
        self.next = 0

    def mark(self, key, point, side, strength):
        """Extend the trail `key` to `point`; `side` is the car's unit right vector."""
        half = side * (self.WIDTH / 2)
        left, right = point - half, point + half
        last = self.trails.get(key)
        if last is None or (point - last[2]).length() > 3.:
            self.trails[key] = (left, right, point)
            return
        if (point - last[2]).length() < .5:
            return
        row = self.next * 4
        self.next = (self.next + 1) % self.capacity
        vertex = GeomVertexWriter(self.data, 'vertex')
        color = GeomVertexWriter(self.data, 'color')
        vertex.set_row(row)
        color.set_row(row)
        alpha = .18 + .42 * min(1., strength)
        for p in (last[0], last[1], right, left):
            vertex.set_data3(p)
            color.set_data4(.04, .04, .045, alpha)
        self.trails[key] = (left, right, point)

    def lift(self, key):
        self.trails.pop(key, None)


def soft_texture():
    size = 64
    image = PNMImage(size, size, 4)
    for y in range(size):
        for x in range(size):
            d = math.hypot(x - size / 2 + .5, y - size / 2 + .5) / (size / 2)
            image.set_xel_a(x, y, 1, 1, 1, min(1., max(0., 1 - d) * 1.6) ** 1.3)
    texture = Texture('puff')
    texture.load(image)
    return texture


class Particles:
    def __init__(self, parent, count=110):
        texture = soft_texture()
        card = CardMaker('puff')
        card.set_frame(-.5, .5, -.5, .5)
        self.root = parent.attach_new_node('particles')
        self.root.set_transparency(TransparencyAttrib.M_alpha)
        self.root.set_light_off()
        self.root.set_shader_off()
        self.root.set_depth_write(False)
        self.root.set_bin('fixed', -5)
        self.pool = []
        for _ in range(count):
            node = self.root.attach_new_node(card.generate())
            node.set_texture(texture)
            node.set_billboard_point_eye()
            node.hide()
            self.pool.append({'node': node, 'life': 0., 'age': 0., 'vel': Vec3(), 'size': 1.,
                              'grow': 1., 'color': (1, 1, 1, 1)})
        self.next = 0
        self.rng = random.Random(9)

    def emit(self, point, velocity, color, size, life, grow):
        p = self.pool[self.next]
        self.next = (self.next + 1) % len(self.pool)
        jitter = Vec3(self.rng.uniform(-.6, .6), self.rng.uniform(-.6, .6), self.rng.uniform(.2, .9))
        p.update(life=life, age=0., vel=velocity + jitter, size=size, grow=grow, color=color)
        p['node'].set_pos(point)
        p['node'].show()

    def update(self, dt):
        for p in self.pool:
            if p['age'] >= p['life']:
                continue
            p['age'] += dt
            node = p['node']
            if p['age'] >= p['life']:
                node.hide()
                continue
            t = p['age'] / p['life']
            p['vel'] *= math.exp(-2.2 * dt)
            node.set_pos(node.get_pos() + p['vel'] * dt)
            node.set_scale(p['size'] + p['grow'] * t)
            r, g, b, a = p['color']
            node.set_color(r, g, b, a * (1 - t))

    def clear(self):
        for p in self.pool:
            p['age'] = p['life'] = 0.
            p['node'].hide()


class TrackEffects:
    """Turns each car's tyre state into marks, smoke and dust."""

    def __init__(self, render, track):
        self.track = track
        self.skids = SkidMarks(render)
        self.particles = Particles(render)
        self.cooldown = {}

    def reset(self):
        self.skids.clear()
        self.particles.clear()

    def update(self, dt, drivers):
        track = self.track
        for index, car in enumerate(drivers):
            yaw = track.direction(car.distance) - car.heading
            forward = Vec3(math.cos(yaw), math.sin(yaw), 0)
            right = Vec3(forward.y, -forward.x, 0)
            base = Point3(*track.point(car.distance, car.lane, .035))
            sliding = car.slip > .3 and car.speed > 8
            locking = car.braking > .85 and car.speed > 14 and car.long_acc < -9
            for k, offset in enumerate((-.86, .86)):
                key = (index, k)
                wheel = base - forward * 1.38 + right * offset
                on_road = abs(car.lane + offset) < 6.4 + .65
                if (sliding or locking) and on_road and not car.gravel:
                    self.skids.mark(key, wheel, right, max(car.slip, .6 if locking else 0))
                else:
                    self.skids.lift(key)
            # Particles, rate-limited per car.
            wait = self.cooldown.get(index, 0.) - dt
            if wait <= 0:
                rear = base - forward * 2.0
                back = forward * (-.15 * car.speed)
                if car.gravel and car.speed > 5:
                    amount = min(1., car.speed / 30)
                    for offset in (-.8, .8):
                        self.particles.emit(rear + right * offset, back + Vec3(0, 0, 1.4),
                                            (.56, .50, .40, .85 * amount), 2.2, 1.5, 6.)
                    wait = .03
                elif car.slip > .6 and car.speed > 10:
                    self.particles.emit(rear, back * .5 + Vec3(0, 0, .7), (.86, .86, .86, .6),
                                        1.8, 1.6, 5.)
                    wait = .04
                else:
                    wait = 0.
            self.cooldown[index] = wait
        self.particles.update(dt)
