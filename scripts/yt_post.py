"""YouTube 自動投稿（ショート・通常動画）

posts/<slug>/youtube.json があり、未アップロードのものを YouTube に上げて posts/<slug>/yt_posted.json に結果を書く。
公開時刻（youtube.json の publish_at、なければ post.json の publish_at）の24時間前から先にアップロードし、
YouTube 側の「予約公開」で時刻ぴったりに公開する（GitHub の定期実行の遅れに左右されない）。
  python scripts/yt_post.py            # 対象をアップロード
  python scripts/yt_post.py --check    # 鍵の確認（つながっているチャンネル名を表示）
  python scripts/yt_post.py --now SLUG # 指定の投稿を今すぐ公開でアップロード
環境変数: YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN

youtube.json の例:
{
  "title": "【速報】... #shorts",
  "description": "説明文（description_file で別ファイルも可）",
  "tags": ["シーズー", "まめすけNEWS"],
  "video": "video.mp4",            # 省略時は post.json の video
  "publish_at": "2026-12-05T20:00:00+09:00",   # 省略時は post.json の publish_at
  "synthetic": true,               # 改変・合成コンテンツの申告（キャスター映像がAI生成なら true）
  "hold": false
}
"""
import datetime, glob, json, os, sys, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AHEAD = datetime.timedelta(hours=24)       # この時間より先の予約はまだ上げない
MIN_SCHEDULE = datetime.timedelta(minutes=15)  # これより近い/過ぎた時刻は即公開


def env(k):
    return (os.environ.get(k) or "").strip().strip('"').strip("'").strip()


def http(method, url, data=None, headers=None, timeout=600, raw=False):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return r if raw else json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"API error {e.code} on {url.split('?')[0]}: {e.read().decode(errors='replace')[:1500]}")


def token():
    cid, csec, rtok = env("YT_CLIENT_ID"), env("YT_CLIENT_SECRET"), env("YT_REFRESH_TOKEN")
    if not (cid and csec and rtok):
        return None
    body = urllib.parse.urlencode({"client_id": cid, "client_secret": csec, "refresh_token": rtok,
                                   "grant_type": "refresh_token"}).encode()
    return http("POST", "https://oauth2.googleapis.com/token", body,
                {"Content-Type": "application/x-www-form-urlencoded"})["access_token"]


def load(slug):
    d = os.path.join(ROOT, "posts", slug)
    yt = json.load(open(os.path.join(d, "youtube.json"), encoding="utf-8"))
    p = os.path.join(d, "post.json")
    post = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
    return d, yt, post


def when(yt, post):
    s = yt.get("publish_at") or post.get("publish_at")
    return datetime.datetime.fromisoformat(s) if s else None


def upload(tok, slug, immediate=False):
    d, yt, post = load(slug)
    desc = yt.get("description", "")
    if yt.get("description_file"):
        desc = open(os.path.join(d, yt["description_file"]), encoding="utf-8").read()
    title = yt["title"].strip()
    if len(title) > 100:
        raise SystemExit(f"{slug}: タイトルが100文字を超えています（{len(title)}文字）")
    status = {"selfDeclaredMadeForKids": False, "containsSyntheticMedia": bool(yt.get("synthetic", True)),
              "privacyStatus": "public"}
    t = when(yt, post)
    now = datetime.datetime.now(datetime.timezone.utc)
    if t and not immediate and t - now > MIN_SCHEDULE:
        status["privacyStatus"] = "private"            # 予約公開は private + publishAt
        status["publishAt"] = t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta = {"snippet": {"title": title, "description": desc.strip()[:4900], "tags": yt.get("tags", []),
                        "categoryId": str(yt.get("category", "15")),   # 15 = ペットと動物
                        "defaultLanguage": "ja", "defaultAudioLanguage": "ja"},
            "status": status}
    path = os.path.join(d, yt.get("video") or post.get("video") or "video.mp4")
    size = os.path.getsize(path)
    r = http("POST", "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
             json.dumps(meta).encode(),
             {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
              "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)}, raw=True)
    with open(path, "rb") as f:
        res = http("PUT", r.headers["Location"], f.read(), {"Authorization": f"Bearer {tok}", "Content-Type": "video/mp4"})
    vid = res["id"]
    thumb = yt.get("thumbnail")
    if thumb and os.path.exists(os.path.join(d, thumb)):
        try:
            with open(os.path.join(d, thumb), "rb") as f:
                http("POST", f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}", f.read(),
                     {"Authorization": f"Bearer {tok}", "Content-Type": "image/jpeg"})
        except SystemExit as e:
            print(f"::warning::{slug}: サムネイルを設定できませんでした: {str(e)[:200]}")
    st = res.get("status", {})
    out = {"video_id": vid, "url": f"https://youtu.be/{vid}", "uploaded_at": now.isoformat(timespec="seconds"),
           "privacy": st.get("privacyStatus"), "publish_at": status.get("publishAt"),
           "upload_status": st.get("uploadStatus"), "rejection": st.get("rejectionReason")}
    json.dump(out, open(os.path.join(d, "yt_posted.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"::notice::youtube {slug}: {out['url']} ({'予約 ' + status['publishAt'] if 'publishAt' in status else '公開'})")
    return out


def channel(tok):
    """つながっているチャンネルを確かめる。ツレドキなど別チャンネルに上げてしまわないための安全装置"""
    r = http("GET", "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
             headers={"Authorization": f"Bearer {tok}"})
    items = r.get("items", [])
    if not items:
        raise SystemExit("この鍵にはYouTubeチャンネルがつながっていません")
    c = items[0]
    want = env("YT_CHANNEL_ID")
    ok = (c["id"] == want) if want else ("まめすけ" in c["snippet"]["title"] or "mamesuke" in c["snippet"]["title"].lower())
    if not ok:
        raise SystemExit(f"つながっているチャンネルが違います: {c['snippet']['title']} ({c['id']})。まめすけのチャンネルで鍵を作り直してください")
    return c


def due():
    now = datetime.datetime.now(datetime.timezone.utc)
    out = []
    for p in sorted(glob.glob(os.path.join(ROOT, "posts", "*", "youtube.json"))):
        slug = os.path.basename(os.path.dirname(p))
        if os.path.exists(os.path.join(os.path.dirname(p), "yt_posted.json")):
            continue
        _, yt, post = load(slug)
        if yt.get("hold", post.get("hold")):
            continue
        t = when(yt, post)
        if t is None or t - now <= AHEAD:
            out.append(slug)
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    tok = token()
    if not tok:
        print("YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN が未設定のため何もしません。")
        sys.exit(0)
    c = channel(tok)
    print("channel:", c["id"], c["snippet"]["title"])
    if a[:1] == ["--check"]:
        pass
    elif a[:1] == ["--now"]:
        upload(tok, a[1], immediate=True)
    else:
        todo = due()
        print("due:", todo or "なし")
        for s in todo[:3]:      # 1回の実行で最大3本
            upload(tok, s)
