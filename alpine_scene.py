"""Procedural models for the Col du Lac circuit. All dimensions are in metres."""
import math
import random
from pathlib import Path
from panda3d.core import (BitMask32, Filename, Geom, GeomNode, GeomTriangles, GeomVertexData,
                          GeomVertexFormat, GeomVertexWriter, PNMImage, Texture, TexturePool, Vec3)


def rgb(code):
    return tuple(int(code[i:i+2], 16)/255 for i in (0, 2, 4)) + (1,)


class Mesh:
    def __init__(self, name, textured=False):
        self.name = name
        layout = GeomVertexFormat.get_v3n3c4t2() if textured else GeomVertexFormat.get_v3n3c4()
        self.data = GeomVertexData(name, layout, Geom.UH_static)
        self.uv = GeomVertexWriter(self.data,'texcoord') if textured else None
        self.vertices, self.normals, self.colors = (GeomVertexWriter(self.data, field)
                                                    for field in ('vertex', 'normal', 'color'))
        self.faces = GeomTriangles(Geom.UH_static)
        self.faces.set_index_type(Geom.NT_uint32)

    def face(self, points, color):
        normal = (Vec3(*points[1])-Vec3(*points[0])).cross(Vec3(*points[2])-Vec3(*points[0]))
        normal.normalize()
        start = self.vertices.get_write_row()
        for point in points:
            self.vertices.add_data3(*point)
            self.normals.add_data3(normal)
            self.colors.add_data4(*color)
        for i in range(1,len(points)-1):
            self.faces.add_vertices(start, start+i, start+i+1)

    def box(self, x,y,z, width,length,height, color):
        base = [(x+a*width/2,y+b*length/2,z) for a,b in ((-1,-1),(1,-1),(1,1),(-1,1))]
        top = [(a,b,c+height) for a,b,c in base]
        self.face(top,color)
        for i in range(4):
            j = (i+1)%4
            self.face([base[i],base[j],top[j],top[i]],color)

    def attach(self, parent):
        geom = Geom(self.data)
        geom.add_primitive(self.faces)
        node = GeomNode(self.name)
        node.add_geom(geom)
        path = parent.attach_new_node(node)
        path.set_two_sided(True)
        return path


def build_medal(parent, metal):
    """Mint a bevelled alpine badge in the X/Z plane facing the results camera."""
    mesh = Mesh('alpine medal')
    angles = [math.tau * i / 24 for i in range(24)]

    def ring(radius, depth):
        return [(radius * math.cos(a), depth, radius * math.sin(a)) for a in angles]

    def shade(factor):
        return tuple(min(1., c * factor) for c in metal[:3]) + (1.,)

    outer, rim, field = ring(1., .14), ring(1., -.10), ring(.84, -.20)
    for i, angle in enumerate(angles):
        j = (i + 1) % len(angles)
        mesh.face([outer[i], outer[j], rim[j], rim[i]], shade(.56))
        mesh.face([rim[i], rim[j], field[j], field[i]], shade(.88 + .32 * math.sin(angle)))
    mesh.face(field, shade(.75))
    for outline, brightness in (
            (((-.66,-.30), (-.10,.47), (.50,-.30)), 1.32),
            (((-.10,.47), (.50,-.30), (.19,-.30)), .56),
            (((.18,-.30), (.42,.10), (.69,-.30)), 1.12)):
        mesh.face([(x, -.22, z) for x,z in outline], shade(brightness))
    node = mesh.attach(parent)
    node.set_pos(.57, 0, .33)
    node.set_scale(.16)
    node.set_light_off()
    node.set_bin('fixed', 13)
    node.hide()
    return node


def loft(mesh, rings, color, closed_ring=True, caps=True):
    """Skin a sequence of cross-sections with smooth (averaged) normals."""
    n = len(rings[0])
    normals = [[Vec3(0, 0, 0) for _ in range(n)] for _ in rings]
    span = n if closed_ring else n - 1
    for r in range(len(rings) - 1):
        for i in range(span):
            j = (i + 1) % n
            a, b, c = Vec3(*rings[r][i]), Vec3(*rings[r][j]), Vec3(*rings[r + 1][i])
            face = (b - a).cross(c - a)
            for rr, ii in ((r, i), (r, j), (r + 1, i), (r + 1, j)):
                normals[rr][ii] += face
    start = mesh.vertices.get_write_row()
    for r, ring in enumerate(rings):
        centre = sum((Vec3(*p) for p in ring), Vec3(0, 0, 0)) / len(ring)
        for i, point in enumerate(ring):
            normal = normals[r][i]
            if normal.length() > 0:
                normal.normalize()
            if normal.dot(Vec3(*point) - centre) < 0:     # always point away from the axis
                normal = -normal
            mesh.vertices.add_data3(*point)
            mesh.normals.add_data3(normal)
            mesh.colors.add_data4(*color)
    for r in range(len(rings) - 1):
        for i in range(span):
            j = (i + 1) % n
            a, b = start + r * n + i, start + r * n + j
            c, d = start + (r + 1) * n + i, start + (r + 1) * n + j
            mesh.faces.add_vertices(a, b, d)
            mesh.faces.add_vertices(a, d, c)
    if caps:
        mesh.face(rings[0][::-1], color)
        mesh.face(rings[-1], color)


def body_section(y, half, bottom, top):
    """Cross-section of a GT body: narrow sill, flared shoulder, rounded top."""
    shape = ((.80, 0.), (.96, .28), (1., .55), (.97, .80), (.86, .95), (.62, 1.))
    right = [(half * x, y, bottom + (top - bottom) * z) for x, z in shape]
    left = [(-x, y, z) for x, y, z in reversed(right)]
    return right + left


def cabin_section(y, half, bottom, top):
    shape = ((1., 0.), (.93, .55), (.72, .92), (.45, 1.))
    right = [(half * x, y, bottom + (top - bottom) * z) for x, z in shape]
    return right + [(-x, y, z) for x, y, z in reversed(right)]


def build_car(parent, paint):
    """Procedural GT coupe, 4.5 m long. Returns the node to roll/pitch."""
    root = parent.attach_new_node('car body')
    shell = Mesh('bodywork')
    body, dark, glass = rgb(paint), rgb('15181c'), rgb('1b2630')
    tyre, rim, trim = rgb('17181a'), rgb('9aa3a8'), rgb('2a2e33')
    # Lower body: bumpers, wheel-arch flares at the axles, tapering nose.
    stations = [(-2.27, .74, .30, .74), (-2.16, .90, .25, .88), (-1.80, .98, .23, .97),
                (-1.38, 1.00, .23, .98), (-0.95, .95, .23, .95), (-0.20, .93, .23, .93),
                (0.60, .93, .23, .91), (1.05, .97, .23, .88), (1.38, .99, .23, .86),
                (1.82, .95, .24, .78), (2.12, .86, .26, .67), (2.30, .66, .31, .56)]
    loft(shell, [body_section(*st) for st in stations], body)
    # Cabin and roof: dark glass with a body-coloured roof panel.
    cabin = [(-1.62, .80, .86, .90), (-1.15, .74, .86, 1.22), (-0.55, .71, .86, 1.33),
             (0.25, .70, .86, 1.33), (0.80, .76, .86, 1.10), (1.12, .82, .86, .90)]
    windows = Mesh('glazing')
    loft(windows, [cabin_section(*st) for st in cabin], glass)
    windows.attach(root)
    for side in (-1, 1):
        # The B-pillar follows the contour of the side window.
        shell.face([(side*.745,-.56,.89),(side*.741,-.45,.89),
                    (side*.517,-.45,1.302),(side*.517,-.56,1.302)], dark)
        shell.box(side*.966,-.48,.756,.032,.18,.022,trim)
        shell.box(side*.855,.73,.917,.21,.035,.035,dark)
        shell.box(side*.966,.72,.933,.19,.22,.11,body)
    for x in (-.57,.57):
        shell.box(x,-1.92,.91,.045,.18,.17,trim)
    shell.box(0,-1.98,1.08,1.91,.25,.047,dark)
    for x in (-.95,.95):
        shell.box(x,-1.98,1.045,.029,.29,.12,trim)
    for x in (-.49,.49):
        for k in range(4):
            y=1.22+.087*k
            shell.box(x,y,.882-.105*(y-1.22),.24,.033,.012,dark)
    roof = [(-1.02, .52, 1.25, 1.285), (-0.5, .56, 1.33, 1.355), (0.2, .55, 1.33, 1.355),
            (0.55, .50, 1.24, 1.275)]
    loft(shell, [cabin_section(*st) for st in roof], body)
    # Details: splitter, diffuser, ducktail, mirrors, grille, exhausts.
    shell.box(0, 2.20, .20, 1.55, .25, .06, dark)
    shell.box(0, -2.18, .21, 1.50, .22, .14, dark)
    for rib in (-.45, -.15, .15, .45):
        shell.box(rib, -2.26, .19, .03, .12, .14, trim)
    shell.box(0, -2.08, .86, 1.50, .22, .05, body)
    shell.box(0, 2.27, .40, .80, .04, .10, dark)
    for side in (-1, 1):
        shell.box(side * .82, .95, .92, .16, .10, .08, body)
        shell.box(side * .40, -2.28, .27, .12, .06, .07, rgb('6d7378'))
        shell.box(side * .99, -.6, .30, .03, 1.6, .05, dark)          # side skirt
    # Split front intakes, slatted radiator and swept running lights.
    for side in (-1, 1):
        shell.face([(side*.18,2.309,.385),(side*.60,2.309,.385),
                    (side*.55,2.307,.52),(side*.19,2.307,.52)],dark)
        for y in (.407,.445,.483):
            shell.box(side*.376,2.312,y,.33,.009,.008,trim)
        shell.face([(side*.68,2.234,.44),(side*.811,2.17,.44),
                    (side*.80,2.17,.565),(side*.67,2.234,.565)],dark)
        # Canopy frames follow the window profile instead of crossing the cabin.
        for y,w,h in ((-.54,.718,1.33),(.26,.706,1.32)):
            frame=[(side*(w*f+.007),y+dy,.86+(h-.86)*z)
                   for f,z,dy in ((1.,0.,-.025),(.93,.55,-.025),(.72,.92,-.025),
                                   (.72,.92,.025),(.93,.55,.025),(1.,0.,.025))]
            shell.face(frame,trim)
        shell.box(side*.46,-2.281,.576,.34,.018,.026,dark)
    shell.box(0,-2.284,.558,.38,.021,.115,rgb('29303a'))
    shell.box(0,-2.299,.605,.24,.006,.012,rgb('bdc5c7'))
    shell.attach(root)
    accents = Mesh('running lights')
    for side in (-1,1):
        accents.face([(side*.41,2.229,.638),(side*.87,2.105,.681),
                      (side*.86,2.101,.700),(side*.41,2.218,.657)],rgb('e0f4ff'))
        accents.face([(side*.30,-2.278,.747),(side*.73,-2.275,.747),
                      (side*.73,-2.275,.765),(side*.30,-2.278,.765)],rgb('ff5941'))
    leds=accents.attach(root)
    leds.set_light_off()
    leds.set_shader_off()
    # Wheels are separate nodes: they spin with speed and the fronts steer.
    wheels, steering = [], []
    for side in (-1, 1):
        for axle, front in ((-1.38, False), (1.36, True)):
            mount = root.attach_new_node('front hub' if front else 'rear hub')
            mount.set_pos(side * .885, axle, .345)
            wheel = build_wheel(side).attach(mount)
            wheels.append(wheel)
            if front:
                steering.append(mount)
    # Lamps are unlit so they read clearly at distance; tail lamps brighten on braking.
    heads = Mesh('headlamps')
    tails = Mesh('tail lamps')
    for side in (-1, 1):
        tails.face([(side * .48, -2.275, .70), (side * .84, -2.255, .70),
                    (side * .84, -2.255, .78), (side * .48, -2.275, .78)][::-side], (1, .16, .18, 1))
        heads.face([(side * .42, 2.255, .58), (side * .74, 2.175, .60),
                    (side * .74, 2.175, .66), (side * .42, 2.255, .64)][::side], rgb('f4f1e2'))
    for mesh in (heads, tails):
        node = mesh.attach(root)
        node.set_light_off()
        node.set_shader_off()
    brake = root.find('tail lamps')
    brake.set_color_scale(.55, .55, .55, 1)
    root.set_python_tag('wheels', wheels)
    root.set_python_tag('steering', steering)
    root.set_python_tag('brake', brake)
    return root


def build_wheel(side):
    """Tyre, rim face and five spokes, centred on the hub."""
    mesh = Mesh('wheel')
    tyre, rim, trim, spoke = rgb('17181a'), rgb('9aa3a8'), rgb('2a2e33'), rgb('5f666c')
    half = .143
    def ring(x, radius):
        return [(side*x, radius*math.cos(i*math.tau/40), radius*math.sin(i*math.tau/40))
                for i in range(40)]
    loft(mesh, [ring(-half,.30), ring(-.11,.345), ring(.11,.345), ring(half,.315),
                ring(half+.003,.244)], tyre, caps=False)
    loft(mesh, [ring(half+.004,.245),ring(half+.014,.231),ring(half-.018,.218)],rim,caps=False)
    mesh.face(ring(half-.019,.222)[::side],rgb('242931'))
    mesh.face(ring(half-.016,.19)[::side],rgb('555961'))
    mesh.box(side*(half-.005),-.14,-.057,.025,.058,.12,rgb('9a422b'))
    for k in range(10):
        a=k*math.tau/10
        blade=[(side*(half+.019),r*math.cos(a+t),r*math.sin(a+t))
               for r,t in ((.052,-.20),(.234,.06),(.234,.18),(.052,.17))]
        mesh.face(blade[::side],rim)
    mesh.face(ring(half+.022,.060)[::side],trim)
    mesh.face(ring(half+.024,.031)[::side],rim)
    mesh.face(ring(-half,.30)[::-side],tyre)
    return mesh


def in_corner(track, s, margin=25.):
    for c in track.corners:
        if ((s - (c.entry - margin)) % track.length) <= ((c.exit - c.entry) % track.length) + 2 * margin:
            return c
    return None


def alpine_horizon(parent):
    path = Path(__file__).resolve().parent / 'assets' / 'col_du_lac.jpg'
    landscape = TexturePool.load_texture(Filename.from_os_specific(str(path)))
    landscape.set_wrap_u(Texture.WM_mirror)
    landscape.set_wrap_v(Texture.WM_clamp)
    landscape.set_minfilter(Texture.FT_linear_mipmap_linear)
    sky = Mesh('Col du Lac panorama', textured=True)
    elevations = (-30, -16, 0, 15, 32, 50, 70, 89.9)
    for i in range(96):
        for low, high in zip(elevations, elevations[1:]):
            corners = ((i, low), (i+1, low), (i+1, high), (i, high))
            points = []
            for sector, elevation in corners:
                a, e = math.tau * sector / 96, math.radians(elevation)
                radius = 1680 * math.cos(e)
                points.append((radius*math.cos(a), radius*math.sin(a), 1680*math.sin(e)))
                sky.uv.add_data2(sector / 48, (elevation + 16) / 48)
            sky.face(points, (1, 1, 1, 1))
    dome = sky.attach(parent)
    dome.set_texture(landscape)
    dome.set_shader_off()
    dome.set_light_off()
    dome.set_fog_off()
    dome.set_bin('background', 0)
    dome.set_depth_write(False)
    dome.hide(BitMask32.bit(5))
    # Put a rolling, forested ridge between the valley floor and the distant
    # peaks. Its silhouette moves against the panorama as the car gains altitude.
    hills = Mesh('forested foothills', textured=True)
    rings = ((455,0.,.01), (555,.25,.08), (665,.7,.16), (790,1.,.25))
    for i in range(144):
        for j in range(len(rings)-1):
            points = []
            for sector, layer in ((i,j), (i+1,j), (i+1,j+1), (i,j+1)):
                a = sector * math.tau / 144
                radius, rise, v = rings[layer]
                crest = 88 + 22*math.sin(3*a) + 17*math.cos(7*a+.8) + 7*math.sin(15*a)
                r = radius + rise*36*math.sin(5*a)
                points.append((r*math.cos(a),r*math.sin(a),-38 + rise*crest))
                hills.uv.add_data2(sector/72, v + .025*math.cos(8*a)*rise)
            hills.face(points,(.73,.81,.80,1))
    wooded = hills.attach(parent)
    wooded.set_texture(landscape)
    wooded.set_light_off()
    wooded.set_shader_off()
    wooded.set_fog_off()
    wooded.hide(BitMask32.bit(5))
    return landscape


def build_world(parent, track):
    from alpine_race import ROAD_EDGE, KERB_EDGE, WALL, grid_slot, GRID_SLOTS
    rng = random.Random(712)
    landscape = alpine_horizon(parent)
    mesh = Mesh('asphalt, kerbs and scenery')
    white,red = map(rgb,('ece6d7','d74d34'))
    road = Mesh('racing surface', textured=True)
    runoff = Mesh('gravel traps', textured=True)
    grit = PNMImage(256,256,3)
    for y in range(256):
        for x in range(256):
            lane = (x+.5)/256
            rubber = math.exp(-((lane-.455)/.047)**2)+math.exp(-((lane-.545)/.047)**2)
            # Tar patches and aggregate repeat seamlessly along the racing surface.
            wear = math.sin(math.tau*y/256+1.4*math.cos(lane*9))
            value = .29+rng.uniform(-.036,.036)-(.085+.014*wear)*rubber+.009*wear
            if rng.random() < .035:
                value += .065
            grit.set_xel(x,y,value*.98,value,value*1.04)
    texture = Texture('tarmac')
    texture.load(grit)
    texture.set_minfilter(Texture.FT_linear_mipmap_linear)
    texture.set_anisotropic_degree(8)
    stones = PNMImage(128,128,3)
    stones.fill(.49,.47,.42)
    gravel_rng = random.Random(83)
    for _ in range(4300):
        x, y = gravel_rng.randrange(128), gravel_rng.randrange(128)
        tone = gravel_rng.uniform(.35,.66)
        stones.set_xel(x, y, tone, tone*.96, tone*.87)
        stones.set_xel((x+1)%128, (y+1)%128, tone*.76, tone*.72, tone*.65)
    gravel = Texture('crushed stone')
    gravel.load(stones)
    gravel.set_minfilter(Texture.FT_linear_mipmap_linear)
    gravel.set_anisotropic_degree(8)
    def strip(a,b,left,right,height,color):
        left,right = sorted((left,right))
        mesh.face([track.point(a,left,height),track.point(a,right,height),
                   track.point(b,right,height),track.point(b,left,height)],color)
    count = 560
    concrete, grass = rgb('a9a8a2'), rgb('5d6f45')
    rail_n = WALL + .1
    road_repeat = track.length / round(track.length / 6)
    gravel_repeat = track.length / round(track.length / 2.5)
    for i in range(count):
        a,b = track.length*i/count,track.length*(i+1)/count
        road.face([track.point(a,-ROAD_EDGE),track.point(a,ROAD_EDGE),track.point(b,ROAD_EDGE),
                   track.point(b,-ROAD_EDGE)],(1,1,1,1))
        for s,lane in ((a,-ROAD_EDGE),(a,ROAD_EDGE),(b,ROAD_EDGE),(b,-ROAD_EDGE)):
            road.uv.add_data2(.5 + (lane-track.racing_line(s))/18, s/road_repeat)
        corner = in_corner(track, a)
        for side in (-1,1):
            strip(a,b,side*6.10,side*6.23,.016,white)
            # Red and white kerbs mark the bends; straights get plain concrete.
            if corner:
                color = red if i%2 else white
                for inner,outer,h1,h2 in ((ROAD_EDGE,ROAD_EDGE+.24,.01,.085),
                                          (ROAD_EDGE+.24,KERB_EDGE,.085,.022)):
                    points = [track.point(a,side*inner,h1),track.point(a,side*outer,h2),
                              track.point(b,side*outer,h2),track.point(b,side*inner,h1)]
                    mesh.face(points[::side], color)
            else:
                strip(a,b,side*ROAD_EDGE,side*KERB_EDGE,.022,concrete)
            left,right = sorted((side*KERB_EDGE,side*(rail_n+.6)))
            corners = ((a,left),(a,right),(b,right),(b,left))
            runoff.face([track.point(s,lane,-.04) for s,lane in corners], (1,1,1,1))
            for s,lane in corners:
                runoff.uv.add_data2(lane/gravel_repeat,s/gravel_repeat)
            # The verge follows elevation, then blends down to the valley floor.
            outer_a = track.point(a,side*70)
            outer_b = track.point(b,side*70)
            # Meadow colour drifts slowly along the lap so the verge never looks flat.
            tint = 1+.07*math.sin(a*.011+side*1.7)+.05*math.sin(a*.047)+rng.uniform(-.025,.025)
            meadow = (grass[0]*tint, grass[1]*tint, grass[2]*tint*.97, 1)
            verge = [track.point(a,side*(rail_n+.6),-.05),track.point(b,side*(rail_n+.6),-.05),
                     (*outer_b[:2],-35),(*outer_a[:2],-35)]
            mesh.face(verge[::-side],meadow)
            # Continuous guard rail exactly where the physics wall is.
            for z in (.48,.74):
                mesh.face([track.point(a,side*rail_n,z),track.point(b,side*rail_n,z),
                           track.point(b,side*rail_n,z+.15),track.point(a,side*rail_n,z+.15)],rgb('b6bfc0'))
            if i%2 == 0:
                mesh.box(*track.point(a,side*(rail_n+.12)),.14,.16,.90,rgb('606968'))
        if i%12==0:
            side = rng.choice((-1,1))
            for lane in (rng.uniform(14,18),rng.uniform(23,32)):
                x,y,z = track.point(a, side*lane)
                slope = (lane-rail_n-.6)/(70-rail_n-.6)
                pine(mesh,x,y,z + (-35-z)*slope,rng.uniform(6,11))
    # Start line, grid boxes that match the real grid slots, gantry.
    for row in range(2):
        for col in range(16):
            strip(row*.75,(row+1)*.75,-6.4+col*.8,-5.6+col*.8,.032,
                  white if (row+col)%2 else rgb('20252b'))
    for slot in range(GRID_SLOTS):
        s,lane = grid_slot(slot)
        strip(s+2.3,s+2.46,lane-1.5,lane+1.5,.026,white)
        for side in (-1,1):
            strip(s+1.0,s+2.4,lane+side*1.45-.06,lane+side*1.45+.06,.026,white)
    for side in (-1,1):
        mesh.box(*track.point(1,side*8),.55,.60,6.7,rgb('333c40'))
    mesh.face([track.point(1,-8,5.65),track.point(1,8,5.65),
               track.point(1,8,6.75),track.point(1,-8,6.75)],rgb('202e36'))
    mesh.face([track.point(.96,-8,5.65),track.point(.96,8,5.65),
               track.point(.96,8,5.76),track.point(.96,-8,5.76)],rgb('f18a47'))
    landmarks(mesh, track, rng)
    mesh.box(0,0,-42,5200,5200,6,rgb('5f7049'))
    mesh.attach(parent)
    road.attach(parent).set_texture(texture)
    runoff.attach(parent).set_texture(gravel)
    return landscape


def pine(mesh, x, y, z, h):
    mesh.box(x,y,z-4,.33,.33,4+h*.85,rgb('493c32'))
    seed = x*.37+y*.23
    for level in range(7):
        phase = seed+level*2.399
        base = z+h*(.12+.115*level)
        radius = h*(.26-.032*level)
        crown = (x+.03*h*math.sin(phase), y, base+h*(.25-.014*level))
        skirt = []
        for k in range(16):
            a=phase+k*math.tau/16
            spread=radius*(1 if k%2 else .64)*(1+.12*math.sin(3*a))
            skirt.append((x+spread*math.cos(a), y+spread*math.sin(a),
                          base+h*(.035*math.sin(4*a)-.055*(k%2))))
        for k,b in enumerate(skirt):
            tint=.68+.22*(level/6)+.10*math.cos(k*2.1+phase)
            mesh.face([b,skirt[(k+1)%16],crown],(.15*tint,.28*tint,.21*tint,1))


def outside_of(corner):
    return 1 if corner.turn == 'trái' else -1


def landmarks(mesh, track, rng):
    """One memorable object per section, so drivers can learn the lap."""
    corners = track.corners
    # T1 "Lac": a mountain lake in the infield.
    t1 = corners[0]
    cx,cy,_ = track.point(t1.apex,-outside_of(t1)*120)
    ring = [(cx+68*math.cos(a*math.tau/40),cy+44*math.sin(a*math.tau/40),-35.7) for a in range(40)]
    mesh.face(ring,rgb('4f8fb0'))
    mesh.face([(x*.97+cx*.03,y*.97+cy*.03,-35.6) for x,y,_ in ring],rgb('5c9cbc'))
    # T2 hairpin: a white chapel with a dark spire on the outside of the bend.
    t2 = corners[1]
    x,y,z = track.point(t2.apex,outside_of(t2)*30)
    mesh.box(x,y,z-3,7,11,9,rgb('ebe4d6'))
    mesh.box(x,y+3.5,z+6,3.2,3.2,7,rgb('ebe4d6'))
    for k in range(4):
        t,u = k*math.tau/4+math.pi/4,(k+1)*math.tau/4+math.pi/4
        mesh.face([(x+2.4*math.cos(t),y+3.5+2.4*math.sin(t),z+13),
                   (x+2.4*math.cos(u),y+3.5+2.4*math.sin(u),z+13),(x,y+3.5,z+21)],rgb('3b3f4a'))
    for k in (-1,1):
        mesh.face([(x+k*3.6,y-5.6,z+6),(x,y-5.6,z+9.5),(x,y+5.6,z+9.5),(x+k*3.6,y+5.6,z+6)][::k],rgb('8c3b2f'))
    # The crest before T3: a red and white radio mast.
    crest = max(range(0,int(track.length),4),key=track.height)
    x,y,z = track.point(crest,-36)
    for level in range(10):
        width = 2.2-.15*level
        mesh.box(x,y,z+level*4.5,width,width,4.5,rgb('d74d34' if level%2 else 'f2efe8'))
    mesh.box(x,y,z+45,.3,.3,6,rgb('d74d34'))
    # T3 "Sapins": a dense pine forest on both sides of the apex.
    t3 = corners[2]
    for _ in range(40):
        s = t3.entry-40+rng.uniform(0,(t3.exit-t3.entry)%track.length+80)
        lane = rng.choice((-1,1))*rng.uniform(14,40)
        pine(mesh,*track.point(s,lane),rng.uniform(9,16))
    # T4 "Thác": a cliff with a waterfall behind the outside of the bend.
    t4 = corners[3]
    base = t4.apex
    for j in range(-3,4):
        a,b = base+j*14,base+(j+1)*14
        top = 26+6*math.cos(j)
        mesh.face([track.point(a,outside_of(t4)*34,-6),track.point(b,outside_of(t4)*34,-6),
                   track.point(b,outside_of(t4)*38,top),track.point(a,outside_of(t4)*38,top)],
                  rgb('7d7b77' if j%2 else '8a8883'))
    for w in range(3):
        a = base-3+w*2.2
        mesh.face([track.point(a,outside_of(t4)*33.6,-5),track.point(a+2,outside_of(t4)*33.6,-5),
                   track.point(a+2,outside_of(t4)*37.6,27),track.point(a,outside_of(t4)*37.6,27)],
                  rgb(('e9f3f6','bcdbe6','d7eaf0')[w]))
    # Main straight: a grandstand on the left, facing the grid.
    seats = ('c8452f','2f6e9c','e0b13a','c8452f','2f6e9c')
    for step in range(5):
        lane_a, lane_b = -(14+step*1.6), -(14+(step+1)*1.6)
        for k in range(10):
            a,b = -70+k*10,-60+k*10
            mesh.face([track.point(a,lane_a,step*1.1),track.point(b,lane_a,step*1.1),
                       track.point(b,lane_a,(step+1)*1.1),track.point(a,lane_a,(step+1)*1.1)],rgb('5d6468'))
            mesh.face([track.point(a,lane_a,(step+1)*1.1),track.point(b,lane_a,(step+1)*1.1),
                       track.point(b,lane_b,(step+1)*1.1),track.point(a,lane_b,(step+1)*1.1)],rgb(seats[(k+step)%5]))
    for k in range(11):
        mesh.box(*track.point(-70+k*10,-22.5,0),.25,.25,9,rgb('4a5256'))
    mesh.face([track.point(-70,-13.2,9),track.point(30,-13.2,9),track.point(30,-23,9.6),track.point(-70,-23,9.6)],rgb('9fa5a8'))
    # Braking boards and chevrons (meshes; their numbers are added by build_signs).
    for corner in corners:
        out = outside_of(corner)
        for d in (150,100,50):
            s = corner.entry-d
            mesh.box(*track.point(s,out*8.4,-.2),.12,.12,1.4,rgb('5a5f63'))
            mesh.face([track.point(s,out*7.75,1.05),track.point(s,out*9.05,1.05),
                       track.point(s,out*9.05,2.25),track.point(s,out*7.75,2.25)],rgb('f4f1ea'))
            mesh.face([track.point(s+.01,out*7.65,.98),track.point(s+.01,out*9.15,.98),
                       track.point(s+.01,out*9.15,2.32),track.point(s+.01,out*7.65,2.32)],rgb('c43c2b'))
        if corner.radius < 90:
            span = (corner.exit-corner.entry)%track.length
            n = 10.45                       # rail line (physics wall is at 10.4)
            s = corner.entry
            while s < corner.entry+span:
                lane = out*(n-.06)
                mesh.face([track.point(s,lane,.9),track.point(s+2.6,lane,.9),
                           track.point(s+2.6,lane,1.9),track.point(s,lane,1.9)],rgb('f2c230'))
                for k in (0,1):
                    a = s+.5+k*.9
                    mesh.face([track.point(a,out*(n-.1),1.0),track.point(a+.45,out*(n-.1),1.0),
                               track.point(a+.95,out*(n-.1),1.4),track.point(a+.5,out*(n-.1),1.4)],rgb('1c1f24'))
                    mesh.face([track.point(a+.5,out*(n-.1),1.4),track.point(a+.95,out*(n-.1),1.4),
                               track.point(a+.45,out*(n-.1),1.8),track.point(a,out*(n-.1),1.8)],rgb('1c1f24'))
                s += 9.


def build_signs(parent, track, font=None):
    """Numbers on braking boards and corner name boards, readable from the car."""
    from panda3d.core import TextNode, Point3
    root = parent.attach_new_node('signs')

    def text(message, s, lane, z, scale, fg=(0,0,0,1), card=None):
        node = TextNode('sign')
        if font:
            node.set_font(font)
        node.set_text(message)
        node.set_align(TextNode.A_center)
        node.set_text_color(*fg)
        if card:
            node.set_card_color(*card)
            node.set_card_as_margin(.5,.5,.25,.25)
            node.set_card_decal(True)
        path = root.attach_new_node(node)
        path.set_pos(*track.point(s,lane,z))
        path.look_at(Point3(*track.point(s+12,lane,z)))
        path.set_p(0)
        path.set_scale(scale)
        return path

    for corner in track.corners:
        out = outside_of(corner)
        for d in (150,100,50):
            text(str(d),corner.entry-d-.03,out*8.4,1.38,.62)
        arrow = '←' if corner.turn == 'trái' else '→'
        text(f'{arrow}  T{corner.number}  {corner.name.upper()}',corner.entry-28,out*9.2,3.2,.9,
             fg=(1,1,1,1),card=(.11,.14,.17,.92))
        x,y,z = track.point(corner.entry-28,out*9.2)
        mesh = Mesh('sign post')
        mesh.box(x,y,z-.3,.15,.15,3.2,rgb('5a5f63'))
        mesh.attach(root)
    root.set_light_off()
    return root
