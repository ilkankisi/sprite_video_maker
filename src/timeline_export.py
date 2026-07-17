"""Timeline'ı MP4'e dönüştüren FFmpeg komutu ve export worker'ı."""

from __future__ import annotations

import logging
import subprocess
import threading
from pathlib import Path
from typing import Callable, Optional

from src.ffmpeg_utils import SUBPROCESS_FLAGS, MediaInfo, find_ffmpeg
from src.timeline_models import (
    TimelineClip,
    build_atempo_chain,
    total_timeline_duration,
)

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[float, str], None]

PREVIEW_HEIGHT = 480


class ExportError(Exception):
    """Export sırasında oluşan hatalar."""


def build_export_command(
    video: TimelineClip,
    audio: Optional[TimelineClip],
    video_info: MediaInfo,
    output_path: Path,
    *,
    preview: bool = False,
) -> list[str]:
    """
    Timeline'ı MP4'e çeviren FFmpeg komutunu üretir.

    Video hızı setpts, ses hızı atempo zinciri ile değişir; başlangıç
    offset'leri videoda siyah kare (tpad), seste sessizlik (adelay) ekler.
    Çıkış süresi -t ile timeline'dan hesaplanır; -shortest kullanılmaz.
    """
    ffmpeg = find_ffmpeg()
    total = total_timeline_duration(video, audio)
    if total <= 0:
        raise ExportError("Timeline boş; export edilecek içerik yok.")

    fps = video_info.fps or 25.0

    cmd: list[str] = [ffmpeg, "-y", "-i", str(video.file_path)]
    if audio is not None:
        cmd += ["-i", str(audio.file_path)]

    # --- Video zinciri ---
    video_filters = [f"setpts=(PTS-STARTPTS)/{video.speed:.6f}", f"fps={fps:.6f}"]
    if preview:
        video_filters.append(f"scale=-2:{PREVIEW_HEIGHT}")
    if video.timeline_start > 0:
        video_filters.append(
            f"tpad=start_duration={video.timeline_start:.3f}"
            f":start_mode=add:color=black"
        )
    end_gap = total - video.timeline_end
    if end_gap > 0.001:
        video_filters.append(
            f"tpad=stop_duration={end_gap:.3f}:stop_mode=add:color=black"
        )
    filter_parts = [f"[0:v]{','.join(video_filters)}[vout]"]

    # --- Ses zinciri ---
    if audio is not None:
        audio_filters = [build_atempo_chain(audio.speed)]
        if audio.timeline_start > 0:
            delay_ms = int(round(audio.timeline_start * 1000))
            audio_filters.append(f"adelay={delay_ms}:all=1")
        audio_filters.append("apad")
        filter_parts.append(f"[1:a]{','.join(audio_filters)}[aout]")

    cmd += ["-filter_complex", ";".join(filter_parts)]
    cmd += ["-map", "[vout]"]
    if audio is not None:
        cmd += ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-an"]

    cmd += [
        "-c:v", "libx264",
        "-crf", "30" if preview else "18",
        "-preset", "ultrafast" if preview else "medium",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        "-t", f"{total:.3f}",
        "-progress", "pipe:1",
        "-nostats",
        "-v", "error",
        str(output_path),
    ]
    return cmd


def run_export(
    cmd: list[str],
    total_duration: float,
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> None:
    """
    FFmpeg komutunu çalıştırır, `-progress pipe:1` çıktısından yüzde bildirir.

    İptal edilirse process sonlandırılır ve ExportError fırlatılır.
    """
    logger.info("FFmpeg komutu: %s", " ".join(cmd))
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=SUBPROCESS_FLAGS,
    )

    error_lines: list[str] = []
    try:
        assert process.stdout is not None
        for line in process.stdout:
            if cancel_event.is_set():
                process.kill()
                process.wait()
                raise ExportError("Export iptal edildi.")

            line = line.strip()
            if not line:
                continue
            if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                try:
                    current = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                if total_duration > 0:
                    ratio = min(1.0, max(0.0, current / total_duration))
                    progress_cb(ratio, f"İşleniyor... %{ratio * 100:.0f}")
            elif "=" not in line:
                # progress anahtar=değer satırı değilse hata/log satırıdır.
                error_lines.append(line)
                if len(error_lines) > 50:
                    error_lines.pop(0)

        return_code = process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()

    if cancel_event.is_set():
        raise ExportError("Export iptal edildi.")
    if return_code != 0:
        detail = "\n".join(error_lines[-15:]) or "FFmpeg bilinmeyen bir hata verdi."
        raise ExportError(f"FFmpeg hata kodu {return_code}:\n{detail}")

    progress_cb(1.0, "Tamamlandı.")
