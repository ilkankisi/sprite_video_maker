"""Sprite sheet yükleme, doğrulama ve hibrit hücre crop."""

from __future__ import annotations

import itertools
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from src.config import (
    ASPECT_RATIO_TOLERANCE,
    GRID_LINE_MAX_COLOR_DELTA,
    GRID_LINE_MIN_FRACTION,
    GRID_LINE_WHITE_MIN,
    SPLIT_MODE_AUTO,
    SPLIT_MODE_EQUAL,
    SPLIT_MODE_GRID_LINES,
)

logger = logging.getLogger(__name__)


class SpriteProcessingError(Exception):
    """Sprite işleme hataları."""


@dataclass
class SpriteLayout:
    """Kullanıcının beklediği layout."""

    frame_width: int
    frame_height: int
    columns: int
    rows: int

    @property
    def expected_sprite_width(self) -> int:
        return self.frame_width * self.columns

    @property
    def expected_sprite_height(self) -> int:
        return self.frame_height * self.rows

    @property
    def expected_frame_count(self) -> int:
        return self.columns * self.rows


@dataclass
class SpriteInspection:
    """Yüklenen sprite sheet ölçümleri."""

    path: Path
    width: int
    height: int
    columns: int
    rows: int
    expected_width: int
    expected_height: int
    expected_cell_width: int
    expected_cell_height: int
    actual_cell_width: float
    actual_cell_height: float
    size_matches: bool
    aspect_ok: bool
    aspect_delta: float

    @property
    def integer_cell_width(self) -> int:
        return int(round(self.width / self.columns))

    @property
    def integer_cell_height(self) -> int:
        return int(round(self.height / self.rows))


@dataclass(frozen=True)
class CropRect:
    """Tek hücrenin crop dikdörtgeni."""

    index: int
    row: int
    col: int
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


@dataclass
class SplitResult:
    """Sprite bölme sonucu."""

    frames: list[Image.Image]
    rects: list[CropRect]
    sheet_width: int
    sheet_height: int
    columns: int
    rows: int
    split_method: str  # "grid_lines" | "equal"


@dataclass(frozen=True)
class GridDetection:
    """Otomatik grid tespiti sonucu."""

    columns: int
    rows: int
    cell_width: int
    cell_height: int
    method: str  # "lines" | "edges" | "hybrid"


def load_sprite_sheet(image_path: Path) -> Image.Image:
    """Sprite sheet görselini yükler."""
    try:
        image = Image.open(image_path)
        image.load()
        return image.convert("RGBA")
    except FileNotFoundError as exc:
        raise SpriteProcessingError(f"Dosya bulunamadı: {image_path}") from exc
    except UnidentifiedImageError as exc:
        raise SpriteProcessingError(
            "Seçilen dosya geçerli bir görsel değil veya bozulmuş."
        ) from exc
    except OSError as exc:
        raise SpriteProcessingError(f"Görsel açılamadı: {exc}") from exc


def inspect_sprite_sheet(
    image_path: Path,
    layout: SpriteLayout,
) -> SpriteInspection:
    """Sprite boyutunu beklenen layout ile karşılaştırır."""
    if layout.columns < 1 or layout.rows < 1:
        raise SpriteProcessingError("Satır ve sütun 1 veya daha büyük olmalıdır.")
    if layout.frame_width < 1 or layout.frame_height < 1:
        raise SpriteProcessingError("Frame boyutu 1 veya daha büyük olmalıdır.")

    image = load_sprite_sheet(image_path)
    actual_cell_w = image.width / layout.columns
    actual_cell_h = image.height / layout.rows

    expected_ratio = layout.frame_width / layout.frame_height
    actual_ratio = actual_cell_w / actual_cell_h if actual_cell_h else 0.0
    aspect_delta = (
        abs(expected_ratio - actual_ratio) / expected_ratio if expected_ratio else 1.0
    )

    size_matches = (
        image.width == layout.expected_sprite_width
        and image.height == layout.expected_sprite_height
    )

    return SpriteInspection(
        path=image_path,
        width=image.width,
        height=image.height,
        columns=layout.columns,
        rows=layout.rows,
        expected_width=layout.expected_sprite_width,
        expected_height=layout.expected_sprite_height,
        expected_cell_width=layout.frame_width,
        expected_cell_height=layout.frame_height,
        actual_cell_width=actual_cell_w,
        actual_cell_height=actual_cell_h,
        size_matches=size_matches,
        aspect_ok=aspect_delta <= ASPECT_RATIO_TOLERANCE,
        aspect_delta=aspect_delta,
    )


def compute_cell_rects(
    sheet_width: int,
    sheet_height: int,
    columns: int,
    rows: int,
) -> list[CropRect]:
    """
    Yalnızca matematiksel hücre sınırları:

    cell_width = image.width / columns
    cell_height = image.height / rows
    left/right/top/bottom = round(...)
    """
    if columns < 1 or rows < 1:
        raise SpriteProcessingError("Satır ve sütun 1 veya daha büyük olmalıdır.")

    cell_width = sheet_width / columns
    cell_height = sheet_height / rows
    rects: list[CropRect] = []
    index = 0

    for row in range(rows):
        for col in range(columns):
            index += 1
            left = round(col * cell_width)
            right = round((col + 1) * cell_width)
            top = round(row * cell_height)
            bottom = round((row + 1) * cell_height)
            rects.append(
                CropRect(
                    index=index,
                    row=row,
                    col=col,
                    left=left,
                    top=top,
                    right=right,
                    bottom=bottom,
                )
            )

    return rects


def _white_pixel_mask(rgb: np.ndarray) -> np.ndarray:
    """Açık gri/beyaz grid çizgisi piksellerini işaretler."""
    r = rgb[:, :, 0].astype(np.int16)
    g = rgb[:, :, 1].astype(np.int16)
    b = rgb[:, :, 2].astype(np.int16)
    lum = (r + g + b) / 3.0
    spread = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    return (lum >= GRID_LINE_WHITE_MIN) & (spread <= GRID_LINE_MAX_COLOR_DELTA)


def _line_profile(mask: np.ndarray, axis: int) -> np.ndarray:
    """Eksen boyunca beyaz piksel oranı (0..1)."""
    return mask.mean(axis=axis)


def _find_line_runs(profile: np.ndarray) -> list[tuple[int, int, float]]:
    """Eşik üstü ardışık bölgeleri (start, end_exclusive, peak) döner."""
    runs: list[tuple[int, int, float]] = []
    start: int | None = None
    peak = 0.0

    for index, value in enumerate(profile):
        if value >= GRID_LINE_MIN_FRACTION:
            if start is None:
                start = index
                peak = float(value)
            else:
                peak = max(peak, float(value))
        elif start is not None:
            runs.append((start, index, peak))
            start = None
            peak = 0.0

    if start is not None:
        runs.append((start, len(profile), peak))

    return _merge_nearby_runs(runs)


def _merge_nearby_runs(
    runs: list[tuple[int, int, float]],
    *,
    max_gap: int = 3,
) -> list[tuple[int, int, float]]:
    """
    Kalın grid çizgisinin ikiye bölünmüş koşularını birleştirir.

    Örn. (167,171) + (172,175) → (167,175)
    """
    if not runs:
        return []

    merged: list[tuple[int, int, float]] = [runs[0]]
    for start, end, peak in runs[1:]:
        prev_start, prev_end, prev_peak = merged[-1]
        if start - prev_end <= max_gap:
            merged[-1] = (prev_start, end, max(prev_peak, peak))
        else:
            merged.append((start, end, peak))
    return merged


def _runs_to_separators(
    runs: list[tuple[int, int, float]],
) -> list[tuple[int, int]]:
    """Çizgi koşularından (center, half_thickness) listesi üretir."""
    separators: list[tuple[int, int]] = []
    for start, end, _peak in runs:
        center = (start + end - 1) // 2
        half_thickness = max(1, (end - start + 1) // 2)
        separators.append((center, half_thickness))
    return separators


def _ideal_separator_positions(
    dimension_size: int,
    count: int,
    *,
    include_borders: bool,
) -> list[float]:
    """Beklenen ayırıcı konumları (iç veya kenar dahil)."""
    if include_borders:
        if count < 2:
            return []
        return [dimension_size * index / (count - 1) for index in range(count)]
    return [dimension_size * index / (count + 1) for index in range(1, count + 1)]


def _separator_selection_score(
    separators: list[tuple[int, int]],
    dimension_size: int,
    *,
    include_borders: bool,
) -> float:
    """Düşük skor = beklenen konumlara daha yakın."""
    positions = sorted(center for center, _half in separators)
    ideals = _ideal_separator_positions(
        dimension_size,
        len(positions),
        include_borders=include_borders,
    )
    if len(ideals) != len(positions):
        return float("inf")
    return float(sum((pos - ideal) ** 2 for pos, ideal in zip(positions, ideals)))


def _select_separators(
    candidates: list[tuple[int, int]],
    expected_count: int,
    dimension_size: int,
    *,
    include_borders: bool,
) -> list[tuple[int, int]] | None:
    """Beklenen sayıda en uygun çizgiyi seçer."""
    if len(candidates) < expected_count:
        return None
    if len(candidates) == expected_count:
        return sorted(candidates, key=lambda item: item[0])

    best: list[tuple[int, int]] | None = None
    best_score = float("inf")
    for combo in itertools.combinations(candidates, expected_count):
        ordered = sorted(combo, key=lambda item: item[0])
        score = _separator_selection_score(
            ordered,
            dimension_size,
            include_borders=include_borders,
        )
        if score < best_score:
            best_score = score
            best = list(ordered)
    return best


def _min_cell_span(dimension_size: int, cells: int) -> int:
    """Çökmüş hücreleri elemek için minimum hücre boyutu."""
    return max(8, dimension_size // (cells * 4))


def _cell_edges_from_internal_separators(
    separators: list[tuple[int, int]],
    dimension_size: int,
    cells: int,
) -> list[tuple[int, int]] | None:
    """İç ayırıcı çizgiler arası hücre kenarlarını üretir."""
    if len(separators) != cells - 1:
        return None

    min_span = _min_cell_span(dimension_size, cells)
    edges: list[tuple[int, int]] = []
    start = 0
    for center, half_thickness in separators:
        end = center - half_thickness
        if end - start < min_span:
            return None
        edges.append((start, end))
        start = center + half_thickness

    if dimension_size - start < min_span:
        return None
    edges.append((start, dimension_size))
    if len(edges) != cells:
        return None
    return edges


def _cell_edges_from_boundary_separators(
    separators: list[tuple[int, int]],
    dimension_size: int,
    cells: int,
) -> list[tuple[int, int]] | None:
    """Dış sınır dahil çizgilerden hücre kenarları üretir."""
    if len(separators) != cells + 1:
        return None

    ordered = sorted(separators, key=lambda item: item[0])
    min_span = _min_cell_span(dimension_size, cells)
    edges: list[tuple[int, int]] = []
    for index in range(cells):
        left_center, left_half = ordered[index]
        right_center, right_half = ordered[index + 1]
        left = left_center + left_half
        right = right_center - right_half
        if right - left < min_span:
            return None
        edges.append((left, right))

    if edges[0][0] < 0 or edges[-1][1] > dimension_size:
        return None
    return edges


def _detect_separators(
    profile: np.ndarray,
    cells: int,
    dimension_size: int,
) -> list[tuple[int, int]] | None:
    """Profilden iç veya sınır çizgilerini tespit eder."""
    candidates = _runs_to_separators(_find_line_runs(profile))
    if not candidates:
        return None

    # Önce iç ayırıcılar (cells-1): kalın çizgilerde daha stabil.
    internal = _select_separators(
        candidates,
        cells - 1,
        dimension_size,
        include_borders=False,
    )
    if internal is not None:
        if _cell_edges_from_internal_separators(internal, dimension_size, cells):
            return internal

    boundary = _select_separators(
        candidates,
        cells + 1,
        dimension_size,
        include_borders=True,
    )
    if boundary is not None:
        if _cell_edges_from_boundary_separators(boundary, dimension_size, cells):
            return boundary

    return None


def _edges_from_separators(
    separators: list[tuple[int, int]],
    dimension_size: int,
    cells: int,
) -> list[tuple[int, int]] | None:
    """Seçilen ayırıcıları hücre kenarlarına çevirir."""
    if len(separators) == cells - 1:
        return _cell_edges_from_internal_separators(separators, dimension_size, cells)
    if len(separators) == cells + 1:
        return _cell_edges_from_boundary_separators(separators, dimension_size, cells)
    return None


def _equal_axis_edges(dimension_size: int, cells: int) -> list[tuple[int, int]]:
    """Tek eksen için matematiksel eşit bölme kenarları."""
    cell_size = dimension_size / cells
    edges: list[tuple[int, int]] = []
    for index in range(cells):
        start = round(index * cell_size)
        end = round((index + 1) * cell_size)
        edges.append((start, end))
    return edges


def _normalize_profile(profile: np.ndarray) -> np.ndarray:
    """Profili 0..1 aralığına getirir."""
    values = profile.astype(np.float64)
    low = float(values.min())
    high = float(values.max())
    if high - low < 1e-9:
        return np.zeros_like(values)
    return (values - low) / (high - low)


def _edge_diff_profiles(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Komşu piksel farkından dikey/yatay dikiş profilleri."""
    image = rgb.astype(np.float32)
    vertical = np.mean(np.abs(image[:, 1:, :] - image[:, :-1, :]), axis=(0, 2))
    horizontal = np.mean(np.abs(image[1:, :, :] - image[:-1, :, :]), axis=(1, 2))

    vertical_full = np.zeros(image.shape[1], dtype=np.float64)
    horizontal_full = np.zeros(image.shape[0], dtype=np.float64)
    vertical_full[:-1] = vertical
    vertical_full[-1] = vertical[-1]
    horizontal_full[:-1] = horizontal
    horizontal_full[-1] = horizontal[-1]
    return vertical_full, horizontal_full


def _score_cell_count(profile: np.ndarray, cells: int) -> tuple[float, float, float]:
    """
    Beklenen sınırlarda tepe gücü vs hücre ortası gürültüsü.

    Dönüş: (boundary_strength, mid_strength, margin)
    """
    if cells < 2:
        return 0.0, 0.0, -1.0

    normalized = _normalize_profile(profile)
    dimension = len(normalized)
    boundary_strengths: list[float] = []
    mid_strengths: list[float] = []

    for index in range(1, cells):
        center = int(round(dimension * index / cells))
        low = max(0, center - 3)
        high = min(dimension, center + 4)
        boundary_strengths.append(float(normalized[low:high].max()))

    for index in range(cells):
        center = int(round(dimension * (index + 0.5) / cells))
        low = max(0, center - 3)
        high = min(dimension, center + 4)
        mid_strengths.append(float(normalized[low:high].max()))

    boundary = float(np.mean(boundary_strengths))
    mid = float(np.mean(mid_strengths))
    return boundary, mid, boundary - mid


def _is_near_border(center: int, dimension_size: int, margin: int = 3) -> bool:
    """Çizgi sheet kenarına çok yakın mı?"""
    return center <= margin or center >= dimension_size - 1 - margin


def _separators_evenly_spaced(
    separators: list[tuple[int, int]],
    dimension_size: int,
    *,
    max_relative_jitter: float = 0.22,
) -> bool:
    """İç ayırıcılar + kenarlar yaklaşık eşit aralıklı mı?"""
    if not separators:
        return False
    positions = [0.0] + [float(center) for center, _half in separators] + [float(dimension_size)]
    gaps = [positions[i + 1] - positions[i] for i in range(len(positions) - 1)]
    if any(gap <= 1 for gap in gaps):
        return False
    mean_gap = sum(gaps) / len(gaps)
    if mean_gap <= 0:
        return False
    return max(abs(gap - mean_gap) / mean_gap for gap in gaps) <= max_relative_jitter


def _count_cells_from_white_runs(
    profile: np.ndarray,
    dimension_size: int,
) -> int | None:
    """
    Beyaz çizgi koşularından hücre sayısını doğrudan sayar.

    İç ayırıcılar → cells = len(internal) + 1
    Kenar dahil tüm çizgiler → cells = len(all) - 1
    Ayırıcılar yaklaşık eşit aralıklı olmalı (tek yanlış çizgiyi elemek için).
    """
    separators = _runs_to_separators(_find_line_runs(profile))
    if not separators:
        return None

    internal = [
        sep for sep in separators if not _is_near_border(sep[0], dimension_size)
    ]
    # Tek iç çizgi güvenilmez (kısmi/yanlış pozitif); en az 2 iç ayırıcı iste.
    if len(internal) >= 2 and _separators_evenly_spaced(internal, dimension_size):
        return len(internal) + 1

    if len(separators) >= 4:  # kenar + en az 2 iç
        internal_only = [
            sep for sep in separators if not _is_near_border(sep[0], dimension_size)
        ]
        if len(internal_only) >= 2 and _separators_evenly_spaced(
            internal_only, dimension_size
        ):
            return len(separators) - 1

    return None


def _infer_cells_from_profile(
    profile: np.ndarray,
    *,
    min_cells: int = 2,
    max_cells: int = 16,
    min_strength: float = 0.45,
    min_margin: float = 0.25,
) -> tuple[int, float, float] | None:
    """
    Profilden hücre sayısı çıkarır.

    Dönüş: (cells, margin, strength) veya None.
    En yüksek margin'i tercih eder (harmonik 8 vs gerçek 4 sorununu önler).
    """
    valid: list[tuple[int, float, float]] = []
    for cells in range(min_cells, max_cells + 1):
        strength, _mid, margin = _score_cell_count(profile, cells)
        if strength >= min_strength and margin >= min_margin:
            valid.append((cells, margin, strength))

    if not valid:
        return None

    # En iyi margin; eşitse daha yüksek strength; sonra daha küçük hücre sayısı.
    best = max(valid, key=lambda item: (item[1], item[2], -item[0]))
    return best


def _infer_cells_from_profiles(
    white_profile: np.ndarray,
    edge_profile: np.ndarray,
    dimension_size: int,
) -> tuple[int | None, str]:
    """
    Beyaz çizgi sayımı öncelikli; yoksa periodik skor.

    Harmonik (ör. 4 yerine 8) tercih edilmez.
    """
    has_white_lines = float(white_profile.max()) >= GRID_LINE_MIN_FRACTION

    # 1) Net beyaz çizgi koşuları — en güvenilir.
    if has_white_lines:
        from_runs = _count_cells_from_white_runs(white_profile, dimension_size)
        if from_runs is not None and 2 <= from_runs <= 16:
            strength, _mid, margin = _score_cell_count(white_profile, from_runs)
            if strength >= 0.35 and margin >= 0.15:
                return from_runs, "lines"

        # Periodik beyaz skor: yalnızca birden fazla iç çizgi varsa güven.
        internal_white = [
            sep
            for sep in _runs_to_separators(_find_line_runs(white_profile))
            if not _is_near_border(sep[0], dimension_size)
        ]
        if len(internal_white) >= 2:
            white_hit = _infer_cells_from_profile(white_profile)
            if white_hit is not None:
                return white_hit[0], "lines"

    # 2) Kenar farkı periodik skor (çizgisiz / kısmi çizgili sheet'ler).
    edge_hit = _infer_cells_from_profile(edge_profile)
    if edge_hit is not None:
        return edge_hit[0], "edges"
    return None, ""


def detect_grid_structure(image: Image.Image | Path) -> GridDetection:
    """
    Sprite sheet grid yapısını otomatik tespit eder.

    Önce beyaz çizgi sayımı, sonra periodik kenar skoru.
    """
    if isinstance(image, Path):
        sheet = load_sprite_sheet(image)
    else:
        sheet = image.convert("RGBA") if image.mode != "RGBA" else image

    rgb = np.asarray(sheet.convert("RGB"))
    mask = _white_pixel_mask(rgb)
    white_v = _line_profile(mask, axis=0)
    white_h = _line_profile(mask, axis=1)
    edge_v, edge_h = _edge_diff_profiles(rgb)

    columns, col_method = _infer_cells_from_profiles(white_v, edge_v, sheet.width)
    rows, row_method = _infer_cells_from_profiles(white_h, edge_h, sheet.height)

    if columns is None or rows is None:
        raise SpriteProcessingError(
            "Grid yapısı otomatik tespit edilemedi. "
            "Sheet'te belirgin hücre sınırları (beyaz çizgi veya net dikiş) olmalı."
        )

    methods = {col_method, row_method}
    if methods == {"lines"}:
        method = "lines"
    elif methods == {"edges"}:
        method = "edges"
    else:
        method = "hybrid"

    cell_width = max(1, int(round(sheet.width / columns)))
    cell_height = max(1, int(round(sheet.height / rows)))
    logger.info(
        "Grid tespit: %dx%d (method=%s, col=%s, row=%s)",
        columns,
        rows,
        method,
        col_method,
        row_method,
    )
    return GridDetection(
        columns=columns,
        rows=rows,
        cell_width=cell_width,
        cell_height=cell_height,
        method=method,
    )


def _detect_axis_edges(
    profile: np.ndarray,
    cells: int,
    dimension_size: int,
) -> list[tuple[int, int]] | None:
    """Profilden tek eksen hücre kenarları."""
    separators = _detect_separators(profile, cells, dimension_size)
    if separators is None:
        return None
    return _edges_from_separators(separators, dimension_size, cells)


def compute_cell_rects_hybrid(
    sheet: Image.Image,
    columns: int,
    rows: int,
    *,
    require_both_axes: bool = False,
) -> tuple[list[CropRect], bool]:
    """
    Eksen başına grid çizgisi dener; bulunamayan eksende eşit bölmeye düşer.

    require_both_axes=True ise her iki eksende de çizgi gerekir.
  Dönüş: (rects, grid_axis_used)
    """
    if columns < 1 or rows < 1:
        raise SpriteProcessingError("Satır ve sütun 1 veya daha büyük olmalıdır.")

    rgb = np.asarray(sheet.convert("RGB"))
    mask = _white_pixel_mask(rgb)
    vertical_profile = _line_profile(mask, axis=0)
    horizontal_profile = _line_profile(mask, axis=1)

    x_edges = _detect_axis_edges(vertical_profile, columns, sheet.width)
    y_edges = _detect_axis_edges(horizontal_profile, rows, sheet.height)
    grid_axis_used = x_edges is not None or y_edges is not None

    if x_edges is None and y_edges is None:
        raise SpriteProcessingError("Beyaz grid çizgileri tespit edilemedi.")

    if require_both_axes and (x_edges is None or y_edges is None):
        raise SpriteProcessingError(
            "Her iki eksende de beyaz grid çizgisi bulunamadı."
        )

    if x_edges is None:
        x_edges = _equal_axis_edges(sheet.width, columns)
        logger.info("Dikey eksen: eşit bölme (çizgi yok)")
    else:
        logger.info("Dikey eksen: grid çizgileri")

    if y_edges is None:
        y_edges = _equal_axis_edges(sheet.height, rows)
        logger.info("Yatay eksen: eşit bölme (çizgi yok)")
    else:
        logger.info("Yatay eksen: grid çizgileri")

    rects: list[CropRect] = []
    index = 0
    for row, (top, bottom) in enumerate(y_edges):
        for col, (left, right) in enumerate(x_edges):
            index += 1
            rects.append(
                CropRect(
                    index=index,
                    row=row,
                    col=col,
                    left=left,
                    top=top,
                    right=right,
                    bottom=bottom,
                )
            )

    return rects, grid_axis_used


def compute_cell_rects_from_grid_lines(
    sheet: Image.Image,
    columns: int,
    rows: int,
) -> list[CropRect]:
    """Her iki eksende beyaz grid çizgisi zorunlu."""
    rects, _used = compute_cell_rects_hybrid(
        sheet,
        columns,
        rows,
        require_both_axes=True,
    )
    return rects


def validate_cell_rects(
    rects: list[CropRect],
    sheet_width: int,
    sheet_height: int,
    columns: int,
    rows: int,
    *,
    strict_edges: bool = True,
) -> None:
    """Crop sınırlarının tutarlılığını doğrular."""
    expected = rows * columns
    if len(rects) != expected:
        raise SpriteProcessingError(
            f"Frame sayısı hatalı: {len(rects)} != {expected} (rows*columns)."
        )

    first = rects[0]
    last = rects[-1]
    if strict_edges:
        if first.left != 0 or first.top != 0:
            raise SpriteProcessingError(
                f"İlk frame left/top 0 olmalı (left={first.left}, top={first.top})."
            )
        if last.right != sheet_width or last.bottom != sheet_height:
            raise SpriteProcessingError(
                "Son frame right/bottom sheet boyutuna eşit olmalı "
                f"(right={last.right}/{sheet_width}, bottom={last.bottom}/{sheet_height})."
            )
    else:
        if first.left < 0 or first.top < 0:
            raise SpriteProcessingError(
                f"İlk frame negatif sınır (left={first.left}, top={first.top})."
            )
        if last.right > sheet_width or last.bottom > sheet_height:
            raise SpriteProcessingError(
                "Son frame sheet dışına taşıyor "
                f"(right={last.right}/{sheet_width}, bottom={last.bottom}/{sheet_height})."
            )

    # Son kolon right == sheet_width, son satır bottom == sheet_height.
    for rect in rects:
        if strict_edges and rect.col == columns - 1 and rect.right != sheet_width:
            raise SpriteProcessingError(
                f"Frame {rect.index}: son kolon right={rect.right} != width={sheet_width}."
            )
        if strict_edges and rect.row == rows - 1 and rect.bottom != sheet_height:
            raise SpriteProcessingError(
                f"Frame {rect.index}: son satır bottom={rect.bottom} != height={sheet_height}."
            )
        if rect.left < 0 or rect.top < 0:
            raise SpriteProcessingError(f"Frame {rect.index}: negatif crop sınırı.")
        if rect.right > sheet_width or rect.bottom > sheet_height:
            raise SpriteProcessingError(
                f"Frame {rect.index}: crop sheet dışına taşıyor."
            )
        if rect.right <= rect.left or rect.bottom <= rect.top:
            raise SpriteProcessingError(f"Frame {rect.index}: geçersiz crop dikdörtgeni.")

    # Komşu hücre örtüşmesi / boşluk: satır içinde left/right zinciri.
    for row in range(rows):
        row_rects = [r for r in rects if r.row == row]
        for i in range(len(row_rects) - 1):
            current = row_rects[i]
            nxt = row_rects[i + 1]
            if strict_edges:
                if current.right != nxt.left:
                    raise SpriteProcessingError(
                        f"Satır {row}: hücreler örtüşüyor veya boşluk var "
                        f"({current.right} != {nxt.left})."
                    )
            elif current.right > nxt.left:
                raise SpriteProcessingError(
                    f"Satır {row}: hücreler örtüşüyor "
                    f"({current.right} > {nxt.left})."
                )

    for col in range(columns):
        col_rects = [r for r in rects if r.col == col]
        for i in range(len(col_rects) - 1):
            current = col_rects[i]
            nxt = col_rects[i + 1]
            if strict_edges:
                if current.bottom != nxt.top:
                    raise SpriteProcessingError(
                        f"Sütun {col}: hücreler örtüşüyor veya boşluk var "
                        f"({current.bottom} != {nxt.top})."
                    )
            elif current.bottom > nxt.top:
                raise SpriteProcessingError(
                    f"Sütun {col}: hücreler örtüşüyor "
                    f"({current.bottom} > {nxt.top})."
                )


def log_crop_rects(rects: list[CropRect]) -> None:
    """Önemli frame crop koordinatlarını loglar (1, 8, son)."""
    highlight = {1, 8, len(rects)}
    for rect in rects:
        message = (
            f"Frame {rect.index}:\n"
            f"row={rect.row}\n"
            f"col={rect.col}\n"
            f"left={rect.left}\n"
            f"top={rect.top}\n"
            f"right={rect.right}\n"
            f"bottom={rect.bottom}"
        )
        logger.debug(message)
        if rect.index in highlight:
            logger.info(message)
            print(message)


def split_sprite_sheet(
    image_path: Path,
    columns: int,
    rows: int,
    split_mode: str = SPLIT_MODE_AUTO,
) -> SplitResult:
    """
    Sprite sheet'i böler.

    split_mode:
      - auto: önce beyaz grid çizgisi, başarısızsa eşit bölme
      - grid_lines: yalnızca çizgi tespiti
      - equal: yalnızca matematiksel bölme
    """
    if split_mode not in (SPLIT_MODE_AUTO, SPLIT_MODE_GRID_LINES, SPLIT_MODE_EQUAL):
        raise SpriteProcessingError(f"Geçersiz crop modu: {split_mode}")

    sheet = load_sprite_sheet(image_path)
    split_method = SPLIT_MODE_EQUAL
    rects: list[CropRect] | None = None

    if split_mode in (SPLIT_MODE_AUTO, SPLIT_MODE_GRID_LINES):
        try:
            if split_mode == SPLIT_MODE_GRID_LINES:
                rects = compute_cell_rects_from_grid_lines(sheet, columns, rows)
                grid_used = True
            else:
                rects, grid_used = compute_cell_rects_hybrid(
                    sheet,
                    columns,
                    rows,
                    require_both_axes=False,
                )
            validate_cell_rects(
                rects,
                sheet.width,
                sheet.height,
                columns,
                rows,
                strict_edges=not grid_used,
            )
            if grid_used:
                split_method = SPLIT_MODE_GRID_LINES
                logger.info("Crop yöntemi: grid çizgileri (hibrit olabilir)")
        except SpriteProcessingError as exc:
            if split_mode == SPLIT_MODE_GRID_LINES:
                raise
            logger.info("Grid çizgisi bulunamadı, eşit bölmeye geçiliyor: %s", exc)
            rects = None

    if rects is None:
        rects = compute_cell_rects(sheet.width, sheet.height, columns, rows)
        validate_cell_rects(
            rects,
            sheet.width,
            sheet.height,
            columns,
            rows,
            strict_edges=True,
        )
        split_method = SPLIT_MODE_EQUAL
        logger.info("Crop yöntemi: eşit bölme")

    log_crop_rects(rects)

    frames: list[Image.Image] = []
    for rect in rects:
        frame = sheet.crop((rect.left, rect.top, rect.right, rect.bottom))
        frames.append(frame)

    if len(frames) != rows * columns:
        raise SpriteProcessingError(
            f"Beklenen {rows * columns} frame, üretilen {len(frames)}."
        )

    return SplitResult(
        frames=frames,
        rects=rects,
        sheet_width=sheet.width,
        sheet_height=sheet.height,
        columns=columns,
        rows=rows,
        split_method=split_method,
    )


def create_debug_grid(
    image_path: Path,
    rects: list[CropRect],
    destination: Path,
) -> Path:
    """
    Orijinal sprite üzerine crop sınırlarını çizer.

    Dikey: kırmızı, yatay: mavi, hücre merkezine frame index.
    """
    sheet = load_sprite_sheet(image_path).convert("RGBA")
    overlay = sheet.copy()
    draw = ImageDraw.Draw(overlay)

    try:
        font = ImageFont.load_default()
    except Exception:  # noqa: BLE001
        font = None

    # Dikey sınırlar (unique x)
    xs = sorted({r.left for r in rects} | {r.right for r in rects})
    ys = sorted({r.top for r in rects} | {r.bottom for r in rects})

    for x in xs:
        draw.line([(x, 0), (x, sheet.height - 1)], fill=(255, 0, 0, 255), width=2)
    for y in ys:
        draw.line([(0, y), (sheet.width - 1, y)], fill=(0, 0, 255, 255), width=2)

    for rect in rects:
        cx = (rect.left + rect.right) // 2
        cy = (rect.top + rect.bottom) // 2
        label = str(rect.index)
        draw.text((cx - 6, cy - 6), label, fill=(255, 255, 0, 255), font=font)

    destination.parent.mkdir(parents=True, exist_ok=True)
    overlay.save(destination, format="PNG")
    return destination


def ensure_even_dimensions(size: tuple[int, int]) -> tuple[int, int]:
    """yuv420p için çift boyut (sağa/alta pad için hedef)."""
    width, height = size
    width += width % 2
    height += height % 2
    if width < 2 or height < 2:
        raise SpriteProcessingError("Video boyutu çok küçük.")
    return width, height


def save_frames(
    frames: list[Image.Image],
    destination: Path,
    prefix: str = "frame",
) -> list[Path]:
    """Frame'leri frame_001.png olarak kaydeder."""
    destination.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for index, frame in enumerate(frames, start=1):
        path = destination / f"{prefix}_{index:03d}.png"
        frame.save(path, format="PNG")
        saved.append(path)
    return saved


def save_last_frame(frame: Image.Image, destination: Path) -> Path:
    """Son frame PNG kaydı."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    frame.save(destination, format="PNG")
    return destination
