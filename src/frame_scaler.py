"""Frame'leri hedef video boyutuna getirir — beyaz kenar trim + merkez kırpma."""

from __future__ import annotations

import numpy as np
from PIL import Image

from src.config import GRID_LINE_MAX_COLOR_DELTA, GRID_LINE_WHITE_MIN
from src.sprite_processor import SpriteProcessingError, ensure_even_dimensions

# Bir satır/sütunun "beyaz kenar" sayılması için gereken beyaz piksel oranı.
TRIM_WHITE_ROW_FRACTION = 0.90
# Kenar başına maksimum trim: hücre boyutunun oranı (içerik koruması).
TRIM_MAX_RATIO = 0.08


def sample_pad_color(frame: Image.Image) -> tuple[int, int, int, int]:
    """Kenar piksellerinin medyanından padding rengi."""
    rgba = np.asarray(frame.convert("RGBA"))
    height, width = rgba.shape[:2]
    if width < 1 or height < 1:
        return (0, 0, 0, 255)
    border = np.concatenate(
        [
            rgba[0, :, :],
            rgba[-1, :, :],
            rgba[:, 0, :],
            rgba[:, -1, :],
        ],
        axis=0,
    )
    median = np.median(border, axis=0)
    return tuple(int(round(v)) for v in median)


def _white_border_mask(frame: Image.Image) -> np.ndarray:
    """Beyaza yakın pikselleri işaretler (grid çizgisi eşikleri)."""
    rgb = np.asarray(frame.convert("RGB")).astype(np.int16)
    r = rgb[:, :, 0]
    g = rgb[:, :, 1]
    b = rgb[:, :, 2]
    lum = (r + g + b) / 3.0
    spread = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    return (lum >= GRID_LINE_WHITE_MIN) & (spread <= GRID_LINE_MAX_COLOR_DELTA)


def _leading_white_count(profile: np.ndarray, max_trim: int) -> int:
    """Baştan itibaren beyaz sayılan ardışık satır/sütun sayısı."""
    count = 0
    for value in profile[:max_trim]:
        if value >= TRIM_WHITE_ROW_FRACTION:
            count += 1
        else:
            break
    return count


def trim_white_borders(
    frame: Image.Image,
    *,
    max_trim_ratio: float = TRIM_MAX_RATIO,
) -> Image.Image:
    """
    Kenarlardaki beyaz grid çizgisi kalıntılarını kırpar.

    Her kenardan içeri doğru tarar; satır/sütunun >=%90'ı beyaza yakın ise
    kırpılır. Kenar başına trim, boyutun max_trim_ratio'su ile sınırlıdır.
    """
    mask = _white_border_mask(frame)
    height, width = mask.shape
    if height < 4 or width < 4:
        return frame

    col_white = mask.mean(axis=0)  # sütun başına beyaz oranı
    row_white = mask.mean(axis=1)  # satır başına beyaz oranı

    max_trim_x = max(1, int(width * max_trim_ratio))
    max_trim_y = max(1, int(height * max_trim_ratio))

    left = _leading_white_count(col_white, max_trim_x)
    right = _leading_white_count(col_white[::-1], max_trim_x)
    top = _leading_white_count(row_white, max_trim_y)
    bottom = _leading_white_count(row_white[::-1], max_trim_y)

    if left == 0 and right == 0 and top == 0 and bottom == 0:
        return frame

    return frame.crop((left, top, width - right, height - bottom))


def even_floor_dimensions(size: tuple[int, int]) -> tuple[int, int]:
    """Merkez kırpma hedefi için çift sayıya AŞAĞI yuvarlar."""
    width, height = size
    width -= width % 2
    height -= height % 2
    if width < 2 or height < 2:
        raise SpriteProcessingError("Video boyutu çok küçük.")
    return width, height


def crop_frame_center(
    frame: Image.Image,
    target_size: tuple[int, int],
) -> Image.Image:
    """
    Frame'i hedef boyuta merkezden kırparak getirir.

    Frame hedeften küçükse (beklenmez) güvenlik ağı olarak padding uygulanır.
    """
    target_w, target_h = target_size
    src = frame.convert("RGBA")

    if src.width == target_w and src.height == target_h:
        return src

    if src.width < target_w or src.height < target_h:
        return pad_frame_top_left(src, (target_w, target_h))

    left = (src.width - target_w) // 2
    top = (src.height - target_h) // 2
    return src.crop((left, top, left + target_w, top + target_h))


def pad_frame_top_left(
    frame: Image.Image,
    target_size: tuple[int, int],
) -> Image.Image:
    """
    Frame'i hedef boyuta getirir (güvenlik ağı).

    - Center crop YOK
    - İçeriği (0,0)'a yapıştırır (kaydırma/stabilize yok)
    - Küçükse sağ/alt padding (kenar-medyan rengi)
    - Büyükse LANCZOS contain (stretch yok), sonra padding
    """
    target_w, target_h = ensure_even_dimensions(target_size)
    src = frame.convert("RGBA")

    if src.width == target_w and src.height == target_h:
        return src

    working = src
    if src.width > target_w or src.height > target_h:
        scale = min(target_w / src.width, target_h / src.height)
        new_w = max(1, int(round(src.width * scale)))
        new_h = max(1, int(round(src.height * scale)))
        working = src.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (target_w, target_h), sample_pad_color(src))
    # Üst-sol: içeriği kaydırmadan yerleştir.
    canvas.paste(working, (0, 0), working)
    return canvas


def normalize_frames_to_video_size(
    frames: list[Image.Image],
    video_size: tuple[int, int] | None = None,
) -> list[Image.Image]:
    """
    Frame boyutlarını video için hizalar (merkez kırpma, padding yok).

    video_size None ise ortak min(w)/min(h) (çift'e aşağı yuvarlanmış)
    kullanılır; her frame bu hedefe merkezden kırpılır.
    """
    if not frames:
        raise SpriteProcessingError("Normalize edilecek frame yok.")

    if video_size is None:
        min_w = min(frame.width for frame in frames)
        min_h = min(frame.height for frame in frames)
        target = even_floor_dimensions((min_w, min_h))
    else:
        target = even_floor_dimensions(video_size)

    return [crop_frame_center(frame, target) for frame in frames]
