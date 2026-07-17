"""FFmpeg / FFprobe bulma ve medya metadata okuma yardımcıları."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = PROJECT_ROOT / "tools"

# Windows'ta subprocess çağrılarında konsol penceresi açılmasın.
SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class FFmpegNotFoundError(Exception):
    """FFmpeg veya FFprobe bulunamadığında fırlatılır."""


class MediaProbeError(Exception):
    """Medya dosyası metadata'sı okunamadığında fırlatılır."""


@dataclass
class MediaInfo:
    """FFprobe ile okunan temel medya bilgileri."""

    duration: float
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    sample_rate: Optional[int] = None
    channels: Optional[int] = None
    has_video: bool = False
    has_audio: bool = False


def _find_tool(name: str) -> Optional[str]:
    """Önce PATH, sonra tools/ klasöründe arar."""
    found = shutil.which(name)
    if found:
        return found

    exe_name = f"{name}.exe" if sys.platform == "win32" else name
    local = TOOLS_DIR / exe_name
    if local.exists():
        return str(local)
    return None


def find_ffmpeg() -> str:
    """FFmpeg yürütülebilir yolunu döndürür; bulunamazsa hata fırlatır."""
    found = _find_tool("ffmpeg")
    if found:
        return found

    # Son çare: imageio-ffmpeg paketi ile gelen ffmpeg.
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001
        raise FFmpegNotFoundError(
            "FFmpeg bulunamadı. PATH'e ekleyin veya tools/ klasörüne koyun."
        ) from exc


def find_ffprobe() -> Optional[str]:
    """FFprobe yürütülebilir yolunu döndürür; bulunamazsa None."""
    return _find_tool("ffprobe")


def _parse_fps(rate: str) -> Optional[float]:
    """FFprobe'un '30000/1001' biçimindeki fps değerini çözer."""
    try:
        if "/" in rate:
            num, den = rate.split("/", 1)
            den_val = float(den)
            if den_val == 0:
                return None
            return float(num) / den_val
        return float(rate)
    except ValueError:
        return None


def _probe_with_ffprobe(ffprobe: str, path: Path) -> MediaInfo:
    cmd = [
        ffprobe,
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        creationflags=SUBPROCESS_FLAGS,
    )
    if result.returncode != 0:
        raise MediaProbeError(f"FFprobe hatası: {result.stderr.strip()[:400]}")

    data = json.loads(result.stdout)
    fmt = data.get("format", {})
    duration = float(fmt.get("duration", 0.0) or 0.0)

    info = MediaInfo(duration=duration)
    for stream in data.get("streams", []):
        codec_type = stream.get("codec_type")
        if codec_type == "video" and not info.has_video:
            info.has_video = True
            info.width = stream.get("width")
            info.height = stream.get("height")
            rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or ""
            info.fps = _parse_fps(rate)
            if duration <= 0:
                stream_duration = stream.get("duration")
                if stream_duration:
                    info.duration = float(stream_duration)
        elif codec_type == "audio" and not info.has_audio:
            info.has_audio = True
            try:
                info.sample_rate = int(stream.get("sample_rate", 0)) or None
            except (TypeError, ValueError):
                info.sample_rate = None
            info.channels = stream.get("channels")
    return info


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_SIZE_RE = re.compile(r"Video:.*?\s(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
_SAMPLE_RATE_RE = re.compile(r"(\d+)\s*Hz")


def _probe_with_ffmpeg(ffmpeg: str, path: Path) -> MediaInfo:
    """FFprobe yoksa `ffmpeg -i` stderr çıktısından metadata ayrıştırır."""
    result = subprocess.run(
        [ffmpeg, "-i", str(path)],
        capture_output=True,
        text=True,
        creationflags=SUBPROCESS_FLAGS,
    )
    stderr = result.stderr or ""
    match = _DURATION_RE.search(stderr)
    if not match:
        raise MediaProbeError(f"Medya süresi okunamadı: {path.name}")

    hours, minutes, seconds = match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    info = MediaInfo(
        duration=duration,
        has_video="Video:" in stderr,
        has_audio="Audio:" in stderr,
    )
    if info.has_video:
        size_match = _VIDEO_SIZE_RE.search(stderr)
        if size_match:
            info.width = int(size_match.group(1))
            info.height = int(size_match.group(2))
        fps_match = _FPS_RE.search(stderr)
        if fps_match:
            info.fps = float(fps_match.group(1))
    if info.has_audio:
        rate_match = _SAMPLE_RATE_RE.search(stderr)
        if rate_match:
            info.sample_rate = int(rate_match.group(1))
    return info


def probe_media(path: Path) -> MediaInfo:
    """
    Medya dosyasının süre / çözünürlük / fps / ses bilgilerini okur.

    FFprobe varsa onu, yoksa ffmpeg stderr ayrıştırmasını kullanır.
    """
    if not path.exists():
        raise MediaProbeError(f"Dosya bulunamadı: {path}")

    ffprobe = find_ffprobe()
    if ffprobe:
        try:
            return _probe_with_ffprobe(ffprobe, path)
        except (MediaProbeError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("FFprobe başarısız, ffmpeg'e düşülüyor: %s", exc)

    ffmpeg = find_ffmpeg()
    return _probe_with_ffmpeg(ffmpeg, path)
