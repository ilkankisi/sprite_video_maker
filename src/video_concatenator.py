"""Birden fazla videoyu uç uca birleştirme."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from moviepy import VideoFileClip, concatenate_videoclips

from src.video_creator import VideoCreationError

ProgressCallback = Callable[[float, str], None]


def concatenate_videos(
    video_paths: list[Path],
    output_path: Path,
    *,
    match_size: bool = True,
    progress: Optional[ProgressCallback] = None,
) -> Path:
    """
    Videoları sırayla uç uca birleştirir.

    match_size=True ise tüm klipler ilk videonun boyutuna ölçeklenir.
    """
    if len(video_paths) < 2:
        raise VideoCreationError("Birleştirmek için en az iki video gerekli.")

    def report(value: float, message: str) -> None:
        if progress is not None:
            progress(value, message)

    clips: list[VideoFileClip] = []
    final = None

    try:
        report(0.05, "Videolar yükleniyor...")
        for index, path in enumerate(video_paths, start=1):
            if not path.exists():
                raise VideoCreationError(f"Video bulunamadı: {path}")
            clip = VideoFileClip(str(path))
            clips.append(clip)
            report(
                0.05 + 0.25 * index / len(video_paths),
                f"Yüklendi ({index}/{len(video_paths)}): {path.name}",
            )

        target_size = (clips[0].w, clips[0].h)
        target_fps = float(clips[0].fps or 25.0)

        prepared: list[VideoFileClip] = []
        for index, clip in enumerate(clips, start=1):
            current = clip
            if match_size and (clip.w, clip.h) != target_size:
                current = clip.resized(new_size=target_size)
            prepared.append(current)
            report(
                0.35 + 0.15 * index / len(clips),
                f"Hazırlandı ({index}/{len(clips)})",
            )

        report(0.55, "Videolar birleştiriliyor...")
        final = concatenate_videoclips(prepared, method="compose")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        report(0.70, "MP4 yazılıyor...")
        final.write_videofile(
            str(output_path),
            codec="libx264",
            audio=False,
            fps=target_fps,
            ffmpeg_params=["-pix_fmt", "yuv420p", "-r", str(int(round(target_fps)))],
            logger=None,
        )
        report(1.0, "Tamamlandı.")
        return output_path
    except VideoCreationError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise VideoCreationError(f"Videolar birleştirilemedi: {exc}") from exc
    finally:
        if final is not None:
            try:
                final.close()
            except Exception:  # noqa: BLE001
                pass
        for clip in clips:
            try:
                clip.close()
            except Exception:  # noqa: BLE001
                pass
