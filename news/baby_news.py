"""まめすけNEWS「赤ちゃん時代の映像が流出」— 実写風キャスター映像＋モニター差し込み＋口パク合わせ。
python3 news/baby_news.py v   → 縦 1080x1920      python3 news/baby_news.py h → 横 1920x1080
python3 news/baby_news.py v 3.0 12.5 ...  → その秒の静止画を scratchpad/baby/ に出す

素材: scratchpad/real/{b,d}.mp4（キャスター）, scratchpad/baby/{p1..p8.jpg, v1.mov, v3.mp4}, voices/baby/*.wav
口パク: 話す映像の各コマの「口の開き」を測り、声の強さに一番合うコマを、動きが飛ばない範囲で選んで並べる。"""
import os, sys, subprocess
import numpy as np, cv2
from PIL import Image
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, f"{ROOT}/vlog")
from engine import telop, label_box, font, wav_dur, mix, loudnorm, read_wav, SCR
import sound as S

MODE = sys.argv[1] if len(sys.argv) > 1 else 'v'
W, H = (1080, 1920) if MODE == 'v' else (1920, 1080)
VW, VH, VY = (1080, 1080, 250) if MODE == 'v' else (1920, 1080, 0)      # video window
FPS = 24
REAL, BABY, OUT = f"{SCR}/real", f"{SCR}/baby", "/home/claude/out"
VO = f"{ROOT}/voices/baby"
NAVY, RED, GOLD = (16, 28, 70), (212, 24, 44), (255, 205, 40)


def load(p, pre=()):
    raw = subprocess.run(['ffmpeg', '-v', 'error', *pre, '-i', p, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '1280x720', '-r', str(FPS), '-'],
                         capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 720, 1280, 3)


def load_filt(p, ss, t, vf):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(ss), '-t', str(t), '-i', p, '-vf', vf, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                         capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 720, 1280, 3)


D = load(f"{REAL}/d.mp4"); B = load(f"{REAL}/b.mp4")
FLOP = load_filt(f"{BABY}/v1.mov", 5.3, 5.4, f"fps={FPS},scale=1280:720")                    # ごろん → あごをぺたん
NERU = load_filt(f"{BABY}/v3.mp4", 4.0, 19.5, f"setpts=PTS/3,fps={FPS},scale=1280:720")      # 3倍速: 伏せ → ごろん → 寝落ち
PH = {k: np.array(Image.open(f"{BABY}/p{k}.jpg").convert('RGB')) for k in (1, 2, 3, 4, 5, 8)}

# ---------------------------------------------------------------- script
# id, 見出し, 字幕（| は改行してよい位置）
ROWS = [
    ("B01", "速報　キャスターの赤ちゃん映像が流出", "速報です。|ぼく、まめすけの、|赤ちゃん時代の映像が、|流出しました。"),
    ("B02", "速報　キャスターの赤ちゃん映像が流出", "……こちらです。"),
    ("B03", "これが 赤ちゃん時代のまめすけ", "赤ちゃんのころの、ぼくです。|まんまるです。|……我ながら、|かわいいですね。"),
    ("B04", "特技は 床に「ぺたん」", "このころから、|床にぺたん、とするのが|得意でした。"),
    ("B05", "おなかを見せて なでなで要求", "おなかを見せて、|なでなでを要求する姿も、|撮られていました。"),
    ("B06", "警戒心 ゼロ", "警戒心は、ゼロです。"),
    ("B07", "遊びの途中で 電池切れ", "遊んでいる途中で、|電池が切れたように、|寝落ちする様子も。"),
    ("B08", "飼い主に ちゅ～る3本を請求へ", "以上、流出映像でした。|……撮影した飼い主には、|ちゅ～る3本を請求します。"),
    ("B09", "以上 まめすけNEWSでした", "まめすけニュースでした。"),
]
SR = 48000
WAV = {r[0]: read_wav(f"{VO}/{r[0]}.wav", SR) for r in ROWS}
DUR = {k: len(v) / SR for k, v in WAV.items()}


def pauses(x, min_gap=0.22):
    """(start, end) of the silent gaps inside a line"""
    hop = SR // 100; e = np.array([np.sqrt((x[i:i + hop] ** 2).mean()) for i in range(0, len(x) - hop, hop)])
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
EV = []          # (t0, t1, kind, arg, row id)    kind: intro talk talkz side photo clip bow
VT = {}          # row id → voice start time
t = 0.0; EV.append((0.0, INTRO, 'intro', None, None)); t = INTRO
for rid in ("B01", "B02"):
    VT[rid] = t; EV.append((t, t + DUR[rid] + (GAP if rid == "B01" else 0.12), 'talk', None, rid)); t = EV[-1][1]
EV.append((t, t + SIDE, 'side', None, "B03")); t += SIDE
# B03: 写真2枚 → 最後のひとこと（「我ながら…」）でキャスターに戻る
VT["B03"] = t; pz = pauses(WAV["B03"]); print("B03 pauses", pz, DUR["B03"])
c1 = (pz[1][0] + pz[1][1]) / 2 if len(pz) >= 3 else DUR["B03"] * 0.4          # 「ぼくです。」のあと
c2 = pz[2][1] - 0.10 if len(pz) >= 3 else DUR["B03"] * 0.62                    # 「まんまるです。」のあと
EV.append((t, t + c1, 'photo', (2, 'a'), "B03")); EV.append((t + c1, t + c2, 'photo', (1, 'a'), "B03"))
EV.append((t + c2, t + DUR["B03"] + GAP, 'talkz', None, "B03")); t = EV[-1][1]
VT["B04"] = t; EV.append((t, t + DUR["B04"] + GAP + 0.5, 'clip', 'flop', "B04")); t = EV[-1][1]
VT["B05"] = t; h5 = (DUR["B05"] + GAP) * 0.48
EV.append((t, t + h5, 'photo', (3, 'a'), "B05")); EV.append((t + h5, t + DUR["B05"] + GAP, 'photo', (8, 'a'), "B05")); t = EV[-1][1]
VT["B06"] = t; h6 = (DUR["B06"] + GAP + 0.6) * 0.5
EV.append((t, t + h6, 'photo', (5, 'a'), "B06")); EV.append((t + h6, t + 2 * h6, 'photo', (4, 'a'), "B06")); t = EV[-1][1]
VT["B07"] = t; EV.append((t, t + max(DUR["B07"] + GAP + 0.8, 5.2), 'clip', 'neru', "B07")); t = EV[-1][1]
VT["B08"] = t; EV.append((t, t + DUR["B08"] + GAP, 'talk', None, "B08")); t = EV[-1][1]
VT["B09"] = t; EV.append((t, t + DUR["B09"] + 0.1, 'talk', None, "B09")); t = EV[-1][1]
BOW0, BOW1 = 341, 472
EV.append((t, t + (BOW1 - BOW0 + 1) / FPS, 'bow', None, "B09")); t = EV[-1][1]
TOTAL = t + 0.4; NF = int(TOTAL * FPS)
EVF = [next((k for k, e in enumerate(EV) if e[0] <= i / FPS < e[1]), len(EV) - 1) for i in range(NF)]     # event index per frame

# ---------------------------------------------------------------- lip sync (talk frames)
S0, S1 = 96, 340                                   # steady part of the talking clip
NS = S1 - S0 + 1
# nose position in every frame (the mouth patch is pinned to the nose, so it follows the head)
_ref = 150; _tpl = cv2.cvtColor(D[_ref][270:335, 585:670], cv2.COLOR_RGB2GRAY)
NOSE = np.zeros((NS, 2), np.float32)
for i in range(S0, S1 + 1):
    g = cv2.cvtColor(D[i][200:420, 500:760], cv2.COLOR_RGB2GRAY); r = cv2.matchTemplate(g, _tpl, cv2.TM_CCOEFF_NORMED)
    _, _, _, (mx, my) = cv2.minMaxLoc(r); fx = fy = 0.0
    if 0 < mx < r.shape[1] - 1: d_ = r[my, mx - 1] - 2 * r[my, mx] + r[my, mx + 1]; fx = 0.5 * (r[my, mx - 1] - r[my, mx + 1]) / d_ if d_ else 0.0
    if 0 < my < r.shape[0] - 1: d_ = r[my - 1, mx] - 2 * r[my, mx] + r[my + 1, mx]; fy = 0.5 * (r[my - 1, mx] - r[my + 1, mx]) / d_ if d_ else 0.0
    NOSE[i - S0] = (500 + mx + fx + _tpl.shape[1] / 2, 200 + my + fy + _tpl.shape[0] / 2)
print("nose range", NOSE.min(0).round(1), NOSE.max(0).round(1), flush=True)
# mouth opening per frame: dark gap + pink tongue under the nose
_op = []
for i in range(S0, S1 + 1):
    nx, ny = NOSE[i - S0].astype(int); r = D[i][ny + 22:ny + 150, nx - 90:nx + 90].astype(int); R, G, Bc = r[..., 0], r[..., 1], r[..., 2]
    _op.append(((R + G + Bc) < 110).sum() + 2.5 * ((R > 150) & (R - G > 45) & (R - Bc > 20) & (G < 170)).sum())
_op = np.array(_op, float); OPEN = np.clip((_op - np.percentile(_op, 5)) / (np.percentile(_op, 95) - np.percentile(_op, 5)), 0, 1)
# head pose signature: eyes + nose area, aligned on the nose (two frames with a similar signature can swap mouths cleanly)
def _sig(i):
    nx, ny = NOSE[i - S0]; M = np.float32([[1, 0, 130 - nx], [0, 1, 150 - ny]])
    return cv2.resize(cv2.cvtColor(cv2.warpAffine(D[i], M, (260, 190)), cv2.COLOR_RGB2GRAY), (52, 38)).astype(np.float32).ravel()
_sg = np.array([_sig(i) for i in range(S0, S1 + 1)])
POSE = np.abs(_sg[:, None, :] - _sg[None, :, :]).mean(2); POSE /= np.median(POSE) + 1e-6          # 0 = same pose, ~1 = typical difference
_ii = np.arange(NS); TRANS = np.where(np.abs(_ii[:, None] - _ii[None, :]) <= 1, 0.0, 0.12) + 0.6 * np.abs(OPEN[:, None] - OPEN[None, :])

# target mouth opening from the VOICEVOX phoneme timings (voices/baby/*.json): あ=大きく開く … ん・っ・間=閉じる
import json
VOW = {'a': 1.0, 'o': 0.78, 'e': 0.62, 'i': 0.36, 'u': 0.30, 'N': 0.05, 'cl': 0.0}
ENV = np.zeros(NF); _sub = 8; _acc = np.zeros(NF * _sub)
for rid in VT:
    q = json.load(open(f"{VO}/{rid}.json")); sp = q.get('speedScale', 1.0); tcur = VT[rid] + q.get('prePhonemeLength', 0.1) / sp
    segs = []
    for ap in q['accent_phrases']:
        for m in ap['moras']:
            v = m['vowel']; o = VOW.get(v, 0.14 if v in 'AIUEO' else 0.3)          # capital = devoiced vowel (barely opens)
            cl = m.get('consonant_length') or 0.0
            if cl: segs.append((cl / sp, 0.0 if m['consonant'] in ('m', 'b', 'p', 'my', 'by', 'py') else 0.3 * o))
            segs.append((m['vowel_length'] / sp, o))
        if ap.get('pause_mora'): segs.append((ap['pause_mora']['vowel_length'] / sp, 0.0))
    for d_, o in segs:
        _acc[int(tcur * FPS * _sub):int((tcur + d_) * FPS * _sub)] = o; tcur += d_
    print(rid, "phoneme end", round(tcur - VT[rid], 2), "wav", round(DUR[rid], 2))
ENV = _acc.reshape(NF, _sub).mean(1)
ENV = np.convolve(ENV, [0.2, 0.6, 0.2], 'same')


def viterbi(target, base):
    """mouth frame for every output frame: opening matches the voice, head pose matches the head frame being shown"""
    n = len(target); data = 8.0 * (OPEN[None, :] - target[:, None]) ** 2 + 1.0 * POSE[base - S0]
    cost = data[0].copy(); back = np.zeros((n, NS), int)
    for k in range(1, n):
        m = cost[:, None] + TRANS; back[k] = m.argmin(0); cost = m.min(0) + data[k]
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
    print(f"talk run {i / FPS:.1f}-{j / FPS:.1f}s  mean|open-voice|={float(np.abs(OPEN[p] - ENV[i:j]).mean()):.2f}  mean pose diff={float(POSE[base - S0, p].mean()):.2f}", flush=True)

# feathered mask around mouth + chin, positioned relative to the nose
_yy, _xx = np.mgrid[0:720, 0:1280].astype(np.float32)


def talk_frame(i):
    b, m = BASEF[i], MOUTHF[i]
    if b == m: return D[b]
    nb, nm = NOSE[b - S0], NOSE[m - S0]
    M = np.float32([[1, 0, nb[0] - nm[0]], [0, 1, nb[1] - nm[1]]])
    src = cv2.warpAffine(D[m], M, (1280, 720), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    cx, cy = nb[0] - 2, nb[1] + 92
    r = np.sqrt(((_xx - cx) / 112.0) ** 2 + ((_yy - cy) / 74.0) ** 2)
    a = np.clip((1.0 - r) / 0.42, 0, 1); a = (a * a * (3 - 2 * a))[..., None]
    return (D[b] * (1 - a) + src * a).astype(np.uint8)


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
_p2 = PH[2]; MON = cv2.resize(_p2[130:130 + 1134, 0:2016], (1600, 900), interpolation=cv2.INTER_AREA)       # what the monitor shows (16:9 crop)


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
PV = {'v': {2: (0.47, 0.44, 0.56, 0.48), 1: (0.37, 0.38, 0.50, 0.40), 3: (0.52, 0.47, 0.66, 0.52), 8: (0.5, 0.47, 1.0, 0.88),
            5: (0.5, 0.39, 0.62, 0.44), 4: (0.5, 0.56, 1.0, 0.90)},
      'h': {2: (0.5, 0.44, 1.0, 0.88), 1: (0.42, 0.40, 0.86, 0.72), 3: (0.52, 0.47, 0.95, 0.76), 8: 'fit', 5: (0.5, 0.39, 0.90, 0.66), 4: 'fit'}}[MODE]
_fitbg = {}


def photo(k, prog):
    im = PH[k]; ih, iw = im.shape[:2]; spec = PV[k]
    if spec == 'fit':
        if k not in _fitbg:
            bg = cv2.resize(im, (VW, int(VW * ih / iw))); y = (bg.shape[0] - VH) // 2
            _fitbg[k] = (cv2.GaussianBlur(bg[y:y + VH], (0, 0), 40) * 0.55).astype(np.uint8)
        out = _fitbg[k].copy(); s = VH / ih * (1.0 + 0.05 * prog); M = np.float32([[s, 0, VW / 2 - iw * s / 2], [0, s, VH / 2 - ih * s / 2]])
        fg = cv2.warpAffine(im, M, (VW, VH), flags=cv2.INTER_AREA); mk = cv2.warpAffine(np.full((ih, iw), 255, np.uint8), M, (VW, VH))[..., None] / 255.0
        return (out * (1 - mk) + fg * mk).astype(np.uint8)
    fx, fy, w0, w1 = spec; wf = w0 + (w1 - w0) * prog; w = iw * wf; h = w * VH / VW
    if h > ih: h = ih; w = h * VW / VH
    x0 = min(max(fx * iw - w / 2, 0), iw - w); y0 = min(max(fy * ih - h / 2, 0), ih - h)
    M = np.float32([[VW / w, 0, -x0 * VW / w], [0, VH / h, -y0 * VH / h]])
    return cv2.warpAffine(im, M, (VW, VH), flags=cv2.INTER_AREA if w > VW else cv2.INTER_CUBIC)


# home videos: the crop follows the puppy so he is never cut off. keyframes: clip time (s) → (centre x, visible width as a fraction of the frame)
# when the visible part is wider than the window, the whole strip is shown over a blurred copy instead of cropping
CLIPV = {'v': {'flop': (FLOP, 0.47, [(0.0, 0.49, 0.84), (5.5, 0.49, 0.78)]),
               'neru': (NERU, 0.47, [(0.0, 0.47, 0.50), (1.5, 0.52, 0.50), (2.0, 0.50, 0.56), (3.0, 0.47, 0.60), (3.6, 0.45, 0.62), (4.0, 0.56, 0.66),
                                     (4.4, 0.60, 0.68), (4.8, 0.57, 0.68), (5.3, 0.55, 0.66), (6.6, 0.54, 0.64)])},
         'h': {'flop': (FLOP, 0.50, [(0.0, 0.50, 1.0), (5.5, 0.50, 0.94)]), 'neru': (NERU, 0.50, [(0.0, 0.50, 1.0), (6.6, 0.50, 0.94)])}}[MODE]


def clipf(name, k, prog):
    arr, cy, keys = CLIPV[name]; f = arr[min(len(arr) - 1, k)]; tk = k / FPS
    ts = [q[0] for q in keys]; cx = float(np.interp(tk, ts, [q[1] for q in keys])); wf = float(np.interp(tk, ts, [q[2] for q in keys]))
    w = 1280 * wf; h = min(720.0, w * VH / VW); oh = int(round(VW * h / w))                 # on-screen height of the strip
    x0 = min(max(cx * 1280 - w / 2, 0), 1280 - w); y0 = min(max(cy * 720 - h / 2, 0), 720 - h)
    M = np.float32([[VW / w, 0, -x0 * VW / w], [0, VW / w, -y0 * VW / w]])
    strip = sharpen(cv2.warpAffine(f, M, (VW, min(oh, VH)), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE), 0.25)
    if MODE == 'h':                                    # keep the whole picture above the headline bar
        sh_ = 782; sw_ = int(sh_ * VW / VH); small = cv2.resize(strip, (sw_, sh_), interpolation=cv2.INTER_AREA)
        bg = (cv2.GaussianBlur(cv2.resize(strip, (VW // 4, VH // 4)), (0, 0), 12) * 0.55).astype(np.uint8); bg = cv2.resize(bg, (VW, VH))
        bg[4:4 + sh_, (VW - sw_) // 2:(VW - sw_) // 2 + sw_] = small
        return bg
    if oh >= VH - 1: return cv2.resize(strip, (VW, VH)) if strip.shape[0] != VH else strip
    bg = cv2.resize(f[:, int(x0):int(x0 + w)], (int(VH * w / 720) + 2, VH))                 # blurred fill above and below
    bx = (bg.shape[1] - VW) // 2; bg = (cv2.GaussianBlur(bg[:, bx:bx + VW], (0, 0), 30) * 0.6).astype(np.uint8)
    y = (VH - oh) // 2; bg[y:y + strip.shape[0]] = strip
    return bg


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
NOTE = telop('※ナレーションは演出です', 30, fill=(255, 255, 255), inner=((20, 20, 30), 5), outer=None, black=False)
CRED = telop('VOICEVOX:ずんだもん', 28, fill=(255, 255, 255), inner=((20, 20, 30), 5), outer=None, black=False)
SOKU = label_box('速報', 58 if MODE == 'v' else 50, bg=GOLD, fg=(30, 20, 0), padx=26, pady=10)
VTR = label_box('流出映像', 40, bg=(20, 20, 30), fg=(255, 255, 255), padx=20, pady=8)
REC = telop('● 提供：飼い主', 34, fill=(255, 255, 255), inner=((20, 20, 30), 6), outer=None, black=False)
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
    if len(sys.argv) > 2:
        for s in sys.argv[2:]:
            Image.fromarray(frame(min(NF - 1, int(float(s) * FPS)))).save(f"{BABY}/prev_{MODE}_{s}.jpg", quality=88)
        print("events", [(round(e[0], 2), e[2], e[3], e[4]) for e in EV], round(TOTAL, 1)); sys.exit()
    silent = f"{BABY}/silent_{MODE}.mp4"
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
    mixp = mix(TOTAL, [(f"{VO}/{rid}.wav", VT[rid]) for rid in VT], ses, track, bgm_gain=0.28, duck=0.40, out=f"{BABY}/mix_{MODE}.wav")
    loudnorm(mixp, f"{BABY}/mixn_{MODE}.wav")
    name = "まめすけNEWS_赤ちゃん時代の流出映像_" + ("縦" if MODE == 'v' else "横") + ".mp4"
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', silent, '-i', f"{BABY}/mixn_{MODE}.wav", '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                    '-shortest', '-movflags', '+faststart', f"{OUT}/{name}"], check=True)
    print(f"{OUT}/{name}", round(TOTAL, 1))
