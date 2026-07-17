"""Video sonrası metadata doğrulama raporu."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from src.config import DURATION_TOLERANCE, FPS_TOLERANCE


@dataclass
class ValidationCheck:
    label: str
    passed: bool
    detail: str


@dataclass
class ValidationReport:
    checks: list[ValidationCheck] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def as_text(self) -> str:
        parts = ["Validation Report", ""]
        parts.extend(self.lines)
        parts.append("")
        for check in self.checks:
            mark = "PASS" if check.passed else "FAIL"
            parts.append(f"[{mark}] {check.label}: {check.detail}")
        summary = "PASS" if self.all_passed else "FAIL"
        parts.append("")
        parts.append(f"Overall: {summary}")
        return "\n".join(parts)


def _probe_video(video_path: Path) -> tuple[Optional[float], Optional[tuple[int, int]], Optional[float], Optional[int]]:
    """Gerçek MP4 metadata: fps, size, duration, approx frame count."""
    try:
        from moviepy import VideoFileClip
    except ImportError:
        return None, None, None, None

    clip = None
    try:
        clip = VideoFileClip(str(video_path))
        fps = float(clip.fps) if clip.fps else None
        size = (int(clip.w), int(clip.h)) if clip.w and clip.h else None
        duration = float(clip.duration) if clip.duration else None
        n_frames = int(round(duration * fps)) if duration and fps else None
        return fps, size, duration, n_frames
    except Exception:  # noqa: BLE001
        return None, None, None, None
    finally:
        if clip is not None:
            try:
                clip.close()
            except Exception:  # noqa: BLE001
                pass


def build_validation_report(
    *,
    actual_sprite_width: int,
    actual_sprite_height: int,
    expected_sprite_width: int,
    expected_sprite_height: int,
    actual_cell_width: int,
    actual_cell_height: int,
    expected_cell_width: int,
    expected_cell_height: int,
    rows: int,
    columns: int,
    expected_frame_count: int,
    expected_video_width: int,
    expected_video_height: int,
    expected_fps: int,
    expected_duration: float,
    video_path: Path,
    last_frame_path: Optional[Path],
    diagnostic_dir: Optional[Path],
    expect_last_frame: bool,
    expect_diagnostic: bool,
) -> ValidationReport:
    """Gerçek dosya metadata'sına göre rapor üretir."""
    report = ValidationReport()

    report.lines.extend(
        [
            "Sprite:",
            f"- Actual Sprite Width: {actual_sprite_width}",
            f"- Actual Sprite Height: {actual_sprite_height}",
            f"- Expected Sprite Width: {expected_sprite_width}",
            f"- Expected Sprite Height: {expected_sprite_height}",
            f"- Actual Cell Width: {actual_cell_width}",
            f"- Actual Cell Height: {actual_cell_height}",
            f"- Expected Cell Width: {expected_cell_width}",
            f"- Expected Cell Height: {expected_cell_height}",
            f"- Rows: {rows}",
            f"- Columns: {columns}",
            f"- Frame Count: {expected_frame_count}",
            "",
        ]
    )

    video_ok = video_path.exists() and video_path.stat().st_size > 0
    fps_actual, size_actual, duration_actual, frames_actual = (
        _probe_video(video_path) if video_ok else (None, None, None, None)
    )

    report.lines.extend(
        [
            "Video:",
            f"- Actual Video Width: {size_actual[0] if size_actual else '—'}",
            f"- Actual Video Height: {size_actual[1] if size_actual else '—'}",
            f"- Expected Video Width: {expected_video_width}",
            f"- Expected Video Height: {expected_video_height}",
            f"- Actual FPS: {fps_actual if fps_actual is not None else '—'}",
            f"- Expected FPS: {expected_fps}",
            f"- Actual Duration: {duration_actual if duration_actual is not None else '—'}",
            f"- Expected Duration: {expected_duration:.2f}",
            f"- Actual Frame Count: {frames_actual if frames_actual is not None else '—'}",
            f"- Expected Frame Count: {expected_frame_count}",
            "",
            "Dosyalar:",
            f"- MP4 created: {'yes' if video_ok else 'no'}",
            f"- Last frame created: {'yes' if last_frame_path and last_frame_path.exists() else 'no'}",
            f"- Diagnostic frames created: {'yes' if diagnostic_dir and diagnostic_dir.exists() else 'no'}",
        ]
    )

    report.checks.append(
        ValidationCheck(
            "MP4 created",
            video_ok,
            str(video_path) if video_ok else "missing",
        )
    )

    size_ok = size_actual == (expected_video_width, expected_video_height)
    report.checks.append(
        ValidationCheck(
            "Video resolution",
            bool(size_ok),
            f"actual={size_actual}, expected=({expected_video_width}, {expected_video_height})",
        )
    )

    fps_ok = fps_actual is not None and abs(fps_actual - expected_fps) <= FPS_TOLERANCE
    report.checks.append(
        ValidationCheck(
            "FPS",
            bool(fps_ok),
            f"actual={fps_actual}, expected={expected_fps}",
        )
    )

    duration_ok = (
        duration_actual is not None
        and abs(duration_actual - expected_duration) <= DURATION_TOLERANCE
    )
    report.checks.append(
        ValidationCheck(
            "Duration",
            bool(duration_ok),
            f"actual={duration_actual}, expected={expected_duration:.2f}",
        )
    )

    frames_ok = (
        frames_actual is not None
        and abs(frames_actual - expected_frame_count) <= 1
    )
    report.checks.append(
        ValidationCheck(
            "Frame count",
            bool(frames_ok),
            f"actual={frames_actual}, expected={expected_frame_count}",
        )
    )

    if expect_last_frame:
        last_ok = last_frame_path is not None and last_frame_path.exists()
        report.checks.append(
            ValidationCheck(
                "Last frame created",
                last_ok,
                str(last_frame_path) if last_ok else "missing",
            )
        )

    if expect_diagnostic:
        diag_ok = False
        if diagnostic_dir and diagnostic_dir.exists():
            count = len(list(diagnostic_dir.glob("frame_*.png")))
            diag_ok = count == expected_frame_count
            detail = f"{count} files in {diagnostic_dir}"
        else:
            detail = "missing"
        report.checks.append(
            ValidationCheck("Diagnostic frames created", diag_ok, detail)
        )

    return report
