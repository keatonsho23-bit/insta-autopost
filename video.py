"""Turn a phone video into an Instagram Reel (1080x1920 MP4, H.264/AAC).

Any orientation works: the video is fitted inside 9:16 on top of a blurred,
darkened copy of itself, so portrait videos fill the frame and landscape ones
get soft bars instead of black ones. Optional: blur the busy top of the frame,
trim, mute, and lay the title overlay from render.reel_overlay on top.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import render

RW, RH = render.RW, render.RH


def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True).stdout
    info = json.loads(out)
    return {
        "duration": float(info["format"].get("duration", 0)),
        "has_audio": any(s.get("codec_type") == "audio" for s in info.get("streams", [])),
    }


def make_reel(src: Path, dst: Path, title: str = "", label: str = "スマホの小ワザ",
              blur_top: bool = False, trim: list[float] | None = None, mute: bool = False) -> Path:
    info = probe(src)
    start = float(trim[0]) if trim else 0.0
    end = float(trim[1]) if trim and len(trim) > 1 and trim[1] is not None else None
    length = (end or info["duration"]) - (start or 0)
    if length < 3:
        raise ValueError(f"Reels must be at least 3 seconds (this clip is {length:.1f}s).")

    tmp = Path(tempfile.mkdtemp())
    inputs = []
    if start:
        inputs += ["-ss", str(start)]
    if end:
        inputs += ["-to", str(end)]
    inputs += ["-i", str(src)]

    # base: fit inside 9:16 over a blurred fill of the same video
    fc = [
        f"[0:v]split[a][b]",
        f"[b]scale={RW}:{RH}:force_original_aspect_ratio=increase,crop={RW}:{RH},"
        f"boxblur=30:2,eq=brightness=-0.10[bg]",
        f"[a]scale={RW}:{RH}:force_original_aspect_ratio=decrease[fg]",
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]",
    ]
    last, n = "base", 1
    if blur_top:
        mask = tmp / "mask.png"
        render.top_blur_mask().save(mask)
        inputs += ["-i", str(mask)]
        fc += [
            f"[{last}]split[s1][s2]",
            f"[s2]boxblur=24:2,eq=brightness=-0.06[sb]",
            f"[{n}:v]format=gray[m]",
            f"[sb][m]alphamerge[sbm]",
            f"[s1][sbm]overlay[soft]",
        ]
        last, n = "soft", n + 1
    if title:
        ov = tmp / "overlay.png"
        render.reel_overlay(title, label).save(ov)
        inputs += ["-i", str(ov)]
        fc.append(f"[{last}][{n}:v]overlay[txt]")
        last, n = "txt", n + 1
    fc.append(f"[{last}]fps=30,format=yuv420p[v]")

    cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(fc), "-map", "[v]"]
    if info["has_audio"] and not mute:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "128k", "-ar", "48000"]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "8M",
            "-bufsize", "16M", "-profile:v", "high", "-movflags", "+faststart", str(dst)]
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(cmd, check=True)
    return dst


def poster_frame(video: Path, dst: Path, at: float = 1.0) -> Path:
    """Still frame for previews."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-i", str(video),
                    "-frames:v", "1", "-vf", "scale=540:-2", str(dst)], check=True)
    return dst
