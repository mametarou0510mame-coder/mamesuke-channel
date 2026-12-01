"""実写風キャスター映像（AI生成の2本）を土台にしたニュース動画。
python3 news/real_anchor.py v   → 縦 1080x1920
python3 news/real_anchor.py h   → 横 1920x1080
映像は scratchpad/real/a.mp4, b.mp4（各10秒 1280x720 24fps）。声は voices/strike/*.wav。"""
import os, sys, subprocess
import numpy as np, cv2
from PIL import Image, ImageDraw
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, f"{ROOT}/vlog")
from engine import telop, subtitle, label_box, font, wav_dur, mix, loudnorm, read_wav, SCR
import sound as S

MODE = sys.argv[1] if len(sys.argv) > 1 else 'v'
W, H = (1080, 1920) if MODE == 'v' else (1920, 1080)
FPS = 24
SRC = f"{SCR}/real"; OUT = "/home/claude/out"
NAVY, RED, GOLD = (16, 28, 70), (212, 24, 44), (255, 205, 40)


def load(p):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', p, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 720, 1280, 3)


CL = {'a': load(f"{SRC}/a.mp4"), 'b': load(f"{SRC}/b.mp4"), 'c': load(f"{SRC}/c.mp4"), 'd': load(f"{SRC}/d.mp4")}

# shots: clip, first frame, last frame, crop centre x (0..1), zoom from → to
SHOT = {
    'idle':   ('a', 2, 50, 0.50, 1.00, 1.05),      # 正面で座る
    'tilt':   ('a', 62, 118, 0.50, 1.00, 1.04),    # 首をかしげる
    'push':   ('a', 120, 192, 0.50, 1.00, 1.00),   # ゆっくり寄る（まじめな顔）
    'smileA': ('a', 198, 239, 0.50, 1.00, 1.10),   # 舌を出して笑う
    'laugh':  ('b', 51, 94, 0.46, 1.00, 1.00),     # アップで笑う
    'side':   ('b', 96, 143, 0.50, 1.00, 1.05),    # 横からモニターを見る
    'pushB':  ('b', 146, 196, 0.50, 1.00, 1.00),   # 寄りながら口を開く
    'smileB': ('b', 196, 239, 0.50, 1.00, 1.04),   # 笑顔
    'talk':   ('d', 96, 340, 0.51, 1.00, 1.00),    # 口を動かして話す（声の強さに合わせて進める）。96コマ目からカメラが落ち着く
    'talkZ':  ('c', 92, 239, 0.51, 1.12, 1.12),    # 別テイクを少し寄りで
    'bow':    ('d', 345, 472, 0.51, 1.00, 1.00),   # お辞儀（1回だけ再生）
}
# (voice id, shot, 見出し, 字幕)
ROWS = [
    ("K01", "talk",   "速報　全国のシーズー 一斉ストライキ", "速報です。|全国のシーズーたちが、|一斉に|ストライキに|突入しました。"),
    ("K02", "talk",   "速報　全国のシーズー 一斉ストライキ", "原因は、|飼い主が|ちゅ～るを|くれないことへの|不満と|みられています。"),
    ("K03", "side",   "「お手」「おすわり」を全面拒否", "ストライキの内容は、|「お手」|「おすわり」の|全面拒否。"),
    ("K04", "talkZ",   "散歩中に寝そべる「動かない作戦」", "さらに|一部の地域では、|散歩中に|突然寝そべる|「動かない作戦」も|確認されています。"),
    ("K05", "talk",   "要求は「ちゅ～るを1日3本に」", "シーズー労働組合は、|「ちゅ～るを|1日3本に|増やすこと」を|要求しています。"),
    ("K06", "talkZ",   "飼い主側「あげすぎは体に良くない」", "これに対し|飼い主側は|「あげすぎは|体に良くない」と主張。|交渉は|難航しています。"),
    ("K07", "talk",  "袋を開ける音で 全員が職場復帰", "なお、|ちゅ～るの袋を|開ける音が|したとたん、|全員が|職場に復帰したとの|情報が|入っています。"),
    ("K08", "laugh",  "ストライキ わずか3秒で終結", "……ストライキは、|わずか3秒で|終わったもようです。"),
    ("K09", "bow", "以上 まめすけNEWSでした", "以上、まめすけニュースでした。"),
    ("K10", "smileA", "キャスターもストライキ中？", "……ちなみに、|ぼくも|ストライキ中です。|ちゅ～る、|まだですか？"),
]
VO = f"{ROOT}/voices/strike"
INTRO, GAP, TAIL = 1.5, 0.38, 1.3

EXTRA = {'K09': 2.6}          # お辞儀が終わるまで待つ
# ---- timeline
T = []; t = INTRO
for vid, shot, head, cap in ROWS:
    d = wav_dur(f"{VO}/{vid}.wav"); g = GAP + EXTRA.get(vid, 0); T.append((t, t + d + g, vid, shot, head, cap, d)); t += d + g
TOTAL = t + TAIL
NF = int(TOTAL * FPS)

# ---- talking shot: the clip advances while the voice is sounding and almost stops in the pauses,
# so the mouth moves with the narration. Position runs 0→239 once (camera pushes in), then swings inside the steady part.
_sr = 48000; _vo = np.zeros(int((TOTAL + 1) * _sr))
for t0, t1, vid, shot, head, cap, d in T:
    x = read_wav(f"{VO}/{vid}.wav", _sr); i0 = int(t0 * _sr); _vo[i0:i0 + len(x)] += x[:len(_vo) - i0]
_hop = _sr // FPS
ENV = np.array([np.sqrt((_vo[i * _hop:(i + 1) * _hop] ** 2).mean() + 1e-12) for i in range(NF + 2)])
ENV = np.clip(ENV / (np.percentile(ENV[ENV > 0.005], 75) + 1e-9), 0, 1.3)
ENV = np.convolve(ENV, np.ones(3) / 3, 'same')
TALKPOS = np.zeros(NF + 2); _p = 0.0
for i in range(NF + 2):
    tt = i / FPS
    row = next((r for r in T if r[0] <= tt < r[1]), None)
    if tt < INTRO: _p += 0.9                                  # opening: plain push-in
    elif row is not None and row[3].startswith('talk'): _p += 0.10 + 1.15 * min(1.0, ENV[i])
    TALKPOS[i] = _p
def talk_index(p, steady0, end):
    """run 0→end once (the camera pushes in), then swing back and forth inside the steady part"""
    if p <= end: return int(round(p))
    return end - pingpong(int(round(p - end)), end - steady0 + 1)


def pingpong(k, n):
    """0..n-1 forward then backward, repeated"""
    if n <= 1: return 0
    m = k % (2 * (n - 1)); return m if m < n else 2 * (n - 1) - m


def src_frame(shot, k, prog, i=0):
    clip, f0, f1, cx, z0, z1 = SHOT[shot]
    if shot.startswith('talk'): return CL[clip][talk_index(TALKPOS[i], f0, f1)], cx, z0
    if shot == 'bow': return CL[clip][min(f1, f0 + k)], cx, z0
    f = CL[clip][f0 + pingpong(k, f1 - f0 + 1)]
    return f, cx, z0 + (z1 - z0) * prog


def crop(f, cx, z, aw, ah, cy=0.5):
    """crop a (aw:ah) window out of the 1280x720 frame, zoomed by z around (cx, cy), and scale it to aw x ah"""
    h = 720 / z; w = h * aw / ah
    if w > 1280: w = 1280; h = w * ah / aw
    x0 = min(max(cx * 1280 - w / 2, 0), 1280 - w); y0 = min(max(cy * 720 - h / 2, 0), 720 - h)
    M = np.float32([[aw / w, 0, -x0 * aw / w], [0, ah / h, -y0 * ah / h]])
    out = cv2.warpAffine(f, M, (aw, ah), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)
    blur = cv2.GaussianBlur(out, (0, 0), 1.2)
    return cv2.addWeighted(out, 1.35, blur, -0.35, 0)            # light sharpening after the upscale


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
    """break a subtitle into balanced lines that fit maxw; lines may only break at the "|" marks in the script"""
    fnt = font(size, False); wd = lambda t_: fnt.getbbox(t_)[2] if t_ else 0
    parts = text.split('|'); full = ''.join(parts)
    n = max(1, -(-wd(full) // int(maxw * 0.96))); lines = []
    while n > 1:
        target = wd(''.join(parts)) / n
        cands = [c for c in range(1, len(parts)) if wd(''.join(parts[:c])) <= maxw] or [1]
        c = min(cands, key=lambda c: abs(wd(''.join(parts[:c])) - target))
        lines.append(''.join(parts[:c])); parts = parts[c:]; n -= 1
        if len(parts) <= 1: break
    lines.append(''.join(parts))
    return telop('\n'.join(l for l in lines if l), size, fill=(255, 255, 255), inner=((25, 25, 35), 9), outer=None, shadow=0.7, black=False)


# ---- static art
LOGO = label_box('まめすけNEWS', 64 if MODE == 'v' else 52, bg=RED, padx=30, pady=12)
FICT = telop('※この動画はフィクションです', 30, fill=(255, 255, 255), inner=((20, 20, 30), 5), outer=None, black=False)
CRED = telop('VOICEVOX:ずんだもん', 28, fill=(255, 255, 255), inner=((20, 20, 30), 5), outer=None, black=False)
SOKU = label_box('速報', 58 if MODE == 'v' else 50, bg=GOLD, fg=(30, 20, 0), padx=26, pady=10)
HEADS, CAPS = {}, {}
for _, _, vid, shot, head, cap, d in T:
    hw = (W - 80) if MODE == 'v' else 1500
    HEADS[vid] = fit(head.replace('速報　', ''), 64 if MODE == 'v' else 60, hw - (SOKU.shape[1] + 30 if head.startswith('速報') else 0),
                     fill=(255, 255, 255), inner=(NAVY, 0), outer=None, shadow=0)
    CAPS[vid] = wrap(cap, 52 if MODE == 'v' else 52, W - 110 if MODE == 'v' else 1650)
if MODE == 'v':
    VY, VH = 250, 1080                                    # video window (square)
    BG = np.zeros((H, W, 3), np.uint8)
    g = np.linspace(0, 1, H)[:, None, None]; BG[:] = (np.array(NAVY) * (1 - 0.45 * g)).astype(np.uint8)
    for k in range(-H, W, 70): cv2.line(BG, (k, 0), (k + H, H), (24, 40, 92), 14, cv2.LINE_AA)


def frame(i):
    tt = i / FPS
    row = next((r for r in T if r[0] <= tt < r[1]), None)
    if row is None: row = T[0] if tt < INTRO else T[-1]
    t0, t1, vid, shot, head, cap, d = row
    k = i - int((t0 if tt >= INTRO else 0) * FPS)
    if tt >= T[-1][1]: k = i - int(T[-1][0] * FPS)
    prog = min(1.0, max(0.0, (tt - t0) / (t1 - t0)))
    if tt < INTRO: shot = 'talk'
    f, cx, z = src_frame(shot, k, prog, i)
    if MODE == 'v':
        out = BG.copy()
        out[VY:VY + VH] = crop(f, cx, z, W, VH)
        cv2.rectangle(out, (0, VY - 6), (W, VY), GOLD, -1); cv2.rectangle(out, (0, VY + VH), (W, VY + VH + 6), GOLD, -1)
        put(out, LOGO, 40, 110); put(out, FICT, W - FICT.shape[1] - 36, 140)
        hy = VY + VH + 26
        put(out, bar(W, 118, RED, 255), 0, hy)
        x = 40
        if tt >= INTRO:
            a = min(1.0, (tt - t0) / 0.18) if head != getattr(frame, 'prev', None) or tt - t0 < 0.2 else 1.0
            if head.startswith('速報'): put(out, SOKU, x, hy + (118 - SOKU.shape[0]) // 2); x += SOKU.shape[1] + 24
            hd = HEADS[vid]; put(out, hd, x - 8, hy + (118 - hd.shape[0]) // 2, a)
            if tt < t0 + d + 0.2:
                c = CAPS[vid]; put(out, c, (W - c.shape[1]) // 2, hy + 135 + (230 - c.shape[0]) // 2)
        put(out, CRED, W - CRED.shape[1] - 36, 1745)
    else:
        out = crop(f, cx, z, W, H)
        put(out, LOGO, 50, 40); put(out, FICT, W - FICT.shape[1] - 40, 46)
        hy = 790
        if tt >= INTRO:
            put(out, bar(W, H - hy - 92, (8, 12, 30), 150), 0, hy + 92)
            put(out, bar(1620, 92, RED, 240), 0, hy)
            x = 50
            if head.startswith('速報'): put(out, SOKU, x, hy + (92 - SOKU.shape[0]) // 2); x += SOKU.shape[1] + 24
            hd = HEADS[vid]; put(out, hd, x - 8, hy + (92 - hd.shape[0]) // 2, min(1.0, (tt - t0) / 0.18))
            if tt < t0 + d + 0.2:
                c = CAPS[vid]; put(out, c, (W - c.shape[1]) // 2, 890 + (180 - c.shape[0]) // 2)
        put(out, CRED, W - CRED.shape[1] - 40, 92)
    if tt < 0.35: out = (out * (tt / 0.35)).astype(np.uint8)
    if tt > TOTAL - 0.5: out = (out * max(0.0, (TOTAL - tt) / 0.5)).astype(np.uint8)
    return out


if __name__ == '__main__':
    if len(sys.argv) > 2:                                  # preview stills: python3 real_anchor.py v 3.0 20 ...
        for s in sys.argv[2:]:
            Image.fromarray(frame(int(float(s) * FPS))).save(f"{SRC}/prev_{MODE}_{s}.jpg", quality=88)
        sys.exit()
    silent = f"{SRC}/silent_{MODE}.mp4"
    p = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
                          '-c:v', 'libx264', '-crf', '17', '-preset', 'medium', '-pix_fmt', 'yuv420p', silent], stdin=subprocess.PIPE)
    for i in range(NF): p.stdin.write(frame(i).tobytes())
    p.stdin.close(); p.wait()
    # sound: jingle, narration, light news bed
    bars = int(TOTAL / (4 * 60 / 112)) + 1
    track, _ = S.bgm([('intro', 1), ('tense', max(2, bars - 9)), ('main', 4), ('calm', 4)])
    ses = [(S.se_don(), 0.05, 0.7), (S.se_kira(), 0.25, 0.4), (S.se_whoosh(), INTRO - 0.35, 0.5)]
    prev = None
    for t0, t1, vid, shot, head, cap, d in T:
        if prev is not None and head != prev: ses.append((S.se_pon(), t0 - 0.05, 0.35))
        prev = head
    ses.append((S.se_chime(), T[-2][0] - 0.1, 0.4))
    mixp = mix(TOTAL, [(f"{VO}/{r[2]}.wav", r[0]) for r in T], ses, track, bgm_gain=0.30, duck=0.40, out=f"{SRC}/mix_{MODE}.wav")
    loudnorm(mixp, f"{SRC}/mixn_{MODE}.wav")
    name = "まめすけNEWS_読むキャスター版_ちゅ～るストライキ_" + ("縦" if MODE == 'v' else "横") + ".mp4"
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', silent, '-i', f"{SRC}/mixn_{MODE}.wav", '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                    '-shortest', '-movflags', '+faststart', f"{OUT}/{name}"], check=True)
    print(f"{OUT}/{name}", round(TOTAL, 1))
