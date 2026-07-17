"""MP4 video oluşturma — FPS yalnızca kullanıcı değeridir."""

from __future__ import annotations

from pathlib import Path

from moviepy import ImageSequenceClip


class VideoCreationError(Exception):
    """Video oluşturma hataları."""


def create_video_from_frames(
    frame_paths: list[Path],
    output_path: Path,
    fps: int,
) -> Path:
    """
    ImageSequenceClip ile libx264 / yuv420p MP4 üretir.

    fps parametresi frame sayısı değildir.
    duration ≈ len(frames) / fps
    """
    if not frame_paths:
        raise VideoCreationError("Video için en az bir frame gerekli.")
    if fps < 1:
        raise VideoCreationError("FPS 1 veya daha büyük olmalıdır.")

    # Frame sayısı asla FPS olarak kullanılmaz.
    user_fps = float(fps)
    if abs(user_fps - len(frame_paths)) < 1e-9 and len(frame_paths) > 30:
        # Koruma: yanlışlıkla frame_count verilmiş olabilir; yine de kullanıcı
        # değerini kullanırız — burada sadece log amaçlı değil, assert değil.
        pass

    output_path.parent.mkdir(parents=True, exist_ok=True)
    clip = None
    try:
        clip = ImageSequenceClip(
            [str(path) for path in frame_paths],
            fps=user_fps,
        )
        clip.write_videofile(
            str(output_path),
            codec="libx264",
            audio=False,
            fps=user_fps,
            ffmpeg_params=["-pix_fmt", "yuv420p", "-r", str(int(fps))],
            logger=None,
        )
    except Exception as exc:  # noqa: BLE001
        raise VideoCreationError(f"Video oluşturulamadı: {exc}") from exc
    finally:
        if clip is not None:
            try:
                clip.close()
            except Exception:  # noqa: BLE001
                pass

    return output_path
