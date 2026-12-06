#!/usr/bin/env python3
"""Instagram auto-poster.

Posts the next item from queue/ to an Instagram professional account.

Auth: set IG_ACCESS_TOKEN. With IG_USER_ID also set, the token is treated as a
system user token and calls go to graph.facebook.com; without it, as an
Instagram Login user token on graph.instagram.com.

Queue format (processed in file-name order, one item per run):
  queue/001-sunset.jpg  + queue/001-sunset.txt      -> single image post
  queue/002-trip/1.jpg, 2.jpg, ... + caption.txt   -> carousel post (2-10 images)

Images may be JPEG, PNG, WebP or HEIC. They are converted to JPEG, fitted to
Instagram's allowed aspect ratio (4:5 to 1.91:1) by padding, committed to
media/ and served to Instagram from raw.githubusercontent.com (the repo must be
public for Instagram to fetch them).

Modes:
  python post.py --check     verify the token and show the publishing quota
  python post.py --dry-run   prepare the next item locally, post nothing
  python post.py             post the next item (used by the scheduled workflow)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageOps

try:  # iPhone photos
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

API = "https://graph.instagram.com/v26.0"
ROOT = Path(__file__).resolve().parent
QUEUE = ROOT / "queue"
POSTED = ROOT / "posted"
MEDIA = ROOT / "media"

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
MIN_RATIO, MAX_RATIO = 4 / 5, 1.91
MAX_WIDTH = 1440
MAX_CAPTION = 2200
MAX_HASHTAGS = 30
MAX_CAROUSEL = 10


def fail(msg: str) -> None:
    print(f"::error::{msg}" if os.environ.get("GITHUB_ACTIONS") else f"ERROR: {msg}")
    sys.exit(1)


def api(method: str, path: str, token: str, **params) -> dict:
    """Call the Graph API. Never prints the token or the request URL."""
    params["access_token"] = token
    kwargs = {"params": params} if method == "GET" else {"data": params}
    try:
        r = requests.request(method, f"{API}/{path}", timeout=60, **kwargs)
    except requests.RequestException as e:
        fail(f"Network error on {method} /{path}: {type(e).__name__}")
    try:
        data = r.json()
    except ValueError:
        data = {"raw": r.text[:500]}
    if r.status_code >= 400 or "error" in data:
        fail(f"API error on {method} /{path}: {json.dumps(data.get('error', data), ensure_ascii=False)}")
    return data


# ---------------------------------------------------------------- queue

def read_caption(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def next_item():
    """Return (slug, source paths to move, image paths, caption) or None."""
    if not QUEUE.exists():
        return None
    for p in sorted(QUEUE.iterdir()):
        if p.name.startswith("."):
            continue
        if p.is_dir():
            imgs = sorted(f for f in p.iterdir() if f.suffix.lower() in IMG_EXT)
            if imgs:
                return p.name, [p], imgs, read_caption(p / "caption.txt")
        elif p.suffix.lower() in IMG_EXT:
            txt = p.with_suffix(".txt")
            sources = [p] + ([txt] if txt.exists() else [])
            return p.stem, sources, [p], read_caption(txt)
    return None


def validate(caption: str, imgs: list[Path]) -> None:
    if len(caption) > MAX_CAPTION:
        fail(f"Caption is {len(caption)} characters (max {MAX_CAPTION}).")
    tags = re.findall(r"#\w+", caption)
    if len(tags) > MAX_HASHTAGS:
        fail(f"Caption has {len(tags)} hashtags (max {MAX_HASHTAGS}).")
    if len(imgs) > MAX_CAROUSEL:
        fail(f"Carousel has {len(imgs)} images (max {MAX_CAROUSEL}).")


# ---------------------------------------------------------------- images

def to_jpeg(src: Path, dst: Path) -> Path:
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
    w, h = im.size
    ratio = w / h
    if ratio < MIN_RATIO:  # too tall -> pad left/right
        new_w = math.ceil(h * MIN_RATIO)
        canvas = Image.new("RGB", (new_w, h), "white")
        canvas.paste(im, ((new_w - w) // 2, 0))
        im = canvas
    elif ratio > MAX_RATIO:  # too wide -> pad top/bottom
        new_h = math.ceil(w / MAX_RATIO)
        canvas = Image.new("RGB", (w, new_h), "white")
        canvas.paste(im, (0, (new_h - h) // 2))
        im = canvas
    if im.width > MAX_WIDTH:
        im = im.resize((MAX_WIDTH, round(im.height * MAX_WIDTH / im.width)), Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, "JPEG", quality=90, optimize=True)
    return dst


# ---------------------------------------------------------------- git

def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def commit_and_push(message: str, *paths: str) -> str:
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


# ---------------------------------------------------------------- publishing

def wait_ready(token: str, cid: str) -> None:
    for _ in range(36):
        s = api("GET", cid, token, fields="status_code,status")
        code = s.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            fail(f"Media container {cid} failed: {json.dumps(s, ensure_ascii=False)}")
        time.sleep(5)
    fail(f"Media container {cid} was not ready after 3 minutes.")


def publish(token: str, ig_id: str, urls: list[str], caption: str) -> str:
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


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify token and quota only")
    mode.add_argument("--dry-run", action="store_true", help="prepare the next item but do not post")
    args = ap.parse_args()

    token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    if not token:
        fail("IG_ACCESS_TOKEN is not set.")

    global API
    ig_id = os.environ.get("IG_USER_ID", "").strip()
    if ig_id:  # system user token (Facebook Login for Business) -> graph.facebook.com
        API = "https://graph.facebook.com/v26.0"
        username = api("GET", ig_id, token, fields="username").get("username")
    else:  # Instagram user token (Instagram Login) -> graph.instagram.com
        me = api("GET", "me", token, fields="user_id,username")
        ig_id, username = me["user_id"], me.get("username")
    print(f"Account: @{username} (id {ig_id})")

    if args.check:
        q = api("GET", f"{ig_id}/content_publishing_limit", token, fields="quota_usage,config")
        print("Publishing quota:", json.dumps(q.get("data", q), ensure_ascii=False))
        item = next_item()
        print("Next in queue:", item[0] if item else "(queue is empty)")
        return

    item = next_item()
    if not item:
        print("Queue is empty. Nothing to post.")
        return
    slug, sources, imgs, caption = item
    validate(caption, imgs)
    print(f"Next item: {slug} ({len(imgs)} image{'s' if len(imgs) > 1 else ''})")
    print("Caption:\n" + (caption or "(no caption)"))

    out_dir = MEDIA / slug
    jpgs = [to_jpeg(src, out_dir / f"{i:02d}.jpg") for i, src in enumerate(imgs, 1)]
    for j in jpgs:
        with Image.open(j) as im:
            print(f"  prepared {j.relative_to(ROOT)} {im.width}x{im.height}")

    if args.dry_run:
        shutil.rmtree(out_dir)
        print("Dry run: nothing was posted.")
        return

    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        fail("GITHUB_REPOSITORY is not set (run this from GitHub Actions).")
    sha = commit_and_push(f"Prepare media for {slug}", str(out_dir.relative_to(ROOT)))
    urls = [f"https://raw.githubusercontent.com/{repo}/{sha}/{j.relative_to(ROOT).as_posix()}" for j in jpgs]
    for u in urls:
        wait_public(u)

    media_id = publish(token, ig_id, urls, caption)
    permalink = api("GET", media_id, token, fields="permalink").get("permalink", "")
    print(f"Published: {permalink or media_id}")

    POSTED.mkdir(exist_ok=True)
    for s in sources:
        shutil.move(str(s), str(POSTED / s.name))
    (POSTED / f"{slug}.json").write_text(json.dumps({
        "media_id": media_id,
        "permalink": permalink,
        "posted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    commit_and_push(f"Posted {slug}", "queue", "posted")


if __name__ == "__main__":
    main()
