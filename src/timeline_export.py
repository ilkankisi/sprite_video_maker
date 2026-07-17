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


def build_extract_audio_command(mp4_path: Path, ogg_path: Path) -> list[str]:
    """MP4'ten sesi OGG (libvorbis) olarak çıkaran FFmpeg komutunu üretir."""
    ffmpeg = find_ffmpeg()
    return [
        ffmpeg, "-y",
        "-i", str(mp4_path),
        "-vn",
        "-c:a", "libvorbis",
        "-v", "error",
        str(ogg_path),
    ]


def extract_preview_audio(mp4_path: Path, ogg_path: Path) -> bool:
    """
    Önizleme MP4'ünün ses izini OGG dosyasına çıkarır.

    Ses izi yoksa veya çıkarma başarısız olursa False döner (dosya üretilmez);
    pygame.mixer.music OGG'de güvenilir seek desteği sunduğu için bu format seçildi.
    """
    ogg_path.unlink(missing_ok=True)
    cmd = build_extract_audio_command(mp4_path, ogg_path)
    result = subprocess.run(
        cmd,
        capture_output=True,
        creationflags=SUBPROCESS_FLAGS,
    )
    if result.returncode != 0 or not ogg_path.exists():
        logger.info(
            "Önizleme sesi çıkarılamadı (ses izi olmayabilir): %s",
            result.stderr.decode(errors="replace")[-200:],
        )
        ogg_path.unlink(missing_ok=True)
        return False
    return True


def build_export_command(
    video_clips: list[TimelineClip],
    audio_clips: list[TimelineClip],
    base_info: MediaInfo,
    output_path: Path,
    *,
    preview: bool = False,
) -> list[str]:
    """
    Çoklu klipli timeline'ı MP4'e çeviren FFmpeg komutunu üretir.

    Videolar hızları setpts ile değiştirilip siyah zemin üzerine kendi
    başlangıç zamanlarında overlay edilir (çakışmadıkları varsayılır).
    Sesler atempo + adelay sonrası amix ile karıştırılır. Çıkış süresi
    -t ile timeline'dan hesaplanır; -shortest kullanılmaz.
    """
    if not video_clips:
        raise ExportError("Export için en az bir video gerekli.")

    ffmpeg = find_ffmpeg()
    total = total_timeline_duration([*video_clips, *audio_clips])
    if total <= 0:
        raise ExportError("Timeline boş; export edilecek içerik yok.")

    fps = base_info.fps or 25.0
    width = base_info.width or 1280
    height = base_info.height or 720
    if preview:
        scale = PREVIEW_HEIGHT / height
        height = PREVIEW_HEIGHT
        width = max(2, int(width * scale) // 2 * 2)

    cmd: list[str] = [ffmpeg, "-y"]
    for clip in (*video_clips, *audio_clips):
        cmd += ["-i", str(clip.file_path)]

    filter_parts: list[str] = []

    # --- Video zinciri: siyah zemin + her klip overlay ---
    filter_parts.append(
        f"color=black:s={width}x{height}:r={fps:.6f}:d={total:.3f}[base0]"
    )
    for index, clip in enumerate(video_clips):
        chain = (
            f"[{index}:v]"
            f"setpts=(PTS-STARTPTS)/{clip.speed:.6f},"
            f"fps={fps:.6f},"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
            f"trim=duration={clip.timeline_duration:.3f},"
            f"setpts=PTS+{clip.timeline_start:.3f}/TB"
            f"[v{index}]"
        )
        filter_parts.append(chain)
        filter_parts.append(
            f"[base{index}][v{index}]overlay=eof_action=pass[base{index + 1}]"
        )
    last_base = f"base{len(video_clips)}"
    filter_parts.append(f"[{last_base}]null[vout]")

    # --- Ses zinciri: her klip atempo+adelay, çoklu ise amix ---
    if audio_clips:
        audio_labels: list[str] = []
        for offset, clip in enumerate(audio_clips):
            input_index = len(video_clips) + offset
            audio_filters = [
                # Kaynak dilimi (bölünmüş klipler dosyanın bir bölümünü çalar).
                f"atrim=start={clip.source_start:.3f}"
                f":duration={clip.source_duration:.3f}",
                "asetpts=PTS-STARTPTS",
                build_atempo_chain(clip.speed),
            ]
            if clip.timeline_start > 0:
                delay_ms = int(round(clip.timeline_start * 1000))
                audio_filters.append(f"adelay={delay_ms}:all=1")
            label = f"a{offset}"
            filter_parts.append(
                f"[{input_index}:a]{','.join(audio_filters)}[{label}]"
            )
            audio_labels.append(f"[{label}]")

        if len(audio_labels) > 1:
            filter_parts.append(
                f"{''.join(audio_labels)}"
                f"amix=inputs={len(audio_labels)}:duration=longest:normalize=0,"
                f"apad[aout]"
            )
        else:
            filter_parts.append(f"{audio_labels[0]}apad[aout]")

    cmd += ["-filter_complex", ";".join(filter_parts)]
    cmd += ["-map", "[vout]"]
    if audio_clips:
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
