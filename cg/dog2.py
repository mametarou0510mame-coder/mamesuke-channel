# まめすけ 全身3DCG v2（Blender 4.2 / Cycles CPU）
# 一体メッシュ + 骨組み(アーマチュア) + 毛(パーティクルヘア) + 表情(まぶた・口・舌) + 全身アニメーション
# 使い方: blender -b -P cg/dog2.py -- <chunk> <nchunks>     設定は cg/job2.json
import bpy, sys, json, math, os, time, random
from mathutils import Vector, Matrix, Euler, Quaternion
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:]
CHUNK, NCH = int(argv[0]), int(argv[1])
JOB = json.load(open("cg/job2.json"))
FPS = 24
Q = JOB.get("quality", 1.0)            # hair count multiplier (tests use < 1)

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.fps = FPS
random.seed(3)


def sstep(a, b, x):
    if a == b: return 1.0 if x >= b else 0.0
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def activate(o):
    bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active = o


# =====================================================================================
# materials
# =====================================================================================
def P(name, color, rough=0.5, metal=0.0, emit=None, strength=0.0, coat=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if coat and "Coat Weight" in b.inputs:
        b.inputs["Coat Weight"].default_value = coat; b.inputs["Coat Roughness"].default_value = 0.03
    if emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
        b.inputs["Emission Strength"].default_value = strength
    return m


def skin_mat():
    """skin under the fur: takes the painted coat colour, slightly darker"""
    m = bpy.data.materials.new("skin"); m.use_nodes = True; nt = m.node_tree
    b = nt.nodes["Principled BSDF"]; b.inputs["Roughness"].default_value = 0.9
    a = nt.nodes.new("ShaderNodeAttribute"); a.attribute_name = "Col"
    mx = nt.nodes.new("ShaderNodeMixRGB"); mx.blend_type = 'MULTIPLY'; mx.inputs[0].default_value = 1.0
    mx.inputs[2].default_value = (0.75, 0.72, 0.70, 1)
    nt.links.new(a.outputs["Color"], mx.inputs[1]); nt.links.new(mx.outputs[0], b.inputs["Base Color"])
    return m


def hair_mat():
    m = bpy.data.materials.new("fur"); m.use_nodes = True; nt = m.node_tree
    nt.nodes.remove(nt.nodes["Principled BSDF"])
    h = nt.nodes.new("ShaderNodeBsdfHairPrincipled")
    try: h.parametrization = 'COLOR'
    except Exception: pass
    h.inputs["Roughness"].default_value = 0.42
    if "Radial Roughness" in h.inputs: h.inputs["Radial Roughness"].default_value = 0.65
    if "Random Roughness" in h.inputs: h.inputs["Random Roughness"].default_value = 0.3
    if "Random Color" in h.inputs: h.inputs["Random Color"].default_value = 0.22
    a = nt.nodes.new("ShaderNodeAttribute"); a.attribute_name = "Col"
    # darker at the root, lighter toward the tip: gives the coat visible depth
    hi = nt.nodes.new("ShaderNodeHairInfo")
    ramp = nt.nodes.new("ShaderNodeMapRange"); ramp.inputs[1].default_value = 0.0; ramp.inputs[2].default_value = 0.7
    ramp.inputs[3].default_value = 0.80; ramp.inputs[4].default_value = 1.0
    nt.links.new(hi.outputs["Intercept"], ramp.inputs[0])
    mx = nt.nodes.new("ShaderNodeMixRGB"); mx.blend_type = 'MULTIPLY'; mx.inputs[0].default_value = 1.0
    nt.links.new(a.outputs["Color"], mx.inputs[1]); nt.links.new(ramp.outputs[0], mx.inputs[2])
    nt.links.new(mx.outputs[0], h.inputs["Color"])
    nt.links.new(h.outputs[0], nt.nodes["Material Output"].inputs["Surface"])
    return m


M_SKIN, M_FUR = skin_mat(), hair_mat()
M_EYE = P("eye", (0.012, 0.007, 0.004), 0.04, coat=1.0)
M_NOSE = P("nose", (0.014, 0.012, 0.012), 0.42, coat=0.15)
M_LID = P("lid", (0.085, 0.052, 0.034), 0.95)
M_MOUTH = P("mouth", (0.16, 0.03, 0.04), 0.55)
M_TONGUE = P("tongue", (0.90, 0.38, 0.44), 0.35, coat=0.3)
M_TIE = P("tie", (0.62, 0.02, 0.05), 0.5)
M_PAD = P("pad", (0.05, 0.035, 0.035), 0.6)

def lin(c): return tuple((v / 255.0) ** 2.2 for v in c)


# palette measured from the photos (sRGB) -> linear
def lift(c): return tuple(v ** 0.88 for v in c)


WHITE = lin((246, 242, 234)); APRI = lift(lin((232, 214, 190))); TAN = lift(lin((206, 168, 124))); BROWN = lift(lin((140, 96, 64))); RIM = (0.05, 0.03, 0.025)
# real front photo of まめすけ (looking straight at the camera): used for the face colours
_img = bpy.data.images.load(os.path.abspath("cg/tex_face.jpg")); FW, FH = _img.size
_px = np.array(_img.pixels[:], dtype=np.float32).reshape(FH, FW, 4)[::-1, :, :3]
KB = 6
FSM = _px[:FH // KB * KB, :FW // KB * KB].reshape(FH // KB, KB, FW // KB, KB, 3).mean((1, 3))
PXU = 0.27 / 310.0                                  # model units per photo pixel (eye distance 310 px = 0.27)


def photo(p):
    u = 670 + p.x / PXU; v = 242 - (p.z - 1.425) / PXU
    if not (0 <= u < FW - KB and 0 <= v < FH - KB): return None
    c = FSM[int(v / KB), int(u / KB)]
    lum = sum(float(x) for x in c) / 3
    c = [lum + (float(x) - lum) * 0.85 for x in c]                 # a little less saturated
    if lum < 0.40:                                                # nose / lips / shadows in the photo: never feed black to the fur
        k = min(1.0, (0.40 - lum) / 0.30); c = [c[i] * (1 - k) + (0.66, 0.53, 0.42)[i] * k for i in range(3)]
    return tuple(min(1.0, max(0.0, x) ** 1.7) for x in c)        # sRGB -> a slightly lifted linear colour (hair BSDF darkens)

# =====================================================================================
# body mesh: ellipsoids + tapered limbs, fused by voxel remesh
# =====================================================================================
H = Vector((0, -0.05, 1.40))                       # head centre
EYE = [Vector((0.135, -0.302, 1.425)), Vector((-0.135, -0.302, 1.425))]
EYE_R = 0.060
NOSE = Vector((0, -0.440, 1.340))
MOUTH = Vector((0, -0.36, 1.232))                  # opening under the muzzle
parts = []


def ell(c, s, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1, location=c, rotation=rot)
    o = bpy.context.active_object; o.scale = s; parts.append(o); return o


def limb(p0, p1, r0, r1, n=6):
    p0, p1 = Vector(p0), Vector(p1)
    for i in range(n):
        t = i / (n - 1); r = r0 + (r1 - r0) * t
        ell(p0.lerp(p1, t), (r, r, r))


TAILP = [(0, 0.17, 0.50), (0, 0.33, 0.60), (0, 0.42, 0.78), (0, 0.37, 0.95)]
ell((0, 0.02, 0.50), (0.265, 0.235, 0.22))                    # hips
ell((0, 0.00, 0.69), (0.255, 0.23, 0.23))                    # belly
ell((0, -0.01, 0.90), (0.235, 0.205, 0.21))                   # chest
limb((0, -0.01, 1.02), (0, -0.03, 1.17), 0.15, 0.145, 4)      # neck
ell(H, (0.345, 0.315, 0.29))                                 # skull
ell((0, -0.30, 1.31), (0.20, 0.13, 0.11))                 # muzzle
ell((0.085, -0.36, 1.285), (0.095, 0.075, 0.075)); ell((-0.085, -0.36, 1.285), (0.095, 0.075, 0.075))   # whisker pads
ell((0.15, -0.25, 1.30), (0.13, 0.11, 0.12)); ell((-0.15, -0.25, 1.30), (0.13, 0.11, 0.12))   # cheeks
for sx in (1, -1):
    ell((0.35 * sx, -0.03, 1.28), (0.075, 0.13, 0.22), rot=(0, -0.13 * sx, 0))               # ear
    limb((0.20 * sx, -0.02, 0.98), (0.32 * sx, -0.04, 0.80), 0.095, 0.085)                     # upper arm
    limb((0.32 * sx, -0.04, 0.80), (0.38 * sx, -0.07, 0.62), 0.085, 0.076)                     # forearm
    ell((0.395 * sx, -0.09, 0.565), (0.08, 0.09, 0.07))                                     # paw
    limb((0.14 * sx, 0.02, 0.44), (0.16 * sx, -0.04, 0.26), 0.15, 0.10)                      # thigh
    limb((0.16 * sx, -0.04, 0.26), (0.155 * sx, 0.02, 0.10), 0.095, 0.078)                      # shin
    ell((0.15 * sx, -0.06, 0.058), (0.082, 0.135, 0.056))                                      # foot
for a, b in zip(TAILP[:-1], TAILP[1:]): limb(a, b, 0.062, 0.058, 5)

bpy.ops.object.select_all(action='DESELECT')
for o in parts: o.select_set(True)
bpy.context.view_layer.objects.active = parts[0]
bpy.ops.object.join()
body = bpy.context.active_object; body.name = "body"
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
rm = body.modifiers.new("remesh", 'REMESH'); rm.mode = 'VOXEL'; rm.voxel_size = 0.016; rm.adaptivity = 0.0
bpy.ops.object.modifier_apply(modifier="remesh")
sm = body.modifiers.new("smooth", 'SMOOTH'); sm.factor = 0.8; sm.iterations = 10
bpy.ops.object.modifier_apply(modifier="smooth")
bpy.ops.object.shade_smooth()
body.data.materials.append(M_SKIN); body.data.materials.append(M_FUR)
me = body.data
print("BODY verts", len(me.vertices), flush=True)


# ---- region functions (rest pose) ----
def seg_dist(p, a, b):
    a, b = Vector(a), Vector(b); ab = b - a; t = max(0, min(1, (p - a).dot(ab) / ab.length_squared))
    return (p - (a + ab * t)).length


def ear_w(p):
    return sstep(0.265, 0.305, abs(p.x)) * sstep(1.50, 1.42, p.z) * (1.0 if 0.95 < p.z else 0.0) * (1.0 if p.z > 1.06 or abs(p.x) > 0.3 else 0.0)


def tail_w(p):
    if p.y < 0.19: return 0.0
    d = min(seg_dist(p, a, b) for a, b in zip(TAILP[:-1], TAILP[1:]))
    return sstep(0.11, 0.08, d) * sstep(0.19, 0.24, p.y)


def face_excl(p):
    """0 inside the eye / nose / mouth openings, 1 elsewhere"""
    w = 1.0
    for c, r in ((EYE[0], 0.050), (EYE[1], 0.050), (NOSE, 0.046), (MOUTH, 0.062)):
        d = (p - c).length; w = min(w, sstep(r, r * 1.3, d))
    return w


def is_head(p):
    return p.z > 1.14


def head_parts(p):
    """(top, side, stache) hair classes on the head, each 0..1"""
    if not is_head(p): return 0.0, 0.0, 0.0
    top = sstep(1.50, 1.57, p.z) * sstep(-0.30, -0.22, p.y)
    side = (1 - top) * max(sstep(0.185, 0.24, abs(p.x)) * sstep(-0.345, -0.30, p.y), ear_w(p))
    st = (1 - side) * sstep(-0.25, -0.31, p.y) * sstep(1.345, 1.315, p.z) * sstep(1.19, 1.22, p.z)
    return top, side, st


def coat_color(p, n):
    if is_head(p):
        ax = abs(p.x)
        blaze = sstep(0.13, 0.05, ax) * sstep(0.22, -0.05, p.y)       # white stripe over the forehead and crown
        t = 1 - blaze
        dark = sstep(1.36, 1.22, p.z) * sstep(0.25, 0.33, ax) * 0.45   # darker lower ear tips
        c = tuple(WHITE[i] * (1 - t) + TAN[i] * t for i in range(3))
        c = tuple(c[i] * (1 - dark) + BROWN[i] * dark for i in range(3))
        ph = photo(p)
        if ph:
            w = sstep(0.10, 0.45, -n.y) * sstep(0.41, 0.35, ax) * sstep(1.15, 1.19, p.z) * sstep(1.68, 1.62, p.z)
            c = tuple(c[i] * (1 - w) + ph[i] * w for i in range(3))
            mz = 0.55 * sstep(-0.27, -0.33, p.y) * sstep(1.37, 1.33, p.z)
            c = tuple(c[i] * (1 - mz) + WHITE[i] * 0.92 * mz for i in range(3))
        for ec in EYE:                                                # dark rims around the eyes
            k = sstep(0.072, 0.050, (p - ec).length); c = tuple(c[i] * (1 - k) + RIM[i] * k for i in range(3))
        return c
    if tail_w(p) > 0.3: return WHITE
    # body: creamy white, light apricot over the back and rump
    back = sstep(0.0, 0.14, p.y) * sstep(0.30, 0.45, p.z) * sstep(1.10, 0.98, p.z)
    return tuple(WHITE[i] * (1 - 0.8 * back) + APRI[i] * 0.8 * back for i in range(3))


def coat_len(p):
    if is_head(p):
        near_eye = min((p - EYE[0]).length, (p - EYE[1]).length)
        bridge = sstep(0.12, 0.05, abs(p.x)) * sstep(-0.22, -0.30, p.y) * sstep(1.36, 1.42, p.z) * sstep(1.52, 1.46, p.z)
        l = 0.75 * (1 - bridge) + 0.28 * bridge
        l *= 0.25 + 0.75 * sstep(0.05, 0.13, near_eye)
        l = max(l, 0.9 * sstep(-0.05, 0.10, p.y), 0.95 * sstep(1.52, 1.60, p.z))   # back and top of the head: fuller
        return l
    if p.z < 0.13: return 0.55                                        # feet
    paw = min((p - Vector((0.395, -0.09, 0.565))).length, (p - Vector((-0.395, -0.09, 0.565))).length)
    if paw < 0.11: return 0.55
    chest = sstep(-0.05, -0.15, p.y) * sstep(0.80, 0.92, p.z) * sstep(1.14, 1.04, p.z)
    return 0.70 + 0.3 * chest


GN = ["d_coat", "d_tail", "len"] + [a + b for a in ("d_top", "d_side", "d_st") for b in ("L", "R")]
VG = {n: body.vertex_groups.new(name=n) for n in GN}
vcol = me.vertex_colors.new(name="Col")
colors = {}
for v in me.vertices:
    p = v.co; t, f = tail_w(p), face_excl(p)
    top, side, st = head_parts(p)
    wl = sstep(-0.025, 0.025, p.x)
    VG["d_tail"].add([v.index], t, 'REPLACE')
    VG["d_coat"].add([v.index], max(0.0, (1 - side) * (1 - st) * (1 - sstep(0.3, 0.7, t)) * f), 'REPLACE')
    for nm, w in (("d_top", top), ("d_side", side), ("d_st", st * f)):
        VG[nm + "L"].add([v.index], w * wl, 'REPLACE'); VG[nm + "R"].add([v.index], w * (1 - wl), 'REPLACE')
    VG["len"].add([v.index], min(1.0, coat_len(p)), 'REPLACE')
    colors[v.index] = coat_color(p, v.normal)
for poly in me.polygons:
    for li in poly.loop_indices:
        vcol.data[li].color = (*colors[me.loops[li].vertex_index], 1.0)

# =====================================================================================
# armature
# =====================================================================================
BONES = [  # name, head, tail, parent
    ("root", (0, 0.02, 0.30), (0, 0.02, 0.50), None),
    ("hips", (0, 0.02, 0.50), (0, 0.01, 0.66), "root"),
    ("spine", (0, 0.01, 0.66), (0, 0.0, 0.84), "hips"),
    ("chest", (0, 0.0, 0.84), (0, -0.01, 1.04), "spine"),
    ("neck", (0, -0.01, 1.04), (0, -0.03, 1.17), "chest"),
    ("head", (0, -0.03, 1.17), (0, -0.05, 1.58), "neck"),
    ("tail1", TAILP[0], TAILP[1], "hips"), ("tail2", TAILP[1], TAILP[2], "tail1"), ("tail3", TAILP[2], TAILP[3], "tail2"),
]
for sx, s in ((1, "L"), (-1, "R")):
    BONES += [
        ("ear1." + s, (0.30 * sx, -0.02, 1.47), (0.345 * sx, -0.02, 1.30), "head"),
        ("ear2." + s, (0.345 * sx, -0.02, 1.30), (0.37 * sx, -0.02, 1.10), "ear1." + s),
        ("upperarm." + s, (0.20 * sx, -0.02, 0.98), (0.32 * sx, -0.04, 0.80), "chest"),
        ("forearm." + s, (0.32 * sx, -0.04, 0.80), (0.38 * sx, -0.07, 0.62), "upperarm." + s),
        ("hand." + s, (0.38 * sx, -0.07, 0.62), (0.405 * sx, -0.10, 0.50), "forearm." + s),
        ("thigh." + s, (0.13 * sx, 0.02, 0.46), (0.15 * sx, -0.04, 0.26), "hips"),
        ("shin." + s, (0.15 * sx, -0.04, 0.26), (0.15 * sx, 0.02, 0.10), "thigh." + s),
        ("foot." + s, (0.15 * sx, 0.02, 0.10), (0.15 * sx, -0.16, 0.04), "shin." + s),
    ]
FACE_BONES = [("jaw", (0, -0.17, 1.242), (0, -0.42, 1.215), "head"), ("tongue", (0, -0.24, 1.232), (0, -0.40, 1.227), "jaw")]
for i, s in enumerate(("L", "R")):
    c = EYE[i]
    FACE_BONES += [("lidU." + s, tuple(c), (c.x, c.y - 0.1, c.z), "head"), ("lidD." + s, tuple(c), (c.x, c.y - 0.1, c.z), "head")]

ad = bpy.data.armatures.new("rig"); arm = bpy.data.objects.new("rig", ad); sc.collection.objects.link(arm)
activate(arm); bpy.ops.object.mode_set(mode='EDIT')
for name, h, t, par in BONES + FACE_BONES:
    b = ad.edit_bones.new(name); b.head = h; b.tail = t
    if par: b.parent = ad.edit_bones[par]
bpy.ops.object.mode_set(mode='OBJECT')
for name, *_ in FACE_BONES: ad.bones[name].use_deform = False
ad.bones["root"].use_deform = False

# automatic weights for the body, then make the head rigid and hinge the ears
bpy.ops.object.select_all(action='DESELECT'); body.select_set(True); arm.select_set(True); bpy.context.view_layer.objects.active = arm
bpy.ops.object.parent_set(type='ARMATURE_AUTO')
nw = sum(1 for v in me.vertices if any(g.weight > 0 and body.vertex_groups[g.group].name in ("hips", "chest", "head") for g in v.groups))
print("AUTO-WEIGHTED verts", nw, flush=True)
if nw < 100:
    print("bone heat failed -> envelope weights", flush=True)
    bpy.ops.object.parent_set(type='ARMATURE_ENVELOPE')
for name, *_ in FACE_BONES: ad.bones[name].use_deform = True
deform = [b[0] for b in BONES if b[0] != "root"]
gi = {body.vertex_groups[n].index: n for n in deform if n in body.vertex_groups}
for n in deform:
    if n not in body.vertex_groups: body.vertex_groups.new(name=n)
for v in me.vertices:
    p = v.co; k = sstep(1.10, 1.19, p.z)
    if k <= 0: continue
    for g in v.groups:
        n = gi.get(g.group)
        if n: body.vertex_groups[n].add([v.index], g.weight * (1 - k), 'REPLACE')
    sfx = "L" if p.x > 0 else "R"
    e = ear_w(p) * sstep(1.47, 1.38, p.z)                 # 0 at the ear root, 1 below it
    lower = sstep(1.32, 1.20, p.z)
    body.vertex_groups["head"].add([v.index], k * (1 - e), 'REPLACE')
    body.vertex_groups["ear1." + sfx].add([v.index], k * e * (1 - lower), 'REPLACE')
    body.vertex_groups["ear2." + sfx].add([v.index], k * e * lower, 'REPLACE')


def bind(o, bone):
    """rigid piece that follows one bone through the armature modifier"""
    activate(o); bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    g = o.vertex_groups.new(name=bone); g.add([v.index for v in o.data.vertices], 1.0, 'REPLACE')
    md = o.modifiers.new("arm", 'ARMATURE'); md.object = arm
    o.parent = arm
    return o


def sph(name, loc, scale, mats, rot=(0, 0, 0), seg=40):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=seg, ring_count=seg // 2, radius=1, location=loc, rotation=rot)
    o = bpy.context.active_object; o.name = name; o.scale = scale
    bpy.ops.object.shade_smooth()
    for m in mats: o.data.materials.append(m)
    return o


def hemi(name, loc, r, upper, mat):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=r, location=loc)
    o = bpy.context.active_object; o.name = name
    bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='DESELECT'); bpy.ops.object.mode_set(mode='OBJECT')
    for v in o.data.vertices: v.select = (v.co.z < -0.001) if upper else (v.co.z > 0.001)
    bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.delete(type='VERT'); bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.shade_smooth(); o.data.materials.append(mat)
    return o


# ---- face pieces ----
for i, s in enumerate(("L", "R")):
    bind(sph("eye" + s, EYE[i], (EYE_R,) * 3, [M_EYE]), "head")
    bind(hemi("lidU" + s, EYE[i], EYE_R * 1.04, True, M_LID), "lidU." + s)
    bind(hemi("lidD" + s, EYE[i], EYE_R * 1.04, False, M_LID), "lidD." + s)
bind(sph("nose", NOSE, (0.056, 0.036, 0.042), [M_NOSE]), "head")
for sx in (1, -1): bind(sph("nostril", (0.021 * sx, NOSE.y - 0.029, NOSE.z - 0.011), (0.012, 0.010, 0.010), [P("nostril" + str(sx), (0.002, 0.002, 0.002), 0.9)]), "head")
bind(sph("roof", (0, -0.325, 1.248), (0.115, 0.09, 0.014), [M_MOUTH]), "head")
chin = sph("chin", (0, -0.335, 1.199), (0.118, 0.095, 0.040), [M_SKIN, M_FUR])
cv = chin.data.vertex_colors.new(name="Col")
for d in cv.data: d.color = (*lin((226, 204, 180)), 1)
tg = chin.vertex_groups.new(name="top_excl")
for v in chin.data.vertices: tg.add([v.index], sstep(0.034, 0.022, v.co.z * 0.040), 'REPLACE')
bind(chin, "jaw")
bind(sph("mouth_in", (0, -0.325, 1.237), (0.105, 0.088, 0.012), [M_MOUTH]), "jaw")
bind(sph("tongue", (0, -0.335, 1.249), (0.055, 0.088, 0.014), [M_TONGUE]), "tongue")
# bow tie
for sx in (1, -1):
    bind(sph("bow", (0.085 * sx, -0.245, 1.075), (0.078, 0.022, 0.052), [M_TIE], rot=(0, 0.25 * sx, 0)), "neck")
bind(sph("knot", (0, -0.255, 1.075), (0.03, 0.026, 0.034), [M_TIE]), "neck")


# =====================================================================================
# fur
# =====================================================================================
FURS = []


def fur(o, name, n, length, dens=None, leng=None, align=(0, 0, 0), normal=1.0, child=12, rad=0.0020, clump=0.25,
        rough=0.035, rough2=0.02, curl=0.0, seed=1):
    md = o.modifiers.new(name, "PARTICLE_SYSTEM"); ps = md.particle_system; s = ps.settings
    s.type = 'HAIR'; s.count = max(50, int(n * Q)); s.hair_length = length
    s.normal_factor = normal; s.object_align_factor = align
    s.child_type = 'INTERPOLATED'; s.rendered_child_count = child
    for k_ in ('child_percent', 'child_nbr'):
        if hasattr(s, k_): setattr(s, k_, child)
    s.clump_factor = clump; s.clump_shape = -0.2
    s.roughness_1 = rough; s.roughness_1_size = 0.35; s.roughness_2 = rough2; s.roughness_endpoint = 0.04
    if curl:
        s.kink = 'CURL'; s.kink_amplitude = curl; s.kink_frequency = 3.0; s.kink_shape = 0.4
    s.hair_step = 5; s.render_step = 4; s.display_step = 3
    s.length_random = 0.3
    s.root_radius = 1.0; s.tip_radius = 0.12; s.radius_scale = rad
    s.material = 2; ps.seed = seed; s.use_modifier_stack = False
    if dens: ps.vertex_group_density = dens
    if leng: ps.vertex_group_length = leng
    o.show_instancer_for_render = True
    FURS.append((o, name, length))
    return ps


fur(body, "coat", 22000, 0.12, "d_coat", "len", align=(0, 0, -0.45), normal=0.9, child=16, clump=0.6, curl=0.014, rough=0.03, seed=1)
for sx, sd in ((1, "L"), (-1, "R")):
    fur(body, "top" + sd, 2600, 0.20, "d_top" + sd, None, align=(0.42 * sx, 0.0, -1.0), normal=0.30, child=16, clump=0.5, rough=0.03, seed=10 + sx)
    fur(body, "side" + sd, 4200, 0.26, "d_side" + sd, None, align=(0.30 * sx, 0.0, -1.2), normal=0.35, child=16, clump=0.55, rough=0.04, curl=0.004, seed=20 + sx)
    fur(body, "st" + sd, 1100, 0.135, "d_st" + sd, None, align=(0.75 * sx, -0.25, -0.65), normal=0.45, child=14, clump=0.55, rough=0.03, seed=30 + sx)
fur(body, "tail", 2400, 0.30, "d_tail", None, align=(0, -0.25, 0.25), normal=1.0, child=16, clump=0.35, rough=0.06, curl=0.008, seed=3)
fur(chin, "chinfur", 1100, 0.085, "top_excl", None, align=(0, -0.2, -0.9), normal=0.5, child=12, clump=0.5, seed=5)

def hair_max(o, name):
    ev_ = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    L = [(p_.hair_keys[-1].co - p_.hair_keys[0].co).length for p_ in ev_.particle_systems[name].particles[:400] if len(p_.hair_keys) > 1]
    return max(L) if L else 0.0


for o_, name_, target_ in FURS:                       # hair_length alone is not reliable: scale the launch velocity to the target
    st_ = o_.particle_systems[name_].settings
    for _ in range(2):
        m_ = hair_max(o_, name_)
        if m_ <= 0: break
        k_ = target_ / m_
        st_.normal_factor *= k_; st_.object_align_factor = [a_ * k_ for a_ in st_.object_align_factor]
    print("HAIRCAL", name_, "target", target_, "got", round(hair_max(o_, name_), 4), flush=True)

# =====================================================================================
# set, lights, camera
# =====================================================================================
def box(name, loc, scale, mat):
    bpy.ops.mesh.primitive_cube_add(size=2, location=loc)
    o = bpy.context.active_object; o.name = name; o.scale = scale; o.data.materials.append(mat); return o


box("floor", (0, 0, -0.01), (14, 14, 0.01), P("floor", (0.035, 0.05, 0.10), 0.22, 0.0))
box("wall", (0, 5.5, 3.0), (14, 0.05, 4), P("wall", (0.012, 0.022, 0.06), 0.7))
for i in range(9):                                            # soft, out-of-focus studio panels
    x = -4.4 + i * 1.1
    c = random.choice([(0.06, 0.28, 0.95), (0.12, 0.48, 1.0), (0.30, 0.60, 1.0)])
    box(f"scr{i}", (x, 5.35, 1.1 + 1.6 * random.random()), (0.42, 0.02, 0.35 + 0.5 * random.random()),
        P(f"scr{i}", (0, 0, 0), 0.5, 0, c, 0.5 + 0.9 * random.random()))
box("band", (0, 5.3, 0.25), (9, 0.02, 0.02), P("band", (0, 0, 0), 0.5, 0, (0.4, 0.7, 1.0), 5))

w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (0.06, 0.06, 0.07, 1)
w.node_tree.nodes["Background"].inputs[1].default_value = 1.0


def empty(name, loc):
    e = bpy.data.objects.new(name, None); sc.collection.objects.link(e); e.location = loc; return e


target = empty("target", (0, 0, 1.0))


def light(name, loc, power, size, color=(1, 1, 1)):
    d = bpy.data.lights.new(name, 'AREA'); d.energy = power; d.size = size; d.color = color
    o = bpy.data.objects.new(name, d); sc.collection.objects.link(o); o.location = loc
    c = o.constraints.new('TRACK_TO'); c.target = target; c.track_axis = 'TRACK_NEGATIVE_Z'; c.up_axis = 'UP_Y'


light("key", (-2.4, -3.6, 3.2), 520, 3.0, (1.0, 0.94, 0.85))
light("fill", (2.8, -3.0, 1.4), 170, 4.0, (1.0, 0.95, 0.90))
light("rimL", (-2.0, 2.2, 2.6), 300, 1.2, (0.55, 0.75, 1.0))
light("rimR", (2.0, 2.2, 2.8), 300, 1.2, (0.55, 0.75, 1.0))
light("top", (0, 0.3, 4.0), 90, 2.0, (1, 1, 1))

cam_d = bpy.data.cameras.new("cam"); cam = bpy.data.objects.new("cam", cam_d); sc.collection.objects.link(cam)
CAMS = {"back": ((-2.6, 4.6, 1.3), (0, 0, 0.9), 70), "full": ((0, -5.6, 1.00), (0, 0, 0.88), 70), "face": ((0.2, -2.6, 1.40), (0, -0.1, 1.34), 85),
        "side": ((3.2, -3.6, 1.1), (0, 0, 0.9), 70), "bust": ((0, -3.6, 1.25), (0, 0, 1.18), 80)}
cpos, ctgt, lens = CAMS[JOB.get("cam", "full")]
cam.location = cpos; cam_d.lens = lens
ct = empty("camt", ctgt)
c = cam.constraints.new('TRACK_TO'); c.target = ct; c.track_axis = 'TRACK_NEGATIVE_Z'; c.up_axis = 'UP_Y'
cam_d.dof.use_dof = True; cam_d.dof.focus_object = empty("focus", (0, -0.3, 1.38)); cam_d.dof.aperture_fstop = 2.8
sc.camera = cam

# =====================================================================================
# animation (forward kinematics evaluated here, written as pose-bone quaternions)
# =====================================================================================
ALLB = BONES + FACE_BONES
PARENT = {b[0]: b[3] for b in ALLB}
ORDER = [b[0] for b in ALLB]
MREST = {b.name: b.matrix_local.to_3x3() for b in ad.bones}
RDIR = {b[0]: (Vector(b[2]) - Vector(b[1])).normalized() for b in ALLB}
for pb in arm.pose.bones: pb.rotation_mode = 'QUATERNION'
I3 = Matrix.Identity(3)
HEAD_S = JOB.get("head_scale", 0.86)


def apply_pose(spec, root_loc, tongue_out, frame):
    """spec: bone -> ('rot', (rx,ry,rz) degrees, in the parent's posed frame)
                     ('aim', dir)              world direction
                     ('aim_in', bone, dir)     direction given in another bone's posed frame"""
    A = {}
    for b in ORDER:
        Ap = A[PARENT[b]] if PARENT[b] else I3
        s = spec.get(b)
        if s is None: Rw = I3
        elif s[0] == 'rot': Rw = Euler([math.radians(a) for a in s[1]], 'XYZ').to_matrix()
        else:
            d = Vector(s[1]).normalized() if s[0] == 'aim' else (A[s[1]] @ Vector(s[2]).normalized())
            Rw = RDIR[b].rotation_difference(Ap.inverted() @ d).to_matrix()
            if len(s) > (2 if s[0] == 'aim' else 3):                   # optional extra twist about the bone
                tw = s[-1]; Rw = Rw @ Matrix.Rotation(math.radians(tw), 3, RDIR[b])
        A[b] = Ap @ Rw
        pb = arm.pose.bones[b]
        pb.rotation_quaternion = (MREST[b].inverted() @ Rw @ MREST[b]).to_quaternion()
        pb.keyframe_insert("rotation_quaternion", frame=frame)
    ph_ = arm.pose.bones["head"]; ph_.scale = (HEAD_S,) * 3; ph_.keyframe_insert("scale", frame=frame)
    pr = arm.pose.bones["root"]; pr.location = MREST["root"].inverted() @ Vector(root_loc); pr.keyframe_insert("location", frame=frame)
    pt = arm.pose.bones["tongue"]; pt.location = MREST["tongue"].inverted() @ (Vector((0, -0.07, -0.012)) * tongue_out)
    pt.keyframe_insert("location", frame=frame)


def K(t, keys):
    """smooth-step interpolation through (time, value) keys"""
    if t <= keys[0][0]: return keys[0][1]
    for (t0, v0), (t1, v1) in zip(keys[:-1], keys[1:]):
        if t <= t1: return v0 + (v1 - v0) * sstep(t0, t1, t)
    return keys[-1][1]


def lerp3(a, b, k): return tuple(a[i] * (1 - k) + b[i] * k for i in range(3))


DUR = JOB.get("dur", 6.6); N = int(DUR * FPS)
BLINKS = [0.55, 2.55, 4.3]
WINK_T = 5.75
TAU = 2 * math.pi


def blink_amt(t, times, d=0.22):
    a = 0.0
    for b in times:
        x = (t - b) / d
        if 0 <= x <= 1: a = max(a, math.sin(math.pi * x) ** 0.6)
    return a


# pass 1: body channels (needed first so the ears can react to the head motion)
ch = []
for f in range(N + 1):
    t = f / FPS
    bow = K(t, [(0, 0), (0.9, 0), (1.45, 1), (1.95, 1), (2.6, 0)])
    happy = K(t, [(0, 0.03), (2.5, 0.03), (2.95, 1), (DUR, 1)])
    wave = K(t, [(0, 0), (2.7, 0), (3.2, 1), (4.9, 1), (5.4, 0)])
    dance = K(t, [(0, 0), (3.0, 0), (3.5, 1), (5.9, 1), (6.4, 0.25)])
    roll = K(t, [(0, 0), (2.6, 0), (3.1, 11), (4.9, 11), (5.4, -12), (DUR, -12)]) + 2.0 * math.sin(t * 1.7)
    sway = math.sin(TAU * 1.1 * t) * dance
    bounce = (0.5 - 0.5 * math.cos(TAU * 2.2 * t)) * dance
    pitch = 8 * bow - 5 * happy * (1 - bow) + 1.5 * math.sin(t * 1.3)
    ch.append(dict(t=t, bow=bow, happy=happy, wave=wave, dance=dance, roll=roll, sway=sway, bounce=bounce, pitch=pitch,
                   total_pitch=(16 + 18 + 6) * bow + pitch, total_roll=roll + 9 * sway))

# ear springs (pitch & roll), driven by the head's angular acceleration
ear = []; xp = xr = vp = vr = 0.0; W0, ZETA, dt = 14.0, 0.28, 1.0 / FPS
for f in range(N + 1):
    a = ch[max(1, min(N - 1, f))]; p0, p1, p2 = ch[max(0, f - 1)], ch[f], ch[min(N, f + 1)]
    accp = (p2["total_pitch"] - 2 * p1["total_pitch"] + p0["total_pitch"]) / dt ** 2
    accr = (p2["total_roll"] - 2 * p1["total_roll"] + p0["total_roll"]) / dt ** 2
    for _ in range(4):
        h = dt / 4
        vp += (-W0 ** 2 * xp - 2 * ZETA * W0 * vp - 0.9 * accp) * h; xp += vp * h
        vr += (-W0 ** 2 * xr - 2 * ZETA * W0 * vr - 0.9 * accr) * h; xr += vr * h
    ear.append((max(-35, min(35, xp)), max(-30, min(30, xr))))

for f in range(N + 1):
    c = ch[f]; t = c["t"]; bow, happy, wave, dance, sway, bounce = c["bow"], c["happy"], c["wave"], c["dance"], c["sway"], c["bounce"]
    S = {}
    S["hips"] = ('rot', (0, 3.0 * sway, 0))
    S["spine"] = ('rot', (16 * bow, 6 * sway, 4 * sway))
    S["chest"] = ('rot', (18 * bow, 4 * sway, 0))
    S["neck"] = ('rot', (6 * bow, 0, 0))
    S["head"] = ('rot', (c["pitch"], c["roll"], 5 * math.sin(t * 0.9) * (1 - bow)))
    # legs: knees bend with the bounce; the root drops so the feet stay planted
    a = 13 * bounce + 6 * bow
    for s in ("L", "R"):
        sgn = 1 if s == "L" else -1
        S["thigh." + s] = ('rot', (-a - 3.0 * sway * sgn, -3.0 * sway, 0))
        S["shin." + s] = ('rot', (2 * a, 0, 0)); S["foot." + s] = ('rot', (-a, 0, 0))
    drop = 0.36 * (1 - math.cos(math.radians(a))) * 1.6
    root = (0.035 * sway, -0.02 * bow, -drop + 0.004 * math.sin(TAU * 0.35 * t))
    # arms: relaxed "begging" pose, bow = paws to the knees, wave = left arm up and waving
    for s in ("L", "R"):
        sx = 1 if s == "L" else -1
        up = (0.20 * sx, -0.30, -0.93); fo = (0.02 * sx, -0.86, -0.50); ha = (0.0, -0.45, -0.90)
        pump = 0.18 * math.sin(TAU * 2.2 * t + (0 if s == "L" else math.pi)) * dance
        up = lerp3(up, (0.30 * sx, -0.45, -0.84), dance); fo = lerp3(fo, (-0.12 * sx, -0.80, 0.35 + pump), dance)
        up = lerp3(up, (0.16 * sx, -0.20, -0.96), bow); fo = lerp3(fo, (0.0, -0.35, -0.94), bow)
        if s == "L":
            wv = math.sin(TAU * 2.4 * t)
            up = lerp3(up, (0.78, -0.22, 0.58), wave); fo = lerp3(fo, (0.30 + 0.42 * wv, -0.18, 0.92), wave)
            ha = lerp3(ha, (0.15 + 0.5 * wv, -0.2, 0.95), wave)
        S["upperarm." + s] = ('aim_in', 'chest', up); S["forearm." + s] = ('aim_in', 'chest', fo); S["hand." + s] = ('aim_in', 'chest', ha)
    # ears hang with gravity when the head pitches, plus the spring wobble
    ep, er = ear[f]
    for s in ("L", "R"):
        sx = 1 if s == "L" else -1
        S["ear1." + s] = ('rot', (-0.55 * c["total_pitch"] + ep * 0.6, -0.5 * c["total_roll"] + er * 0.6 + 4 * sx * dance * bounce, 0))
        S["ear2." + s] = ('rot', (-0.25 * c["total_pitch"] + ep * 0.9, er * 0.9, 0))
    # tail
    wag = math.sin(TAU * 4.2 * t) * (8 + 26 * happy)
    S["tail1"] = ('rot', (0, 0, wag * 0.5)); S["tail2"] = ('rot', (0, wag * 0.3, wag * 0.6)); S["tail3"] = ('rot', (0, 0, wag * 0.6))
    # face
    pant = (0.5 + 0.5 * math.sin(TAU * 3.3 * t)) * happy
    S["jaw"] = ('rot', (30 * happy * (0.8 + 0.2 * pant), 0, 0))
    bl = blink_amt(t, BLINKS); wink = blink_amt(t, [WINK_T], 0.5)
    squint = 0.22 * sstep(0.5, 1.0, happy)
    for s in ("L", "R"):
        close = max(bl, wink if s == "R" else 0.0)
        S["lidU." + s] = ('rot', (-66 + 158 * close + 26 * squint, 0, 0))
        S["lidD." + s] = ('rot', (62 - 70 * squint - 40 * close, 0, 0))
    apply_pose(S, root, sstep(0.5, 1.0, happy) * (0.8 + 0.2 * pant), f)
sc.frame_start, sc.frame_end = 0, N
print("FRAMES", N, flush=True)
sc.frame_set(0)
dg = bpy.context.evaluated_depsgraph_get(); ev = body.evaluated_get(dg)
bb = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
print("BBOX", [round(min(v[i] for v in bb), 2) for i in range(3)], [round(max(v[i] for v in bb), 2) for i in range(3)], "scale", tuple(body.scale), "arm", tuple(arm.scale), flush=True)
for ps_ in ev.particle_systems:
    L = []
    for p_ in ps_.particles[:200]:
        if len(p_.hair_keys) > 1: L.append((p_.hair_keys[-1].co - p_.hair_keys[0].co).length)
    print("HAIRLEN", ps_.name, len(ps_.particles), "max", round(max(L), 4) if L else None, "avg", round(sum(L) / len(L), 4) if L else None, flush=True)

# =====================================================================================
# render
# =====================================================================================
try:
    sc.view_settings.view_transform = 'Filmic'; sc.view_settings.look = 'Medium High Contrast'
except Exception as e:
    print("view transform:", e)
sc.view_settings.exposure = JOB.get("exposure", 0.0)
sc.render.engine = 'CYCLES'; sc.cycles.device = 'CPU'
sc.cycles.samples = JOB.get("samples", 64); sc.cycles.use_adaptive_sampling = True; sc.cycles.adaptive_threshold = 0.03
sc.cycles.use_denoising = True
sc.cycles.max_bounces = 6; sc.cycles.transparent_max_bounces = 8
try: sc.cycles_curves.shape = 'RIBBONS'; sc.cycles_curves.subdivisions = 2
except Exception as e: print("curves:", e)
sc.render.resolution_x, sc.render.resolution_y = JOB.get("res", [720, 1280]); sc.render.resolution_percentage = 100
sc.render.use_motion_blur = bool(JOB.get("mblur", False))
os.makedirs("cg/out", exist_ok=True)
if JOB.get("save_blend") and CHUNK == 0:
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath("cg/out/mamesuke_model.blend"), compress=True)
    print("SAVED blend", os.path.getsize("cg/out/mamesuke_model.blend"), flush=True)
if JOB["frames"] == "all":
    per = math.ceil((N + 1) / NCH); f0, f1 = CHUNK * per, min(N, (CHUNK + 1) * per - 1)
    if f0 <= N:
        sc.frame_start, sc.frame_end = f0, f1
        sc.render.image_settings.file_format = 'FFMPEG'
        sc.render.ffmpeg.format = 'MPEG4'; sc.render.ffmpeg.codec = 'H264'
        sc.render.ffmpeg.constant_rate_factor = 'PERC_LOSSLESS'; sc.render.ffmpeg.gopsize = 1
        sc.render.filepath = os.path.abspath(f"cg/out/seg_{CHUNK:02d}_")
        t0 = time.time(); bpy.ops.render.render(animation=True)
        print("RENDERED", f0, f1, round(time.time() - t0, 1), "s", flush=True)
    if CHUNK == 0: json.dump({"n": N, "fps": FPS, "total": DUR}, open("cg/out/meta.json", "w"))
else:
    sc.render.image_settings.file_format = 'JPEG'; sc.render.image_settings.quality = 92
    for i, shot in enumerate(JOB["frames"]):
        f, cn = (shot, JOB.get("cam", "full")) if isinstance(shot, int) else shot[:2]
        nofur = (not isinstance(shot, int)) and len(shot) > 2
        for o_ in (body, chin):
            for md_ in o_.modifiers:
                if md_.type == 'PARTICLE_SYSTEM': md_.show_render = not nofur
        if i % NCH != CHUNK or f > N: continue
        cam.location, ct.location, cam_d.lens = CAMS[cn][0], CAMS[cn][1], CAMS[cn][2]
        t0 = time.time(); sc.frame_set(f); sc.render.filepath = os.path.abspath(f"cg/out/f_{f:04d}_{cn}{'_nofur' if nofur else ''}.jpg")
        bpy.ops.render.render(write_still=True)
        print("STILL", f, round(time.time() - t0, 1), "s", flush=True)
