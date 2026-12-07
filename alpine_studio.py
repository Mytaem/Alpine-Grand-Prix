"""A lit inspection bay and procedural reflection material for the GT coupe."""
import math
from functools import lru_cache

from panda3d.core import CardMaker, Point3, Shader, TransparencyAttrib

from alpine_effects import soft_texture
from alpine_scene import Mesh, build_car, rgb


@lru_cache(maxsize=1)
def finish_shader():
    return Shader.make(Shader.SL_GLSL, """#version 130
        uniform mat4 p3d_ModelViewProjectionMatrix, p3d_ModelMatrix, p3d_ViewMatrixInverse;
        in vec4 p3d_Vertex, p3d_Color;
        in vec3 p3d_Normal;
        out vec3 normal, eye, pigment;
        void main() {
            vec3 world = (p3d_ModelMatrix * p3d_Vertex).xyz;
            eye = p3d_ViewMatrixInverse[3].xyz - world;
            normal = mat3(p3d_ModelMatrix) * p3d_Normal;
            pigment = p3d_Color.rgb;
            gl_Position = p3d_ModelViewProjectionMatrix * p3d_Vertex;
        }""", """#version 130
        uniform float glazing, studio;
        uniform sampler2D landscape;
        uniform vec4 p3d_ColorScale;
        in vec3 normal, eye, pigment;
        out vec4 color;
        void main() {
            vec3 n = normalize(normal), v = normalize(eye), r = reflect(-v,n);
            vec3 sun = normalize(vec3(-.50,.64,.60));
            float sky = smoothstep(-.10,.25,r.z);
            vec3 env = mix(vec3(.05,.065,.08),vec3(.64,.77,.91),sky);
            if (studio < .5) {
                vec2 uv = vec2(atan(r.y,r.x) / 3.141593,
                               (degrees(asin(clamp(r.z,-1.,1.))) + 16.) / 48.);
                vec3 hills = texture(landscape,uv).rgb;
                env = mix(vec3(.13,.135,.14),hills,smoothstep(-.22,-.04,r.z));
            }
            float strip = exp(-pow((r.z-.55-.13*r.x)*15.,2.));
            float edge = pow(1.-max(0.,dot(n,v)),3.);
            vec3 base = pigment * (.27 + .34*max(0.,n.z) + .60*max(0.,dot(n,sun)));
            vec3 coat = mix(base,env,.065+.34*edge);
            coat += vec3(.95,.95,1.)*strip*(.12+.28*studio);
            coat += vec3(1.,.87,.65)*pow(max(0.,dot(r,sun)),80.)*.85;
            vec3 glass = mix(vec3(.018,.036,.048),env,.31+.48*edge);
            glass += strip*vec3(.22,.26,.30);
            color = vec4(mix(coat,glass,glazing),1.)*p3d_ColorScale;
        }""")


def coat(body, studio=False):
    for name, glass in (('bodywork', 0.), ('glazing', 1.)):
        part = body.find(name)
        part.set_shader(finish_shader())
        part.set_shader_input('glazing', glass)
        part.set_shader_input('studio', float(studio))


class Showroom:
    def __init__(self, render):
        self.root = render.attach_new_node('Alpine GT inspection bay')
        self.root.set_x(4000)
        self.root.set_fog_off()
        architecture = Mesh('bay floor and wall panels')
        architecture.box(0, 0, -.28, 60, 60, .14, rgb('28303b'))
        light = Mesh('architectural light strips')
        steel, graphite = rgb('394453'), rgb('222b38')
        for i in range(-8, 9):
            architecture.box(i*2.2, 8., -.14, 2.17, .22, 7.8, graphite)
            architecture.box(i*2.2, 7.79, -.14, .065, .15, 7.8, steel)
            light.box(i*2.2, 7.66, 3.15, 1.95, .045, .055, rgb('bbd7e2'))
            architecture.box(0,i*2.,-.137,36,.012,.003, rgb('151b22'))
        for side in (-1.,1.):
            architecture.box(side*16,0,-.14,.2,32,8,graphite)
        for x in (-8., -4., 0., 4., 8.):
            architecture.box(x,2,5.9,.35,17,.16,graphite)
            light.box(x,2,5.88,.24,16,.022,rgb('dfedf2'))
        # A machined rim catches the light along the edge of the revolving platform.
        rings = ((3.75,-.135),(3.84,-.06),(3.84,.015),(3.75,.075))
        def vertex(i, radius, height):
            angle = math.tau*i/128
            return radius*math.cos(angle),radius*math.sin(angle),height
        for i in range(128):
            for j,(low,high) in enumerate(zip(rings,rings[1:])):
                architecture.face([vertex(i,*low),vertex(i+1,*low),vertex(i+1,*high),vertex(i,*high)],
                                  (steel,rgb('63a7ab'),steel)[j])
            architecture.face([(0,0,.075),vertex(i, *rings[-1]),vertex(i+1,*rings[-1])],rgb('424954'))
        # Analytic pools of light on the floor, turntable and back wall.
        surfaces = architecture.attach(self.root)
        surfaces.set_shader(Shader.make(Shader.SL_GLSL, """#version 130
            uniform mat4 p3d_ModelViewProjectionMatrix;
            in vec4 p3d_Vertex, p3d_Color;
            out vec3 pos, tint;
            void main(){
                pos=p3d_Vertex.xyz; tint=p3d_Color.rgb;
                gl_Position=p3d_ModelViewProjectionMatrix*p3d_Vertex;
            }""", """#version 130
            in vec3 pos,tint;
            out vec4 color;
            void main(){
                float nearLamp=exp(-.07*dot(pos.xy-vec2(2,-2),pos.xy-vec2(2,-2)));
                float high=exp(-.08*pow(pos.z-3.,2.));
                float wall=high*(.5+.5*cos(pos.x*1.43));
                float contact=1.-.61*exp(-1.1*pos.x*pos.x-.47*pos.y*pos.y);
                float grain=fract(sin(dot(floor(pos.xy*150.),vec2(12.989,78.233)))*4375.54);
                vec3 fill=mix(vec3(.38,.48,.59),vec3(1.32,1.32,1.27),nearLamp);
                fill+=vec3(.18,.23,.29)*wall;
                color=vec4(tint*fill*(.965+.035*grain)*contact,1.);
            }"""))
        light.attach(self.root).set_light_off()
        self.display = self.root.attach_new_node('turntable')
        self.display.set_z(.075)
        self.body = None
        self.color = None
        self.angle = 0.
        card = CardMaker('tyre contact')
        card.set_frame(-1.48,1.48,-2.95,2.95)
        shadow = self.display.attach_new_node(card.generate())
        shadow.set_p(-90)
        shadow.set_z(.006)
        shadow.set_texture(soft_texture())
        shadow.set_color(0,0,0,.88)
        shadow.set_transparency(TransparencyAttrib.M_alpha)
        shadow.set_depth_write(False)
        shadow.set_light_off()
        self.root.hide()

    def set_paint(self, color):
        if self.color == color:
            return
        if self.body is not None:
            self.body.remove_node()
        self.body = build_car(self.display, color)
        coat(self.body, True)
        self.color = color

    def rotate(self):
        self.angle = (self.angle + 45.) % 360.

    def frame(self, app, now, home):
        self.root.show()
        self.display.set_h(self.angle - 130 + 12*math.sin(now*.12))
        app.camera.set_pos(self.root,4.6,-7.4,1.72)
        # Offset the composition towards the clear side of the home navigation.
        aim = Point3(-1.60 if home else -.2, -.75, .83)
        app.camera.look_at(self.root, aim)
        app.camLens.set_fov(54 if home else 60)
        app.sun.set_pos(self.root,0,0,1)
