#!/usr/bin/env python3
"""ffprobe stand-in for environments that only ship a static ffmpeg binary.

Handles exactly the one call app/services/render.py::probe_video() makes:

    ffprobe -v error -select_streams v:0 \\
            -show_entries stream=width,height -show_entries format=duration \\
            -of json <file>

It runs `ffmpeg -i <file>` and turns the stderr report into the same JSON shape.
This is a dev/preview fallback: production should use a real ffprobe (the
Dockerfile installs ffmpeg, which brings it along).

Usage: symlink or copy this file to ./bin/ffprobe (config.py checks ./bin next
after PATH). The ffmpeg it shells out to is resolved from FFMPEG_PATH, then
./bin/ffmpeg, then PATH, then the imageio-ffmpeg wheel.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
_VALUE_FLAGS = {"-v", "-loglevel", "-select_streams", "-show_entries", "-of", "-i"}


def ffmpeg_exe() -> str:
    cfg = os.environ.get("FFMPEG_PATH", "").strip()
    if cfg and cfg != "ffmpeg":
        return cfg
    local = BASE_DIR / "bin" / "ffmpeg"
    if local.exists():
        return str(local)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:  # last resort: the pip wheel that shipped the binary
        from imageio_ffmpeg import get_ffmpeg_exe

        return get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def parse_report(stderr: str) -> dict:
    duration = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))

    streams: list[dict] = []
    for block in re.finditer(
        r"Stream #\d+:\d+[^:]*:\s*(\w+)(.*?)(?=\n\s*Stream #|\n\s*$|\n[A-Za-z])",
        stderr,
        re.S,
    ):
        kind, rest = block.group(1), block.group(2)
        if kind != "Video":
            continue
        dim = re.search(r"(\d{2,5})x(\d{2,5})", rest)
        fps = re.search(r"([\d.]+)\s*fps", rest)
        streams.append(
            {
                "codec_type": "video",
                "width": int(dim.group(1)) if dim else 0,
                "height": int(dim.group(2)) if dim else 0,
                "avg_frame_rate": f"{fps.group(1)}/1" if fps else "0/1",
            }
        )
        break  # -select_streams v:0 -> first video stream only

    return {
        "streams": streams,
        "format": {"filename": "", "nb_streams": len(streams), "duration": f"{duration:.6f}"},
    }


def main(argv: list[str]) -> int:
    path: str | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in _VALUE_FLAGS and i + 1 < len(argv):
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        path = a
        break
    if not path:
        sys.stderr.write("ffprobe-shim: no input file\n")
        return 1

    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", path], capture_output=True, text=True
    )
    data = parse_report(proc.stderr)
    data["format"]["filename"] = path
    print(json.dumps(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
