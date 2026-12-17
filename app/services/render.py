"""ffmpeg rendering pipeline.

Templates: bold | spotlight | countdown | beforeafter
Output: 1080x1920, H.264 (yuv420p), 15–30s (clamped), +faststart, silent or
mixed royalty-free music from assets/music. Every render is ffprobe-verified.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.config import settings
from app.models import Brief

log = logging.getLogger("render")

W, H = 1080, 1920
FPS = 30
MUSIC_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


class RenderError(RuntimeError):
    pass


@dataclass
class RenderResult:
    video_path: Path
    thumb_path: Path | None
    duration: float
    width: int
    height: int
    workdir: Path


# ---------------------------------------------------------------------------
# Pillow helpers
# ---------------------------------------------------------------------------


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(settings.font, size)


def _wrap(text: str, size: int, max_width: int) -> str:
    font = _font(size)
    lines: list[str] = []
    cur = ""
    for w in text.split():
        trial = f"{cur} {w}".strip()
        if font.getlength(trial) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return "\n".join(lines)


def _drawtext(
    text: str,
    *,
    size: int,
    color: str,
    y_frac: float,
    enable: str | None = None,
    alpha: str | None = None,
    x_expr: str = "(w-text_w)/2",
) -> str:
    """Multi-line text goes through a temp textfile: zero escaping pitfalls."""
    tmp = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
    tmp.write(text)
    tmp.close()
    esc = (
        Path(tmp.name)
        .as_posix()
        .replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace(",", "\\,")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )
    font_esc = Path(settings.font).as_posix().replace(":", r"\:")
    parts = [
        "drawtext",
        f"textfile={esc}",
        f"fontfile={font_esc}",
        f"fontsize={size}",
        f"fontcolor={color}",
        f"x={x_expr}",
        f"y={int(y_frac * H)}",
    ]
    if alpha:
        parts.append(f"alpha='{alpha}'")
    if enable:
        parts.append(f"enable='{enable}'")
    # Filter syntax: name=opt1:opt2:...  (first separator must be '=')
    return parts[0] + "=" + ":".join(parts[1:])


def _fade_alpha(dur: float) -> str:
    return (
        f"if(lt(t,0.6),t/0.6,if(gt(t,{dur - 0.5:.2f}),"
        f"max(0,({dur:.2f}-t)/0.5),1))"
    )


def _pick_music(brief: Brief) -> Path | None:
    files = sorted(
        p for p in settings.music_path.iterdir()
        if p.suffix.lower() in MUSIC_EXTS and p.is_file()
    )
    if not files:
        return None
    seed = hashlib.sha256(f"{brief.id}:{brief.title}".encode()).digest()[0]
    return files[seed % len(files)]


def _make_background(template: str, dest: Path) -> Path:
    """Pre-render a gradient + vignette background with Pillow."""
    schemes = {
        "bold": ((18, 18, 46), (106, 27, 154)),
        "spotlight": ((12, 12, 14), (46, 32, 26)),
        "countdown": ((8, 8, 12), (140, 20, 40)),
        "beforeafter": ((16, 26, 36), (16, 90, 90)),
    }
    top, bottom = schemes.get(template, schemes["bold"])
    img = Image.new("RGB", (W, H))
    # Vertical gradient via per-row fill (fast enough at 1080x1920).
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        e = t * t * (3 - 2 * t)  # smoothstep
        r = int(top[0] + (bottom[0] - top[0]) * e)
        g = int(top[1] + (bottom[1] - top[1]) * e)
        b = int(top[2] + (bottom[2] - top[2]) * e)
        draw.line([(0, y), (W, y)], fill=(r, g, b))
    # Vignette: bright center ellipse mask composited with black edges.
    vig = Image.new("L", (W, H), 190)
    ImageDraw.Draw(vig).ellipse((-W * 0.3, -H * 0.15, W * 1.3, H * 1.15), fill=255)
    black = Image.new("RGB", (W, H), (0, 0, 0))
    img = Image.composite(img, black, vig)
    img.save(dest, "PNG")
    return dest


def _cover_fit(path: Path, w: int, h: int, dest: Path) -> Path:
    img = Image.open(path).convert("RGB")
    scale = max(w / img.width, h / img.height)
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    left = (img.width - w) // 2
    top = (img.height - h) // 2
    img.crop((left, top, left + w, top + h)).save(dest, "PNG")
    return dest


def _contain_fit(path: Path, w: int, h: int, dest: Path) -> Path:
    img = Image.open(path)
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    img.thumbnail((w, h), Image.LANCZOS)
    card = Image.new("RGBA", (w, h), (18, 18, 22, 255))
    card.paste(img, ((w - img.width) // 2, (h - img.height) // 2), img)
    card.convert("RGB").save(dest, "PNG")
    return dest


# ---------------------------------------------------------------------------
# Per-template filter graphs (video only — audio is appended by the caller)
# ---------------------------------------------------------------------------


def _graph_bold(dur: float, brief: Brief, product: Path | None) -> str:
    t = _fade_alpha(dur)
    steps = ["[0:v]format=yuv420p,setsar=1[bg]"]
    last = "bg"
    if product:
        steps.append(
            "[1:v]scale=760:760:force_original_aspect_ratio=decrease,"
            "pad=760:760:(ow-iw)/2:(oh-ih)/2:color=black@0,"
            "format=rgba,fade=t=in:st=0.4:d=0.6:alpha=1[prod]"
        )
        steps.append("[bg][prod]overlay=x=(W-w)/2:y=580:shortest=0,format=yuv420p[base]")
        last = "base"
    body = [_drawtext(_wrap(brief.title, 96, 920), size=96, color="white", y_frac=0.10, alpha=t)]
    if brief.description:
        body.append(
            _drawtext(_wrap(brief.description, 46, 900), size=46, color="0xE0E0E0",
                      y_frac=0.74, alpha=t)
        )
    if brief.price:
        body.append(_drawtext(brief.price, size=80, color="0xFFD54F", y_frac=0.84, alpha=t))
    body.append(
        _drawtext(_wrap(brief.cta or "Link in bio →", 48, 900), size=48,
                  color="0x80DEFF", y_frac=0.91, alpha=t)
    )
    steps.append(f"[{last}]" + ",".join(body) + "[v]")
    return ";".join(steps)


def _graph_spotlight(dur: float, brief: Brief, product: Path | None) -> str:
    t = _fade_alpha(dur)
    steps = ["[0:v]format=yuv420p,setsar=1[bg]"]
    last = "bg"
    if product:
        steps.append(
            "[1:v]scale=880:880:force_original_aspect_ratio=decrease,"
            "pad=880:880:(ow-iw)/2:(oh-ih)/2:color=white,"
            "format=rgba,fade=t=in:st=0.3:d=0.5:alpha=1[prod]"
        )
        steps.append("[bg][prod]overlay=x=(W-w)/2:y=430:shortest=0,format=yuv420p[base]")
        last = "base"
    body = [
        _drawtext(_wrap(brief.title, 88, 920), size=88, color="white", y_frac=0.13, alpha=t)
    ]
    if brief.price:
        body.append(_drawtext(brief.price, size=76, color="0xFFD54F", y_frac=0.75, alpha=t))
    body.append(
        _drawtext(_wrap(brief.cta or "Shop the drop — link in bio", 46, 900), size=46,
                  color="0x80DEFF", y_frac=0.88, alpha=t)
    )
    steps.append(f"[{last}]" + ",".join(body) + "[v]")
    return ";".join(steps)


def _graph_countdown(dur: float, brief: Brief, product: Path | None) -> str:
    """First 3s: 3-2-1 countdown; content fades in after."""
    steps = ["[0:v]format=yuv420p,setsar=1[bg]"]
    last = "bg"
    if product:
        steps.append(
            "[1:v]scale=700:700:force_original_aspect_ratio=decrease,"
            "pad=700:700:(ow-iw)/2:(oh-ih)/2:color=black@0,"
            "format=rgba,fade=t=in:st=3.4:d=0.6:alpha=1[prod]"
        )
        steps.append("[bg][prod]overlay=x=(W-w)/2:y=660:shortest=0,format=yuv420p[base]")
        last = "base"
    body: list[str] = []
    for i, num in enumerate((3, 2, 1)):
        st, en = float(i), float(i + 1)
        alpha = (
            f"if(lt(t,{st}),0,if(lt(t,{st + 0.2}),"
            f"(t-{st})/0.2,if(lt(t,{en - 0.15}),1,"
            f"if(lt(t,{en}),({en}-t)/0.15,0))))"
        )
        body.append(
            _drawtext(str(num), size=520, color="white", y_frac=0.33,
                      enable=f"between(t,{st},{en})", alpha=alpha)
        )
    fi = 3.4
    t2 = (
        f"if(lt(t,{fi}),0,if(lt(t,{fi + 0.6}),(t-{fi})/0.6,"
        f"if(gt(t,{dur - 0.5:.2f}),max(0,({dur:.2f}-t)/0.5),1)))"
    )
    body.append(
        _drawtext(_wrap(brief.title, 96, 920), size=96, color="white", y_frac=0.12, alpha=t2)
    )
    if brief.price:
        body.append(_drawtext(brief.price, size=84, color="0xFFD54F", y_frac=0.80, alpha=t2))
    body.append(
        _drawtext(_wrap(brief.cta or "Order now — link in bio", 48, 900), size=48,
                  color="0x80DEFF", y_frac=0.90, alpha=t2)
    )
    steps.append(f"[{last}]" + ",".join(body) + "[v]")
    return ";".join(steps)


def _graph_beforeafter(dur: float, brief: Brief, product: Path | None) -> str:
    """Wipe reveal from 'before' (dark/desaturated) to 'after' (full color)."""
    t = _fade_alpha(dur)
    wipe_end = max(1.5, min(2.5, dur * 0.25))
    steps = ["[0:v]format=yuv420p,setsar=1[bg]"]
    last = "bg"
    if product:
        steps.append(
            f"[1:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},eq=brightness=-0.18:saturation=0.55,format=yuv420p[before]"
        )
        steps.append(
            f"[1:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},format=yuv420p,"
            f"crop=w='iw*clip(t/{wipe_end:.2f},0,1)':h=ih:x=0:y=0[afterc]"
        )
        steps.append("[bg][before]overlay=0:0:shortest=0[base0]")
        steps.append("[base0][afterc]overlay=0:0:shortest=0,format=yuv420p[base1]")
        steps.append(
            f"[base1]drawbox=x='min(w,w*t/{wipe_end:.2f})':y=0:w=6:h=h:"
            f"color=white@0.9:t=fill,format=yuv420p[base]"
        )
        last = "base"
    body = [
        _drawtext(_wrap(brief.title, 88, 920), size=88, color="white", y_frac=0.12, alpha=t)
    ]
    if brief.price:
        body.append(_drawtext(brief.price, size=76, color="0xFFD54F", y_frac=0.80, alpha=t))
    body.append(
        _drawtext(_wrap(brief.cta or "See the difference — link in bio", 46, 900),
                  size=46, color="0x80DEFF", y_frac=0.90, alpha=t)
    )
    steps.append(f"[{last}]" + ",".join(body) + "[v]")
    return ";".join(steps)


_GRAPHS = {
    "bold": _graph_bold,
    "spotlight": _graph_spotlight,
    "countdown": _graph_countdown,
    "beforeafter": _graph_beforeafter,
}


# ---------------------------------------------------------------------------
# Probe / verify / render
# ---------------------------------------------------------------------------


def probe_video(path: Path) -> tuple[float, int, int]:
    cmd = [
        settings.ffprobe, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-show_entries", "format=duration",
        "-of", "json", str(path),
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RenderError(f"ffprobe failed: {out.stderr.strip()[:500]}")
    data = json.loads(out.stdout or "{}")
    streams = data.get("streams") or [{}]
    fmt = data.get("format") or {}
    return (
        float(fmt.get("duration", 0.0)),
        int(streams[0].get("width", 0)),
        int(streams[0].get("height", 0)),
    )


def verify_render(path: Path, expected_duration: float) -> tuple[float, int, int]:
    duration, width, height = probe_video(path)
    if width != W or height != H:
        raise RenderError(f"Bad resolution {width}x{height}, expected {W}x{H}")
    if duration <= 0:
        raise RenderError("Rendered video has zero duration")
    if duration > settings.reel_max_seconds + 1.5:
        raise RenderError(f"Video too long ({duration:.1f}s > {settings.reel_max_seconds}s)")
    if abs(duration - expected_duration) > 2.0:
        raise RenderError(
            f"Duration {duration:.1f}s deviates from requested {expected_duration}s"
        )
    return duration, width, height


def render_reel(brief: Brief, image_src: Path | None) -> RenderResult:
    """Render a brief to a verified MP4 inside a temp workdir.

    The caller must upload the result to storage and call cleanup(workdir).
    """
    from app.services.validators import clamp_duration

    dur = clamp_duration(brief.duration_seconds)
    template = brief.template if brief.template in _GRAPHS else "bold"
    workdir = Path(tempfile.mkdtemp(prefix=f"render_{brief.id}_"))
    try:
        bg = _make_background(template, workdir / "bg.png")
        product: Path | None = None
        if image_src and image_src.exists():
            if template == "beforeafter":
                product = _cover_fit(image_src, W, H, workdir / "product.png")
            else:
                product = _contain_fit(image_src, 900, 900, workdir / "product.png")

        graph = _GRAPHS[template](dur, brief, product)
        music: Path | None = _pick_music(brief) if brief.music else None

        cmd: list[str] = [
            settings.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-framerate", str(FPS), "-loop", "1", "-t", str(dur), "-i", str(bg),
        ]
        if product:
            cmd += ["-loop", "1", "-t", str(dur), "-i", str(product)]
        if music:
            cmd += ["-stream_loop", "-1", "-t", str(dur), "-i", str(music)]

        if music:
            n_inputs = 1 + (1 if product else 0) + 1
            amix = (
                f"[{n_inputs - 1}:a]atrim=0:{dur},volume=0.45,"
                f"afade=t=out:st={max(0.0, dur - 1.5):.2f}:d=1.5[a]"
            )
            cmd += ["-filter_complex", f"{graph};{amix}", "-map", "[v]", "-map", "[a]"]
            cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "44100"]
        else:
            cmd += ["-filter_complex", graph, "-map", "[v]"]

        cmd += [
            "-c:v", "libx264", "-preset", "medium", "-crf", "23",
            "-pix_fmt", "yuv420p", "-r", str(FPS), "-t", str(dur),
            "-movflags", "+faststart",
        ]
        if not music:
            cmd += ["-an"]

        out_file = workdir / "out.mp4"
        cmd.append(str(out_file))

        log.info("render template=%s dur=%ss product=%s music=%s",
                 template, dur, bool(product), bool(music))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not out_file.exists():
            tail = (proc.stderr or "").strip().splitlines()[-8:]
            raise RenderError("ffmpeg failed:\n" + "\n".join(tail))

        duration, width, height = verify_render(out_file, dur)

        thumb = workdir / "thumb.jpg"
        tproc = subprocess.run(
            [settings.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-ss", "1", "-i", str(out_file), "-frames:v", "1",
             "-vf", "scale=360:640", str(thumb)],
            capture_output=True, text=True, timeout=60,
        )
        return RenderResult(
            video_path=out_file,
            thumb_path=thumb if tproc.returncode == 0 and thumb.exists() else None,
            duration=duration,
            width=width,
            height=height,
            workdir=workdir,
        )
    except subprocess.TimeoutExpired as exc:
        cleanup(workdir)
        raise RenderError("ffmpeg timed out after 600s") from exc
    except Exception:
        cleanup(workdir)
        raise


def cleanup(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()
    except Exception:  # pragma: no cover
        pass
