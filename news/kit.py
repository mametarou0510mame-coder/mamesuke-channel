"""まめすけNEWS 標準フォーマットの組み立てキット（実写風キャスター＋モニター差し込み＋口パク合わせ）。
回ごとの内容は news/eps/<ep>.py に書く（台本・写真・動画・構成）。

python3 news/kit.py <ep> v            → 縦 1080x1920
python3 news/kit.py <ep> h            → 横 1920x1080
python3 news/kit.py <ep> v 3.0 12.5   → その秒の静止画を scratchpad/<WORK>/ に出す

キャスター素材: scratchpad/real/{b,d}.mp4   声: voices/<VOICE>/*.wav と *.json（音素タイミング）"""
import os, sys, subprocess, json, importlib.util
import numpy as np, cv2
from PIL import Image
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, f"{ROOT}/vlog")
from engine import telop, label_box, font, wav_dur, mix, loudnorm, read_wav, SCR
import sound as S

_spec = importlib.util.spec_from_file_location("ep", f"{ROOT}/news/eps/{sys.argv[1]}.py"); EP = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(EP)
MODE = sys.argv[2] if len(sys.argv) > 2 else 'v'
W, H = (1080, 1920) if MODE == 'v' else (1920, 1080)
VW, VH, VY = (1080, 1080, 250) if MODE == 'v' else (1920, 1080, 0)      # video window
FPS = 24
REAL, WORK, OUT = f"{SCR}/real", f"{SCR}/{EP.WORK}", "/home/claude/out"
VO = f"{ROOT}/voices/{EP.VOICE}"
NAVY, RED, GOLD = (16, 28, 70), (212, 24, 44), (255, 205, 40)


def load(p):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', p, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '1280x720', '-r', str(FPS), '-'], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 720, 1280, 3)


def load_clip(p, ss, t, speed=1.0):
    """home video → frames at 24fps, longest side 1280 (rotation applied), optionally sped up"""
    pr = subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:stream_side_data=rotation',
                                  '-of', 'json', p]); st = json.loads(pr)['streams'][0]
    w, h = st['width'], st['height']
    rot = next((int(d_['rotation']) for d_ in st.get('side_data_list', []) if 'rotation' in d_), 0)
    if abs(rot) in (90, 270): w, h = h, w
    sc = 1280 / max(w, h); ow, oh = int(w * sc) // 2 * 2, int(h * sc) // 2 * 2
    vf = (f"setpts=PTS/{speed}," if speed != 1.0 else "") + f"fps={FPS},scale={ow}:{oh}"
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(ss), '-t', str(t), '-i', p, '-vf', vf, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, oh, ow, 3)


D = load(f"{REAL}/d.mp4"); B = load(f"{REAL}/b.mp4")
CLIPS = {k: load_clip(f"{WORK}/{v[0]}", *v[1:]) for k, v in EP.CLIPS.items()}
PH = {k: np.array(Image.open(f"{WORK}/{v}").convert('RGB')) for k, v in EP.PHOTOS.items()}

# ---------------------------------------------------------------- script and timeline
ROWS = EP.ROWS                                   # (id, 見出し, 字幕。| は改行してよい位置)
SR = 48000
WAV = {r[0]: read_wav(f"{VO}/{r[0]}.wav", SR) for r in ROWS}
DUR = {k: len(v) / SR for k, v in WAV.items()}


def pauses(rid, min_gap=0.22):
    """(start, end) of the silent gaps inside a line"""
    x = WAV[rid]; hop = SR // 100; e = np.array([np.sqrt((x[i:i + hop] ** 2).mean()) for i in range(0, len(x) - hop, hop)])
    sil = e < 0.02 * e.max(); out = []; i = 0
    while i < len(sil):
        if sil[i]:
            j = i
            while j < len(sil) and sil[j]: j += 1
            if i > 10 and j < len(sil) - 10 and (j - i) / 100 >= min_gap: out.append((i / 100, j / 100))
            i = j
        else: i += 1
    return out


INTRO, GAP, SIDE = 1.2, 0.35, 2.3
BOW0, BOW1 = 341, 472
EV = []          # (t0, t1, kind, arg, row id)    kind: intro talk talkz side photo clip bow
VT = {}          # row id → voice start time


class TL:
    """timeline builder handed to the episode: say() starts a line's voice at the current time, seg() adds a picture"""
    t = 0.0; GAP = GAP; SIDE = SIDE; DUR = DUR; pauses = staticmethod(pauses)

    def say(self, rid): VT[rid] = self.t
    def seg(self, kind, dur, arg=None, rid=None): EV.append((self.t, self.t + dur, kind, arg, rid)); self.t += dur
    def intro(self): self.seg('intro', INTRO)
    def bow(self, rid): self.seg('bow', (BOW1 - BOW0 + 1) / FPS, None, rid)


_tl = TL(); EP.build(_tl); t = _tl.t
TOTAL = t + 0.4; NF = int(TOTAL * FPS)
EVF = [next((k for k, e in enumerate(EV) if e[0] <= i / FPS < e[1]), len(EV) - 1) for i in range(NF)]     # event index per frame

# ---------------------------------------------------------------- lip sync (talk frames)
# 頭・目・耳は元の映像を順番に再生し、口とあごだけを「声に合う口の形のコマ」から貼り替える。
#   1) 各コマの鼻と両目を追跡 → 貼り替えるときに位置・大きさ・傾きを合わせる
#   2) 各コマの口の開きを測る
#   3) 音素タイミングから「開き具合の目標カーブ」を作る
#   4) 目標に合い、かつ口の形が前のコマからなめらかにつながるコマ列を選ぶ（飛ぶときは似た口の形へだけ）
S0, S1 = 96, 340                                   # steady part of the talking clip
NS = S1 - S0 + 1
_ref = 150


def track(tb, sb):
    """follow a small template (y0, y1, x0, x1 in frame _ref) through the steady part; returns sub-pixel centres"""
    tpl = cv2.cvtColor(D[_ref][tb[0]:tb[1], tb[2]:tb[3]], cv2.COLOR_RGB2GRAY); out = np.zeros((NS, 2), np.float32); sc = np.zeros(NS)
    for i in range(S0, S1 + 1):
        g = cv2.cvtColor(D[i][sb[0]:sb[1], sb[2]:sb[3]], cv2.COLOR_RGB2GRAY); r = cv2.matchTemplate(g, tpl, cv2.TM_CCOEFF_NORMED)
        _, mxv, _, (mx, my) = cv2.minMaxLoc(r); fx = fy = 0.0
        if 0 < mx < r.shape[1] - 1: d_ = r[my, mx - 1] - 2 * r[my, mx] + r[my, mx + 1]; fx = 0.5 * (r[my, mx - 1] - r[my, mx + 1]) / d_ if d_ else 0.0
        if 0 < my < r.shape[0] - 1: d_ = r[my - 1, mx] - 2 * r[my, mx] + r[my + 1, mx]; fy = 0.5 * (r[my - 1, mx] - r[my + 1, mx]) / d_ if d_ else 0.0
        out[i - S0] = (sb[2] + mx + fx + tpl.shape[1] / 2, sb[0] + my + fy + tpl.shape[0] / 2); sc[i - S0] = mxv
    return out, sc


NOSE, _ = track((270, 335, 585, 670), (200, 420, 500, 760))
EYEL, _sl = track((228, 284, 518, 588), (160, 350, 440, 670))
EYER, _sr = track((234, 292, 676, 746), (160, 360, 600, 820))
_v = EYER - EYEL; _len = np.hypot(_v[:, 0], _v[:, 1]); _ang = np.arctan2(_v[:, 1], _v[:, 0])
_ok = (_sl > 0.6) & (_sr > 0.6)                                    # blinks spoil the eye match: bridge them
_len = np.interp(np.arange(NS), np.where(_ok)[0], _len[_ok]); _ang = np.interp(np.arange(NS), np.where(_ok)[0], _ang[_ok])
_k = np.exp(-0.5 * (np.arange(-6, 7) / 2.5) ** 2); _k /= _k.sum()
HSCALE = np.convolve(np.pad(_len, 6, 'edge'), _k, 'valid') / _len[_ref - S0]; HANG = np.convolve(np.pad(_ang, 6, 'edge'), _k, 'valid')
print(f"head: nose x {NOSE[:, 0].min():.0f}-{NOSE[:, 0].max():.0f} y {NOSE[:, 1].min():.0f}-{NOSE[:, 1].max():.0f}  scale {HSCALE.min():.3f}-{HSCALE.max():.3f}"
      f"  tilt {np.degrees(HANG.min()):.1f}..{np.degrees(HANG.max()):.1f} deg  eyes ok {_ok.mean():.0%}", flush=True)


def align(m, b):
    """2x3 matrix that carries the face of steady-frame m onto the face of steady-frame b (pivot = nose)"""
    r = HSCALE[b] / HSCALE[m]; a = HANG[b] - HANG[m]; c, s_ = r * np.cos(a), r * np.sin(a)
    nm, nb = NOSE[m], NOSE[b]
    return np.float32([[c, -s_, nb[0] - c * nm[0] + s_ * nm[1]], [s_, c, nb[1] - s_ * nm[0] - c * nm[1]]])


# mouth opening per frame (dark gap + pink tongue under the nose) and a small picture of each mouth
_op = []; _mp = []
for i in range(S0, S1 + 1):
    nx, ny = NOSE[i - S0].astype(int); r = D[i][ny + 22:ny + 150, nx - 90:nx + 90].astype(int); R, G, Bc = r[..., 0], r[..., 1], r[..., 2]
    _op.append(((R + G + Bc) < 110).sum() + 2.5 * ((R > 150) & (R - G > 45) & (R - Bc > 20) & (G < 170)).sum())
    _mp.append(cv2.resize(cv2.cvtColor(D[i][ny + 15:ny + 155, nx - 95:nx + 95], cv2.COLOR_RGB2GRAY), (38, 28)).astype(np.float32).ravel())
_op = np.array(_op, float); OPEN = np.clip((_op - np.percentile(_op, 5)) / (np.percentile(_op, 95) - np.percentile(_op, 5)), 0, 1)
_mp = np.array(_mp); MOUTHD = np.abs(_mp[:, None, :] - _mp[None, :, :]).mean(2); MOUTHD /= np.median(np.diag(MOUTHD, 1)) + 1e-6    # 1 = one natural step
# head pose signature: eyes + nose area, aligned on the nose (two frames with a similar signature can swap mouths cleanly)
def _sig(i):
    nx, ny = NOSE[i - S0]; M = np.float32([[1, 0, 130 - nx], [0, 1, 150 - ny]])
    return cv2.resize(cv2.cvtColor(cv2.warpAffine(D[i], M, (260, 190)), cv2.COLOR_RGB2GRAY), (52, 38)).astype(np.float32).ravel()
_sg = np.array([_sig(i) for i in range(S0, S1 + 1)])
POSE = np.abs(_sg[:, None, :] - _sg[None, :, :]).mean(2); POSE /= np.median(POSE) + 1e-6          # 0 = same pose, ~1 = typical difference
_ii = np.arange(NS); _adj = np.abs(_ii[:, None] - _ii[None, :]) <= 1
_dd = np.abs(_ii[:, None] - _ii[None, :])
TRANS = np.where(_dd == 1, 0.0, np.where(_dd == 0, 0.06, np.where(_dd == 2, 0.03, 0.10 + 0.12 * MOUTHD)))
# ↑ 隣のコマへ進む/戻るのは自由。同じコマで止まるのは少し損（口が固まらないように）。飛ぶなら口の形が似たコマへだけ。
TRANS_OLD = np.where(_adj, 0.0, 0.12) + 0.6 * np.abs(OPEN[:, None] - OPEN[None, :])

# target mouth opening from the VOICEVOX phoneme timings: あ=大きく開く … ん・っ・間=閉じる
VOW = {'a': 1.0, 'o': 0.78, 'e': 0.62, 'i': 0.36, 'u': 0.30, 'N': 0.05, 'cl': 0.0}
_sub = 8; _acc = np.zeros(NF * _sub)
for rid in VT:
    q = json.load(open(f"{VO}/{rid}.json")); sp = q.get('speedScale', 1.0); tcur = VT[rid] + q.get('prePhonemeLength', 0.1) / sp
    segs = []
    for ap in q['accent_phrases']:
        for m in ap['moras']:
            v = m['vowel']; o = VOW.get(v, 0.14 if v in 'AIUEO' else 0.3)          # capital = devoiced vowel (barely opens)
            cl = m.get('consonant_length') or 0.0
            if cl: segs.append((cl / sp, 0.0 if m['consonant'] in ('m', 'b', 'p', 'my', 'by', 'py') else 0.45 * o))
            segs.append((m['vowel_length'] / sp, o))
        if ap.get('pause_mora'): segs.append((ap['pause_mora']['vowel_length'] / sp, 0.0))
    for d_, o in segs:
        _acc[int(tcur * FPS * _sub):int((tcur + d_) * FPS * _sub)] = o; tcur += d_
_k2 = np.exp(-0.5 * (np.arange(-3 * _sub, 3 * _sub + 1) / (1.1 * _sub)) ** 2); _k2 /= _k2.sum()      # jaw inertia: about 1 frame of smoothing
_acc = np.convolve(_acc, _k2, 'same'); _acc = np.roll(_acc, -int(0.8 * _sub))                            # and the mouth leads the sound slightly
ENV = _acc.reshape(NF, _sub).mean(1); ENV = np.clip(ENV / (np.percentile(ENV[ENV > 0.05], 92) + 1e-9), 0, 1)


POSE_W = 0.4          # 位置・大きさ・傾きを合わせて貼るので、頭の向きの制限はゆるくてよい


def viterbi(target, base, trans=None):
    """mouth frame for every output frame: opening matches the voice, head pose matches the head frame being shown"""
    trans = TRANS if trans is None else trans
    n = len(target); data = 8.0 * (OPEN[None, :] - target[:, None]) ** 2 + POSE_W * POSE[base - S0]
    cost = data[0].copy(); back = np.zeros((n, NS), int)
    for k in range(1, n):
        m = cost[:, None] + trans
        if target[k] < 0.08: m[_ii, _ii] -= 0.06                    # 声がない間は、同じコマで静かに止まっていてよい
        back[k] = m.argmin(0); cost = m.min(0) + data[k]
    sidx = int(cost.argmin()); path = [sidx]
    for k in range(n - 1, 0, -1): sidx = back[k][sidx]; path.append(sidx)
    return np.array(path[::-1])


def pingpong(k, n):
    m = k % (2 * (n - 1)); return m if m < n else 2 * (n - 1) - m


BASEF = np.zeros(NF, int); MOUTHF = np.zeros(NF, int)      # head frame (plays naturally) and mouth frame (follows the voice)
runs = []; i = 0
while i < NF:
    if EV[EVF[i]][2] in ('talk', 'talkz'):
        j = i
        while j < NF and EV[EVF[j]][2] in ('talk', 'talkz'): j += 1
        runs.append((i, j)); i = j
    else: i += 1
for n_, (i, j) in enumerate(runs):
    n = j - i
    if n_ == 0: base = S0 + np.array([pingpong(k, NS) for k in range(n)])                        # continues straight out of the push-in
    elif n_ == len(runs) - 1: base = S1 - np.array([pingpong(k, NS) for k in range(n)])[::-1]    # ends where the bow begins
    else: base = 150 + np.array([pingpong(k, NS - 60) for k in range(n)])
    p = viterbi(ENV[i:j], base); BASEF[i:j] = base; MOUTHF[i:j] = S0 + p
    po = viterbi(ENV[i:j], base, TRANS_OLD)
    st = lambda q: (float(np.abs(OPEN[q] - ENV[i:j]).mean()), float(MOUTHD[q[:-1], q[1:]].mean()), int((np.abs(np.diff(q)) > 1).sum()))
    a, b_ = st(p), st(po)
    print(f"talk {i / FPS:.1f}-{j / FPS:.1f}s  open-voice err {a[0]:.2f} (old {b_[0]:.2f})  mouth change/frame {a[1]:.2f} (old {b_[1]:.2f}, natural 1.00)"
          f"  jumps {a[2]} (old {b_[2]}) of {n}", flush=True)

_yy, _xx = np.mgrid[0:720, 0:1280].astype(np.float32)
_tf_cache = {}


def talk_frame(i):
    if i in _tf_cache: return _tf_cache[i]
    b, m = BASEF[i], MOUTHF[i]
    src = cv2.warpAffine(D[m], align(m - S0, b - S0), (1280, 720), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    prev_talk = i > 0 and EV[EVF[i - 1]][2] in ('talk', 'talkz')
    if prev_talk and abs(int(MOUTHF[i]) - int(MOUTHF[i - 1])) > 1:                      # a jump: cross-fade through it
        pm = MOUTHF[i - 1]
        src = 0.5 * src + 0.5 * cv2.warpAffine(D[pm], align(pm - S0, b - S0), (1280, 720), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    nb = NOSE[b - S0]; sc_ = HSCALE[b - S0]; an = HANG[b - S0] - HANG[_ref - S0]; ca, sa = np.cos(an), np.sin(an)
    cx, cy = nb[0] + sc_ * (-2 * ca - 92 * sa), nb[1] + sc_ * (-2 * sa + 92 * ca)       # feathered mask around mouth + chin: follows the nose, the tilt and the size of the head
    u = ((_xx - cx) * ca + (_yy - cy) * sa) / (112.0 * sc_); w_ = (-(_xx - cx) * sa + (_yy - cy) * ca) / (74.0 * sc_)
    r = np.sqrt(u * u + w_ * w_)
    a = np.clip((1.0 - r) / 0.42, 0, 1); a = (a * a * (3 - 2 * a))[..., None]
    out = (D[b] * (1 - a) + src * a).astype(np.uint8)
    _tf_cache.clear(); _tf_cache[i] = out
    return out


# ---------------------------------------------------------------- monitor tracking (side shot)
SIDE0, SIDE1 = 97, 143
QUAD0 = np.float32([[632, 51], [1204, 3], [1207, 360], [648, 360]])         # screen corners in frame SIDE0 (TL, TR, BR, BL)
_orb = cv2.ORB_create(3000); _mask = np.zeros((720, 1280), np.uint8); _mask[0:400, 600:1270] = 255
_g0 = cv2.cvtColor(B[SIDE0], cv2.COLOR_RGB2GRAY); _k0, _d0 = _orb.detectAndCompute(_g0, _mask)
QUADS = {SIDE0: QUAD0}; _Hprev = np.eye(3)
for k in range(SIDE0 + 1, SIDE1 + 1):
    g = cv2.cvtColor(B[k], cv2.COLOR_RGB2GRAY); kk, dd = _orb.detectAndCompute(g, None); Hm = None
    if dd is not None and len(kk) > 20:
        mt = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(_d0, dd)
        if len(mt) >= 12:
            src = np.float32([_k0[m.queryIdx].pt for m in mt]); dst = np.float32([kk[m.trainIdx].pt for m in mt])
            Hm, inl = cv2.findHomography(src, dst, cv2.RANSAC, 2.0)
            if Hm is not None and inl.sum() < 10: Hm = None
    if Hm is None: Hm = _Hprev
    _Hprev = Hm; QUADS[k] = cv2.perspectiveTransform(QUAD0[None], Hm)[0]
print("monitor quad last", QUADS[SIDE1].round(1).tolist(), flush=True)
_mk, (_mx, _my, _mw, _mh) = EP.MON; MON = cv2.resize(PH[_mk][_my:_my + _mh, _mx:_mx + _mw], (1600, 900), interpolation=cv2.INTER_AREA)   # what the monitor shows


def smooth(x): x = min(1.0, max(0.0, x)); return x * x * (3 - 2 * x)


def sharpen(im, a=0.35):
    return cv2.addWeighted(im, 1 + a, cv2.GaussianBlur(im, (0, 0), 1.2), -a, 0)


def view(f, x0, y0, w, h):
    M = np.float32([[VW / w, 0, -x0 * VW / w], [0, VH / h, -y0 * VH / h]])
    return cv2.warpAffine(f, M, (VW, VH), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)


def anchor(idx, z=1.0, cx=0.51, cy=0.5, img=None):
    h = 720 / z; w = h * VW / VH
    if w > 1280: w = 1280; h = w * VH / VW
    x0 = min(max(cx * 1280 - w / 2, 0), 1280 - w); y0 = min(max(cy * 720 - h / 2, 0), 720 - h)
    return sharpen(view(D[idx] if img is None else img, x0, y0, w, h))


def side(k, prog):
    """side shot with the photo on the monitor; prog 0→1 zooms from the room into the screen"""
    fi = min(SIDE1, SIDE0 + k); f = B[fi]; q = QUADS[fi]; asp = VW / VH
    r0 = (330.0, 0.0, 720.0 * asp, 720.0) if asp <= 1.01 else (0.0, 0.0, 1280.0, 720.0)
    cxq, cyq = q[:, 0].mean(), q[:, 1].mean(); hq = min(q[3, 1] - q[0, 1], q[2, 1] - q[1, 1]) * 0.96; wq = (min(q[1, 0], q[2, 0]) - max(q[0, 0], q[3, 0])) * 0.97
    h1 = min(hq, wq / asp); w1 = h1 * asp; r1 = (cxq - w1 / 2, cyq - h1 / 2 + 6, w1, h1)
    e = smooth(prog); w = r0[2] * (r1[2] / r0[2]) ** e; h = w / asp
    c0 = (r0[0] + r0[2] / 2, r0[1] + r0[3] / 2); c1 = (r1[0] + r1[2] / 2, r1[1] + r1[3] / 2)
    ee = (1 - (r1[2] / r0[2]) ** e) / (1 - r1[2] / r0[2])                     # keeps the target point fixed on screen while zooming
    cx = c0[0] + (c1[0] - c0[0]) * ee; cy = c0[1] + (c1[1] - c0[1]) * ee
    x0, y0 = cx - w / 2, cy - h / 2
    out = view(f, x0, y0, w, h)
    A = np.float64([[VW / w, 0, -x0 * VW / w], [0, VH / h, -y0 * VH / h], [0, 0, 1]])
    Hp = cv2.getPerspectiveTransform(np.float32([[0, 0], [1600, 0], [1600, 900], [0, 900]]), q.astype(np.float32))
    M = A @ Hp
    ph = cv2.warpPerspective(MON, M, (VW, VH), flags=cv2.INTER_AREA if w > 700 else cv2.INTER_LINEAR)
    mk = cv2.warpPerspective(np.full((900, 1600), 255, np.uint8), M, (VW, VH), flags=cv2.INTER_LINEAR).astype(np.float32)[..., None] / 255
    ph = ph.astype(np.float32) * 0.94 + out.astype(np.float32) * 0.06 + 6                                        # a little of the screen's own glow
    return (out * (1 - mk) + ph * mk).clip(0, 255).astype(np.uint8)


# photo framing: (centre x, centre y, visible width fraction at start → end); 'fit' = whole photo over a blurred copy
PV = EP.PV[MODE]
_fitbg = {}


def photo(k, prog):
    im = PH[k]; ih, iw = im.shape[:2]; spec = PV[k]
    if spec == 'fit':
        if k not in _fitbg:
            bg = cv2.resize(im, (VW, int(VW * ih / iw))); y = (bg.shape[0] - VH) // 2
            _fitbg[k] = (cv2.GaussianBlur(bg[y:y + VH], (0, 0), 40) * 0.55).astype(np.uint8)
        AH, AY = (VH, 0) if MODE == 'v' else (782, 4)                                  # 横は見出し帯の上に全体を収める
        out = _fitbg[k].copy(); s = min(AH / ih, VW / iw) * (1.0 + 0.04 * prog); M = np.float32([[s, 0, VW / 2 - iw * s / 2], [0, s, AY + AH / 2 - ih * s / 2]])
        fg = cv2.warpAffine(im, M, (VW, VH), flags=cv2.INTER_AREA); mk = cv2.warpAffine(np.full((ih, iw), 255, np.uint8), M, (VW, VH))[..., None] / 255.0
        return (out * (1 - mk) + fg * mk).astype(np.uint8)
    fx, fy, w0, w1 = spec; wf = w0 + (w1 - w0) * prog; w = iw * wf; h = w * VH / VW
    if h > ih: h = ih; w = h * VW / VH
    x0 = min(max(fx * iw - w / 2, 0), iw - w); y0 = min(max(fy * ih - h / 2, 0), ih - h)
    M = np.float32([[VW / w, 0, -x0 * VW / w], [0, VH / h, -y0 * VH / h]])
    return cv2.warpAffine(im, M, (VW, VH), flags=cv2.INTER_AREA if w > VW else cv2.INTER_CUBIC)


# home videos: the crop follows the dog so he is never cut off.
# keyframes: clip time (s) → (centre x, centre y, visible width as a fraction of the frame, crop aspect w/h)
# the crop is shown whole; where it does not fill the area, a blurred copy fills the rest
CLIPV = EP.CLIPV[MODE]


def clipf(name, k, prog):
    arr, keys = CLIPS[name], CLIPV[name]; f = arr[min(len(arr) - 1, k)]; FH, FW = f.shape[:2]; tk = k / FPS
    ts = [q[0] for q in keys]; cx, cy, wf, asp = (float(np.interp(tk, ts, [q[n] for q in keys])) for n in (1, 2, 3, 4))
    w = FW * wf; h = w / asp
    if h > FH: h = FH; w = h * asp
    x0 = min(max(cx * FW - w / 2, 0), FW - w); y0 = min(max(cy * FH - h / 2, 0), FH - h)
    AW, AH, AY = (VW, VH, 0) if MODE == 'v' else (VW, 782, 4)                              # area to fill (横は見出し帯の上だけ)
    sc = min(AW / w, AH / h); ow, oh = int(round(w * sc)), int(round(h * sc))
    M = np.float32([[sc, 0, -x0 * sc], [0, sc, -y0 * sc]])
    strip = sharpen(cv2.warpAffine(f, M, (ow, oh), flags=cv2.INTER_LANCZOS4 if sc > 1 else cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE), 0.25)
    if MODE == 'v' and ow >= VW - 1 and oh >= VH - 1: return cv2.resize(strip, (VW, VH)) if strip.shape[:2] != (VH, VW) else strip
    bs = max(VW / ow, VH / oh); bg = cv2.resize(strip, (int(ow * bs / 8) + 1, int(oh * bs / 8) + 1)); bg = cv2.GaussianBlur(bg, (0, 0), 5)
    bg = cv2.resize(bg, (int(ow * bs) + 2, int(oh * bs) + 2)); by, bx = (bg.shape[0] - VH) // 2, (bg.shape[1] - VW) // 2
    out = (bg[by:by + VH, bx:bx + VW] * 0.55).astype(np.uint8)
    x, y = (VW - ow) // 2, AY + (AH - oh) // 2; out[y:y + oh, x:x + ow] = strip
    return out


def window(i):
    e = EV[EVF[i]]; t0, t1, kind, arg, rid = e; tt = i / FPS; k = i - int(round(t0 * FPS)); prog = (tt - t0) / max(1e-6, t1 - t0)
    if kind == 'intro': return anchor(S0 - int(round(INTRO * FPS)) + k)                 # the camera is still pushing in
    if kind == 'talk': return anchor(0, img=talk_frame(i))
    if kind == 'talkz': return anchor(0, z=1.14, cy=0.47, img=talk_frame(i))
    if kind == 'bow': return anchor(min(BOW1, BOW0 + k))
    if kind == 'side': return side(k, (tt - t0 - 0.75) / (t1 - t0 - 0.75))
    if kind == 'photo': return photo(arg[0], prog)
    if kind == 'clip': return clipf(arg, k, prog)


def window_x(i):
    """window with short dissolves at the picture changes inside the VTR part"""
    out = window(i); e = EV[EVF[i]]; tt = i / FPS
    if e[2] in ('photo', 'clip') and EVF[i] > 0 and EV[EVF[i] - 1][2] in ('photo', 'clip', 'side') and tt - e[0] < 0.25:
        pe = EVF[i] - 1; j = int(round(EV[pe][1] * FPS)) - 1                             # last frame of the previous picture
        a = (tt - e[0]) / 0.25; out = cv2.addWeighted(out, a, window(j), 1 - a, 0)
    return out


# ---------------------------------------------------------------- overlays
def put(dst, rgba, x, y, alpha=1.0):
    h, w = rgba.shape[:2]; x, y = int(x), int(y)
    x0, y0 = max(x, 0), max(y, 0); x1, y1 = min(x + w, dst.shape[1]), min(y + h, dst.shape[0])
    if x1 <= x0 or y1 <= y0: return
    s = rgba[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32); a = s[..., 3:4] / 255 * alpha
    dst[y0:y1, x0:x1] = (dst[y0:y1, x0:x1] * (1 - a) + s[..., :3] * a).astype(np.uint8)


def bar(w, h, color, alpha=235):
    return np.dstack([np.full((h, w, 3), color, np.uint8), np.full((h, w), alpha, np.uint8)])


def fit(text, size, maxw, **kw):
    while True:
        im = telop(text, size, **kw)
        if im.shape[1] <= maxw or size <= 30: return im
        size -= 3


def wrap(text, size, maxw):
    fnt = font(size, False); wd = lambda t_: fnt.getbbox(t_)[2] if t_ else 0
    parts = text.split('|'); best = None
    for n in range(1, len(parts) + 1):                       # fewest lines that fit; among those, the most even split
        import itertools
        for cuts in itertools.combinations(range(1, len(parts)), n - 1):
            ls = [''.join(parts[a_:b_]) for a_, b_ in zip((0,) + cuts, cuts + (len(parts),))]
            ws = [wd(l) for l in ls]
            if max(ws) <= maxw and (best is None or max(ws) - min(ws) < best[0]): best = (max(ws) - min(ws), ls)
        if best: break
    lines = best[1] if best else parts
    return telop('\n'.join(l for l in lines if l), size, fill=(255, 255, 255), inner=((25, 25, 35), 9), outer=None, shadow=0.7, black=False)


LOGO = label_box('まめすけNEWS', 64 if MODE == 'v' else 52, bg=RED, padx=30, pady=12)
NOTE = telop(EP.NOTE, 30, fill=(255, 255, 255), inner=((20, 20, 30), 5), outer=None, black=False)
CRED = telop('VOICEVOX:ずんだもん', 28, fill=(255, 255, 255), inner=((20, 20, 30), 5), outer=None, black=False)
SOKU = label_box('速報', 58 if MODE == 'v' else 50, bg=GOLD, fg=(30, 20, 0), padx=26, pady=10)
VTR = label_box(EP.TAG, 40, bg=(20, 20, 30), fg=(255, 255, 255), padx=20, pady=8)
REC = telop(EP.SRC, 34, fill=(255, 255, 255), inner=((20, 20, 30), 6), outer=None, black=False)
HEAD = {r[0]: r[1] for r in ROWS}; HEADS, CAPS = {}, {}
for rid, head, cap in ROWS:
    hw = (W - 80) if MODE == 'v' else 1500
    HEADS[rid] = fit(head.replace('速報　', ''), 64 if MODE == 'v' else 60, hw - (SOKU.shape[1] + 30 if head.startswith('速報') else 0),
                     fill=(255, 255, 255), inner=(NAVY, 0), outer=None, shadow=0)
    CAPS[rid] = wrap(cap, 52, W - 110 if MODE == 'v' else 1650)
if MODE == 'v':
    BG = np.zeros((H, W, 3), np.uint8); g = np.linspace(0, 1, H)[:, None, None]; BG[:] = (np.array(NAVY) * (1 - 0.45 * g)).astype(np.uint8)
    for k in range(-H, W, 70): cv2.line(BG, (k, 0), (k + H, H), (24, 40, 92), 14, cv2.LINE_AA)


def cap_row(tt):
    """which line's subtitle is on screen"""
    for rid in VT:
        if VT[rid] <= tt < VT[rid] + DUR[rid] + 0.25: return rid
    return None


def frame(i):
    tt = i / FPS; e = EV[EVF[i]]; kind, rid = e[2], e[4]; win = window_x(i)
    if kind in ('photo', 'clip'):
        yv = 30 if MODE == 'v' else 135
        put(win, VTR, 30 if MODE == 'v' else 50, yv); put(win, REC, VW - REC.shape[1] - (30 if MODE == 'v' else 40), yv + 4)
    if MODE == 'v':
        out = BG.copy(); out[VY:VY + VH] = win
        cv2.rectangle(out, (0, VY - 6), (W, VY), GOLD, -1); cv2.rectangle(out, (0, VY + VH), (W, VY + VH + 6), GOLD, -1)
        put(out, LOGO, 40, 110); put(out, NOTE, W - NOTE.shape[1] - 36, 140)
        hy, hh, cy0, ch = VY + VH + 26, 118, VY + VH + 26 + 135, 230
        put(out, bar(W, hh, RED, 255), 0, hy)
    else:
        out = win; put(out, LOGO, 50, 40); put(out, NOTE, W - NOTE.shape[1] - 40, 46)
        hy, hh, cy0, ch = 790, 92, 890, 180
        if rid: put(out, bar(W, H - hy - hh, (8, 12, 30), 150), 0, hy + hh); put(out, bar(1620, hh, RED, 240), 0, hy)
    if rid:
        x = 40 if MODE == 'v' else 50; head = HEAD[rid]
        first = min(ev[0] for ev in EV if ev[4] == rid and HEAD[ev[4]] == head)
        prev_same = any(HEAD[ev[4]] == head for ev in EV if ev[4] and ev[1] <= first + 1e-6 and ev[4] != rid)
        a = 1.0 if prev_same else min(1.0, (tt - first) / 0.18)
        if head.startswith('速報'): put(out, SOKU, x, hy + (hh - SOKU.shape[0]) // 2); x += SOKU.shape[1] + 24
        hd = HEADS[rid]; put(out, hd, x - 8, hy + (hh - hd.shape[0]) // 2, a)
    cr = cap_row(tt)
    if cr: c = CAPS[cr]; put(out, c, (W - c.shape[1]) // 2, cy0 + (ch - c.shape[0]) // 2)
    put(out, CRED, W - CRED.shape[1] - (36 if MODE == 'v' else 40), 1745 if MODE == 'v' else 92)
    if tt < 0.3: out = (out * (tt / 0.3)).astype(np.uint8)
    if tt > TOTAL - 0.6: out = (out * max(0.0, (TOTAL - tt) / 0.6)).astype(np.uint8)
    return out


if __name__ == '__main__':
    if len(sys.argv) > 3:
        for s in sys.argv[3:]:
            Image.fromarray(frame(min(NF - 1, int(float(s) * FPS)))).save(f"{WORK}/prev_{MODE}_{s}.jpg", quality=88)
        print("events", [(round(e[0], 2), e[2], e[3], e[4]) for e in EV], round(TOTAL, 1)); sys.exit()
    silent = f"{WORK}/silent_{MODE}.mp4"
    p = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
                          '-c:v', 'libx264', '-crf', '17', '-preset', 'medium', '-pix_fmt', 'yuv420p', silent], stdin=subprocess.PIPE)
    for i in range(NF): p.stdin.write(frame(i).tobytes())
    p.stdin.close(); p.wait()
    bars = int(TOTAL / (4 * 60 / 112)) + 1
    track, _ = S.bgm([('intro', 1), ('tense', 4), ('main', max(2, bars - 13)), ('calm', 8)])
    side_t = next(e[0] for e in EV if e[2] == 'side')
    ses = [(S.se_don(), 0.05, 0.7), (S.se_kira(), 0.25, 0.4), (S.se_whoosh(), side_t + 0.7, 0.6), (S.se_kira(), side_t + SIDE - 0.15, 0.35)]
    prev = None
    for e in EV:
        if e[4] and prev is not None and HEAD[e[4]] != prev and e[2] != 'side': ses.append((S.se_pon(), e[0] - 0.05, 0.3))
        if e[4]: prev = HEAD[e[4]]
    ses.append((S.se_chime(), next(e[0] for e in EV if e[2] == 'bow') + 0.6, 0.4))
    mixp = mix(TOTAL, [(f"{VO}/{rid}.wav", VT[rid]) for rid in VT], ses, track, bgm_gain=0.28, duck=0.40, out=f"{WORK}/mix_{MODE}.wav")
    loudnorm(mixp, f"{WORK}/mixn_{MODE}.wav")
    name = f"まめすけNEWS_{EP.TITLE}_" + ("縦" if MODE == 'v' else "横") + ".mp4"
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', silent, '-i', f"{WORK}/mixn_{MODE}.wav", '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                    '-shortest', '-movflags', '+faststart', f"{OUT}/{name}"], check=True)
    print(f"{OUT}/{name}", round(TOTAL, 1))
