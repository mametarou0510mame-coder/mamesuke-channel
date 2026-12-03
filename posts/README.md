# Instagram 自動投稿キュー

1投稿 = 1フォルダ（`posts/<日付>_<名前>/`）

- `video.mp4` … リール動画（縦 1080x1920）
- `caption.txt` … キャプション（ハッシュタグは5個まで）
- `post.json` … `publish_at`（日本時間なら `+09:00` 付き）。`"hold": true` を入れると投稿しない
- `posted.json` … 投稿後に自動で作られる（投稿済みの印。消すと再投稿されるので注意）
- `youtube.json` … YouTube用のタイトル・説明・タグ（あればYouTubeにも自動投稿。書き方は `scripts/yt_post.py` の先頭）
- `yt_posted.json` … YouTubeに上げた後に自動で作られる（消すと再アップロードされるので注意）

毎時17分頃にチェックし、公開時刻を過ぎた未投稿のものを投稿します（GitHubの混雑で数十分遅れることがあります）。

YouTubeは公開時刻の24時間前から先にアップロードし、YouTubeの「予約公開」で時刻ちょうどに公開されます。
