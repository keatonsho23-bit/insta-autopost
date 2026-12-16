#!/usr/bin/env python3
"""Instagram auto-poster for @inoue_sho_pc.

Each post is a folder in queue/ (see CLAUDE.md for the full spec):

  queue/20261214-xmas-card/
      caption.txt      Instagram caption (required)
      post.json        optional: {"title", "label", "blur_top", "focus_y",
                                  "trim": [start, end], "mute", "share_to_feed",
                                  "cover_sec": Reel cover frame in seconds (default 1.0)}
      photo.jpg ...    0+ photos  -> photo post / carousel (first page gets the title)
      clip.mov         or 1 video -> Reel
                       no media   -> text card made from "title"

Folders are taken in name order. A name starting with YYYYMMDD is not posted
before that date (Japan time). One post per run.

Modes:
  python post.py --check      verify token, show quota and what is due next
  python post.py --dry-run    render the next due post into preview/ (posts nothing)
  python post.py --selftest   render sample text/photo/video into preview/selftest
  python post.py              post the next due item (scheduled workflow)

Auth: IG_ACCESS_TOKEN (system user token) + IG_USER_ID -> graph.facebook.com.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

import render
import video

API_VERSION = "v26.0"
API = f"https://graph.facebook.com/{API_VERSION}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{API_VERSION}"
ROOT = Path(__file__).resolve().parent
QUEUE, POSTED, MEDIA, PREVIEW = (ROOT / d for d in ("queue", "posted", "media", "preview"))
JST = timezone(timedelta(hours=9))

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VID_EXT = {".mov", ".mp4", ".m4v"}
MAX_CAPTION, MAX_HASHTAGS, MAX_CAROUSEL = 2200, 30, 10
DEFAULT_LABEL = "スマホの小ワザ"


def fail(msg: str) -> None:
    print(f"::error::{msg}" if os.environ.get("GITHUB_ACTIONS") else f"ERROR: {msg}")
    sys.exit(1)


# ---------------------------------------------------------------- API

def api(method: str, path: str, token: str, **params) -> dict:
    """Call the Graph API. Never prints the token or the request URL."""
    params["access_token"] = token
    kwargs = {"params": params} if method == "GET" else {"data": params}
    try:
        r = requests.request(method, f"{API}/{path}", timeout=120, **kwargs)
    except requests.RequestException as e:
        fail(f"Network error on {method} /{path}: {type(e).__name__}")
    try:
        data = r.json()
    except ValueError:
        data = {"raw": r.text[:500]}
    if r.status_code >= 400 or "error" in data:
        err = data.get("error", data)
        if isinstance(err, dict) and err.get("error_subcode") == 5258005:
            fail("Meta が API アクセスを止めています（API access blocked）。"
                 "developers.facebook.com を開き、表示される本人確認（アカウントの認証）を済ませてください。"
                 "トークンの作り直しは不要です。")
        fail(f"API error on {method} /{path}: {json.dumps(err, ensure_ascii=False)}")
    return data


def wait_ready(token: str, cid: str, timeout: int = 180, every: int = 5) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = api("GET", cid, token, fields="status_code,status")
        code = s.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            fail(f"Media container {cid} failed: {json.dumps(s, ensure_ascii=False)}")
        time.sleep(every)
    fail(f"Media container {cid} was not ready after {timeout // 60} minutes.")


def publish_images(token: str, ig_id: str, urls: list[str], caption: str) -> str:
    if len(urls) == 1:
        cid = api("POST", f"{ig_id}/media", token, image_url=urls[0], caption=caption)["id"]
    else:
        children = []
        for u in urls:
            child = api("POST", f"{ig_id}/media", token, image_url=u, is_carousel_item="true")["id"]
            wait_ready(token, child)
            children.append(child)
        cid = api("POST", f"{ig_id}/media", token, media_type="CAROUSEL",
                  children=",".join(children), caption=caption)["id"]
    wait_ready(token, cid)
    return api("POST", f"{ig_id}/media_publish", token, creation_id=cid)["id"]


def publish_reel(token: str, ig_id: str, path: Path, caption: str, share_to_feed: bool,
                 cover_sec: float = 1.0) -> str:
    """Resumable upload: the file goes straight to Meta, no public URL needed."""
    cid = api("POST", f"{ig_id}/media", token, media_type="REELS", upload_type="resumable",
              caption=caption, share_to_feed="true" if share_to_feed else "false",
              thumb_offset=str(int(cover_sec * 1000)))["id"]  # cover frame; frame 0 is often a black fade-in
    size = path.stat().st_size
    with path.open("rb") as fh:
        r = requests.post(f"{RUPLOAD}/{cid}", data=fh, timeout=600, headers={
            "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)})
    if r.status_code >= 400 or not r.json().get("success"):
        fail(f"Video upload failed ({r.status_code}): {r.text[:300]}")
    wait_ready(token, cid, timeout=900, every=20)
    return api("POST", f"{ig_id}/media_publish", token, creation_id=cid)["id"]


# ---------------------------------------------------------------- queue

def due_date(name: str):
    m = re.match(r"(\d{4})(\d{2})(\d{2})", name)
    if not m:
        return None
    try:
        return datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=JST).date()
    except ValueError:
        return None


def next_item(today=None) -> Path | None:
    today = today or datetime.now(JST).date()
    if not QUEUE.exists():
        return None
    for p in sorted(QUEUE.iterdir()):
        if p.is_dir() and not p.name.startswith("."):
            if (POSTED / p.name).exists():  # already posted by an earlier run
                continue
            d = due_date(p.name)
            if d is None or d <= today:
                return p
    return None


def load_post(folder: Path) -> dict:
    cap = folder / "caption.txt"
    if not cap.exists():
        fail(f"{folder.name}: caption.txt is missing.")
    caption = cap.read_text(encoding="utf-8").strip()
    meta = {}
    if (folder / "post.json").exists():
        try:
            meta = json.loads((folder / "post.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            fail(f"{folder.name}/post.json is not valid JSON: {e}")
    files = sorted(f for f in folder.iterdir() if f.is_file())
    post = {
        "slug": folder.name,
        "caption": caption,
        "title": meta.get("title", ""),
        "label": meta.get("label", DEFAULT_LABEL),
        "blur_top": bool(meta.get("blur_top", False)),
        "focus_y": float(meta.get("focus_y", 0.45)),
        "trim": meta.get("trim"),
        "mute": bool(meta.get("mute", False)),
        "share_to_feed": bool(meta.get("share_to_feed", True)),
        "cover_sec": float(meta.get("cover_sec", 1.0)),
        "images": [f for f in files if f.suffix.lower() in IMG_EXT],
        "videos": [f for f in files if f.suffix.lower() in VID_EXT],
    }
    if len(caption) > MAX_CAPTION:
        fail(f"Caption is {len(caption)} characters (max {MAX_CAPTION}).")
    if len(re.findall(r"#\w+", caption)) > MAX_HASHTAGS:
        fail(f"Caption has more than {MAX_HASHTAGS} hashtags.")
    if len(post["videos"]) > 1:
        fail(f"{folder.name}: put only one video in a post folder.")
    if post["videos"] and post["images"]:
        fail(f"{folder.name}: a Reel folder must not also contain photos.")
    if len(post["images"]) > MAX_CAROUSEL:
        fail(f"{folder.name}: {len(post['images'])} photos (max {MAX_CAROUSEL}).")
    if not post["images"] and not post["videos"] and not post["title"]:
        fail(f"{folder.name}: no photo/video, so post.json needs a \"title\" for the text card.")
    post["kind"] = "reel" if post["videos"] else ("photo" if post["images"] else "text")
    return post


def build(post: dict, out: Path) -> list[Path]:
    """Render the post's media into `out`. Returns the files to publish."""
    out.mkdir(parents=True, exist_ok=True)
    if post["kind"] == "reel":
        return [video.make_reel(post["videos"][0], out / "reel.mp4", post["title"], post["label"],
                                post["blur_top"], post["trim"], post["mute"])]
    if post["kind"] == "text":
        p = out / "01.jpg"
        render.text_card(post["title"], post["label"]).save(p, quality=92)
        return [p]
    pages = []
    for i, src in enumerate(post["images"], 1):
        if i == 1 and post["title"]:
            im = render.photo_card(src, post["title"], post["label"], post["blur_top"], post["focus_y"])
        else:
            im = render.photo_plain(src, post["focus_y"])
        p = out / f"{i:02d}.jpg"
        im.save(p, quality=92)
        pages.append(p)
    return pages


# ---------------------------------------------------------------- git

def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def commit_and_push(message: str, *paths: str) -> str:
    paths = [p for p in paths if (ROOT / p).exists() or git("ls-files", "--", p)]
    if paths:
        git("add", "-A", "--", *paths)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode != 0:
        git("commit", "-m", message)
        git("pull", "--rebase", "--quiet")
        git("push", "--quiet")
    return git("rev-parse", "HEAD")


def wait_public(url: str) -> None:
    for _ in range(12):
        if requests.head(url, timeout=30).status_code == 200:
            return
        time.sleep(5)
    fail(f"Image is not publicly reachable: {url} (is the repository public?)")


# ---------------------------------------------------------------- modes

def selftest() -> None:
    from PIL import Image, ImageDraw
    out = PREVIEW / "selftest"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    render.text_card("LINEの通知が\n来ないときに\n確認する3つの設定").save(out / "text.jpg", quality=90)
    ph = Image.new("RGB", (1500, 2000), (180, 140, 100))
    ImageDraw.Draw(ph).rounded_rectangle((500, 500, 1000, 1500), 60, fill=(30, 30, 40))
    render.photo_card(ph, "写真をすぐ探せる\n「アルバム検索」", "教室の作品紹介", blur_top=True).save(out / "photo.jpg", quality=90)
    clip = out / "src.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "4", "-shortest", str(clip)], check=True)
    reel = video.make_reel(clip, out / "reel.mp4", "パソコンで作る\n飛び出すクリスマスカード", "教室の作品紹介", True)
    video.poster_frame(reel, out / "reel_frame.jpg")
    clip.unlink()
    print("Selftest OK:", ", ".join(sorted(p.name for p in out.iterdir())))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return

    item = next_item()
    if args.dry_run:
        if not item:
            print("Nothing is due. Queue:", [p.name for p in sorted(QUEUE.glob("*/"))])
            return
        post = load_post(item)
        files = build(post, PREVIEW / post["slug"])
        if post["kind"] == "reel":
            video.poster_frame(files[0], PREVIEW / post["slug"] / "reel_frame.jpg")
        print(f"Dry run: {post['slug']} ({post['kind']}) -> {[f.name for f in files]}")
        print("Caption:\n" + post["caption"])
        return

    token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    ig_id = os.environ.get("IG_USER_ID", "").strip()
    if not token or not ig_id:
        fail("IG_ACCESS_TOKEN and IG_USER_ID must be set.")
    username = api("GET", ig_id, token, fields="username").get("username")
    print(f"Account: @{username} (id {ig_id})")

    if args.check:
        q = api("GET", f"{ig_id}/content_publishing_limit", token, fields="quota_usage,config")
        print("Publishing quota:", json.dumps(q.get("data", q), ensure_ascii=False))
        waiting = [p.name for p in sorted(QUEUE.iterdir()) if p.is_dir()] if QUEUE.exists() else []
        print("Next due:", item.name if item else "(nothing due today)")
        print("In queue:", waiting or "(empty)")
        return

    if not item:
        print("Nothing is due today.")
        return
    post = load_post(item)
    print(f"Posting {post['slug']} ({post['kind']})")
    out = MEDIA / post["slug"]
    files = build(post, out)

    if post["kind"] == "reel":
        media_id = publish_reel(token, ig_id, files[0], post["caption"], post["share_to_feed"], post["cover_sec"])
        shutil.rmtree(out)  # the reel went straight to Meta; don't store the render in git
    else:
        repo = os.environ.get("GITHUB_REPOSITORY") or fail("GITHUB_REPOSITORY is not set.")
        sha = commit_and_push(f"Prepare media for {post['slug']}", str(out.relative_to(ROOT)))
        urls = [f"https://raw.githubusercontent.com/{repo}/{sha}/{f.relative_to(ROOT).as_posix()}" for f in files]
        for u in urls:
            wait_public(u)
        media_id = publish_images(token, ig_id, urls, post["caption"])

    permalink = api("GET", media_id, token, fields="permalink").get("permalink", "")
    print(f"Published: {permalink or media_id}")
    POSTED.mkdir(exist_ok=True)
    dest = POSTED / post["slug"]
    shutil.move(str(item), str(dest))
    for v in post["videos"]:  # originals are large; Instagram has the reel now
        (dest / v.name).unlink(missing_ok=True)
    (dest / "result.json").write_text(json.dumps({
        "kind": post["kind"], "media_id": media_id, "permalink": permalink,
        "posted_at": datetime.now(JST).isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    commit_and_push(f"Posted {post['slug']}", "queue", "posted", "media")


if __name__ == "__main__":
    main()
