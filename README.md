# Instagram 自動投稿

GitHub Actions で毎日 19:07（日本時間）に、`queue/` の先頭の投稿を Instagram に公開します。
費用はかかりません（Instagram API・GitHub Actions ともに無料枠内）。

## 投稿の追加方法

`queue/` にファイルを入れるだけです。**ファイル名の順番**に 1 日 1 件ずつ投稿されます。

**1 枚の写真**

```
queue/001-sunset.jpg
queue/001-sunset.txt   ← キャプション（なくても可）
```

**複数枚（カルーセル、2〜10 枚）**

```
queue/002-trip/1.jpg
queue/002-trip/2.jpg
queue/002-trip/caption.txt
```

- JPEG / PNG / WebP / HEIC（iPhone の写真）が使えます。自動で JPEG に変換されます。
- 縦長すぎ・横長すぎの画像は、白い余白を足して Instagram の比率（4:5〜1.91:1）に収めます。
- キャプションは 2,200 文字・ハッシュタグ 30 個まで。
- 投稿が済んだものは `posted/` に移り、投稿 URL が `posted/<名前>.json` に記録されます。

GitHub の画面（Add file → Upload files）からでも、スマホの GitHub アプリからでも追加できます。

## 注意

- **このリポジトリは公開（Public）にしておく必要があります。** Instagram が画像を取りに来るためです。
  キューに入れた画像とキャプションは、投稿前から誰でも見られる状態になります。
- 投稿に失敗すると、GitHub から登録メールに通知が届きます。

## 手動で動かす

Actions タブ → **Post to Instagram** → Run workflow で、モードを選べます。

| モード | 動作 |
| --- | --- |
| check | トークンが有効か、投稿の上限をどれだけ使ったかを確認（何も投稿しない） |
| dry-run | 次の投稿の画像変換とキャプションを確認（何も投稿しない） |
| post | 今すぐ次の 1 件を投稿 |

## 投稿時刻を変える

`.github/workflows/post.yml` の `cron` を編集します（時刻は UTC。日本時間 − 9 時間）。
例：朝 8 時に投稿 → `"3 23 * * *"`。1 日 2 回なら行を 2 つ書きます。

## 仕組み

| 項目 | 内容 |
| --- | --- |
| API | Instagram API（graph.facebook.com v26.0、Meta アプリ「Autopost Keaton」） |
| 投稿先 | @inoue_sho_pc（ID 17841432732534664） |
| Secret | `IG_ACCESS_TOKEN`：ビジネス設定のシステムユーザーで発行した無期限トークン |
| 維持 | `Keep schedule active` が毎月 1 回コミットし、GitHub がスケジュールを止めないようにします |

トークンを作り直したときは、Settings → Secrets and variables → Actions で `IG_ACCESS_TOKEN` を更新してください。
