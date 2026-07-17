"""Sprite → dosyalara böl → dosyalardan video birleştir."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from src.config import DEFAULT_SPLIT_MODE
from src.file_utils import clear_directory, ensure_directory, sanitize_stem
from src.frame_scaler import (
    even_floor_dimensions,
    normalize_frames_to_video_size,
    trim_white_borders,
)
from src.sprite_processor import (
    SpriteInspection,
    SpriteLayout,
    SpriteProcessingError,
    create_debug_grid,
    inspect_sprite_sheet,
    load_sprite_sheet,
    save_frames,
    save_last_frame,
    split_sprite_sheet,
)
from src.validator import ValidationReport, build_validation_report
from src.video_creator import create_video_from_frames

ProgressCallback = Callable[[float, str], None]


@dataclass
class PipelineRequest:
    sprite_path: Path
    columns: int
    rows: int
    fps: int
    filename: str
    output_dir: Path
    temp_root: Path
    save_last: bool
    save_debug_grid: bool
    split_mode: str = DEFAULT_SPLIT_MODE
    # Bilgi alanları (crop'u etkilemez).
    frame_width: int = 0
    frame_height: int = 0


@dataclass
class PipelineResult:
    video_path: Path
    last_frame_path: Optional[Path]
    output_dir: Path
    frames_dir: Path
    diagnostic_dir: Optional[Path]
    debug_grid_path: Optional[Path]
    frame_count: int
    fps: int
    video_size: tuple[int, int]
    inspection: SpriteInspection
    validation: ValidationReport


def _load_frames_from_disk(frame_paths: list[Path]) -> list[Image.Image]:
    """Kaydedilmiş frame dosyalarını sırayla yükler."""
    frames: list[Image.Image] = []
    for path in frame_paths:
        if not path.exists():
            raise SpriteProcessingError(f"Frame dosyası bulunamadı: {path}")
        image = Image.open(path)
        image.load()
        frames.append(image.convert("RGBA"))
    return frames


def run_pipeline(
    request: PipelineRequest,
    progress: Optional[ProgressCallback] = None,
) -> PipelineResult:
    """
    1) Sheet'i kolon/satıra göre kes
    2) Her parçayı diskte frame_XXX.png olarak sakla
    3) Videoyu yalnızca bu dosyalardan birleştir
    """

    def report(value: float, message: str) -> None:
        if progress is not None:
            progress(value, message)

    if request.columns < 1 or request.rows < 1:
        raise SpriteProcessingError("Satır ve sütun 1 veya daha büyük olmalıdır.")
    if request.fps < 1:
        raise SpriteProcessingError("FPS 1 veya daha büyük olmalıdır.")

    sheet = load_sprite_sheet(request.sprite_path)
    detected_w = max(1, int(round(sheet.width / request.columns)))
    detected_h = max(1, int(round(sheet.height / request.rows)))

    info_w = request.frame_width if request.frame_width > 0 else detected_w
    info_h = request.frame_height if request.frame_height > 0 else detected_h

    layout = SpriteLayout(
        frame_width=info_w,
        frame_height=info_h,
        columns=request.columns,
        rows=request.rows,
    )

    report(0.05, "Sprite sheet okunuyor...")
    inspection = inspect_sprite_sheet(request.sprite_path, layout)

    expected_frames = request.columns * request.rows
    expected_duration = expected_frames / float(request.fps)
    stem = sanitize_stem(request.filename)
    frames_dir = ensure_directory(request.output_dir / f"{stem}_frames")
    video_path = request.output_dir / request.filename

    report(
        0.15,
        f"Hücrelere bölünüyor ({sheet.width}÷{request.columns} × "
        f"{sheet.height}÷{request.rows})...",
    )
    split = split_sprite_sheet(
        request.sprite_path,
        columns=request.columns,
        rows=request.rows,
        split_mode=request.split_mode,
    )
    method_label = (
        "grid çizgileri (hibrit olabilir)"
        if split.split_method == "grid_lines"
        else "eşit bölme"
    )
    report(0.22, f"Crop yöntemi: {method_label}")
    if len(split.frames) != expected_frames:
        raise SpriteProcessingError(
            f"Frame count mismatch: got {len(split.frames)}, expected {expected_frames}."
        )

    report(0.26, "Beyaz kenar kalıntıları temizleniyor...")
    trimmed = [trim_white_borders(frame) for frame in split.frames]

    # Codec için ortak çift boyut; beyaz padding yerine merkez kırpma.
    video_w = min(frame.width for frame in trimmed)
    video_h = min(frame.height for frame in trimmed)
    even_w, even_h = even_floor_dimensions((video_w, video_h))

    report(0.30, f"Parçalar dosyaya yazılıyor → {frames_dir.name}/...")
    clear_directory(frames_dir)
    normalized = normalize_frames_to_video_size(trimmed, (even_w, even_h))
    frame_paths = save_frames(normalized, frames_dir)
    if len(frame_paths) != expected_frames:
        raise SpriteProcessingError(
            f"Diskteki frame sayısı hatalı: {len(frame_paths)} != {expected_frames}."
        )

    debug_grid_path: Optional[Path] = None
    if request.save_debug_grid:
        report(0.40, "debug_grid.png oluşturuluyor...")
        debug_grid_path = create_debug_grid(
            request.sprite_path,
            split.rects,
            request.output_dir / "debug_grid.png",
        )

    # Videoyu diskteki parçalardan oluştur (yeniden crop yok).
    report(0.50, "Diskteki frame dosyaları doğrulanıyor...")
    for path in frame_paths:
        with Image.open(path) as img:
            if img.size != (even_w, even_h):
                raise SpriteProcessingError(
                    f"{path.name} boyutu {img.size}, beklenen {(even_w, even_h)}."
                )

    report(
        0.65,
        f"Video birleştiriliyor ({request.fps} FPS, {len(frame_paths)} dosya)...",
    )
    create_video_from_frames(frame_paths, video_path, fps=request.fps)

    last_frame_path: Optional[Path] = None
    if request.save_last:
        report(0.82, "Son frame kaydediliyor...")
        last_frame_path = request.output_dir / f"{stem}_last_frame.png"
        # Son dosya ile birebir aynı içerik.
        last_src = _load_frames_from_disk([frame_paths[-1]])[0]
        save_last_frame(last_src, last_frame_path)

    report(0.92, "Validation Report hazırlanıyor...")
    validation = build_validation_report(
        actual_sprite_width=sheet.width,
        actual_sprite_height=sheet.height,
        expected_sprite_width=layout.expected_sprite_width,
        expected_sprite_height=layout.expected_sprite_height,
        actual_cell_width=video_w,
        actual_cell_height=video_h,
        expected_cell_width=detected_w,
        expected_cell_height=detected_h,
        rows=request.rows,
        columns=request.columns,
        expected_frame_count=expected_frames,
        expected_video_width=even_w,
        expected_video_height=even_h,
        expected_fps=request.fps,
        expected_duration=expected_duration,
        video_path=video_path,
        last_frame_path=last_frame_path,
        diagnostic_dir=frames_dir,
        expect_last_frame=request.save_last,
        expect_diagnostic=True,
    )

    report(1.0, "Tamamlandı.")
    return PipelineResult(
        video_path=video_path,
        last_frame_path=last_frame_path,
        output_dir=request.output_dir,
        frames_dir=frames_dir,
        diagnostic_dir=frames_dir,
        debug_grid_path=debug_grid_path,
        frame_count=expected_frames,
        fps=request.fps,
        video_size=(even_w, even_h),
        inspection=inspection,
        validation=validation,
    )
