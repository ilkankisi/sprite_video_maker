"""OpenCV ile isteğe bağlı frame merkez stabilizasyonu."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PIL import Image

from src.config import STABILIZE_MAX_SHIFT_RATIO
from src.frame_scaler import sample_pad_color
from src.sprite_processor import SpriteProcessingError

if TYPE_CHECKING:
    pass


def _character_bbox_center(frame_rgba: Image.Image) -> tuple[float, float] | None:
    """Karakteri arka plandan ayırıp bounding box merkezini döndürür."""
    import cv2
    import numpy as np

    rgba = np.array(frame_rgba.convert("RGBA"))
    rgb = rgba[:, :, :3]
    h, w = rgb.shape[:2]
    if h < 2 or w < 2:
        return None

    # Kenar ortalaması = arka plan tahmini.
    border = np.concatenate(
        [
            rgb[0, :, :].reshape(-1, 3),
            rgb[-1, :, :].reshape(-1, 3),
            rgb[:, 0, :].reshape(-1, 3),
            rgb[:, -1, :].reshape(-1, 3),
        ],
        axis=0,
    )
    bg = border.mean(axis=0)
    diff = np.linalg.norm(rgb.astype(np.float32) - bg.astype(np.float32), axis=2)
    # Arka plandan yeterince farklı pikseller karakter kabul edilir.
    threshold = max(18.0, float(np.percentile(diff, 60)) * 0.85)
    mask = (diff > threshold).astype(np.uint8) * 255

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None

    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < (w * h) * 0.01:
        return None

    x, y, bw, bh = cv2.boundingRect(contour)
    return (x + bw / 2.0, y + bh / 2.0)


def _translate_frame(
    frame: Image.Image,
    dx: float,
    dy: float,
    pad_color: tuple[int, int, int, int],
) -> Image.Image:
    """Frame'i kaydırır; boşalan alanları pad rengi ile doldurur."""
    import numpy as np

    src = frame.convert("RGBA")
    arr = np.array(src)
    h, w = arr.shape[:2]
    canvas = np.empty_like(arr)
    canvas[:, :] = pad_color

    shift_x = int(round(dx))
    shift_y = int(round(dy))
    if shift_x == 0 and shift_y == 0:
        return src

    src_x0 = max(0, -shift_x)
    src_y0 = max(0, -shift_y)
    src_x1 = min(w, w - shift_x)
    src_y1 = min(h, h - shift_y)
    dst_x0 = max(0, shift_x)
    dst_y0 = max(0, shift_y)
    dst_x1 = dst_x0 + (src_x1 - src_x0)
    dst_y1 = dst_y0 + (src_y1 - src_y0)

    if src_x1 > src_x0 and src_y1 > src_y0:
        canvas[dst_y0:dst_y1, dst_x0:dst_x1] = arr[src_y0:src_y1, src_x0:src_x1]

    return Image.fromarray(canvas, mode="RGBA")


def stabilize_frames(frames: list[Image.Image]) -> list[Image.Image]:
    """
    Karakter bbox merkezlerini ortak hedefe hizalar.

    OpenCV yalnızca bu fonksiyon çağrıldığında import edilir.
    İstemsiz kaymaları düzeltir; aşırı kaymalar sınırlanır.
    """
    if len(frames) < 2:
        return frames

    try:
        import cv2  # noqa: F401
        import numpy as np
    except ImportError as exc:
        raise SpriteProcessingError(
            "Auto Stabilize için OpenCV gerekli. pip install opencv-python-headless"
        ) from exc

    centers: list[tuple[float, float] | None] = []
    for frame in frames:
        centers.append(_character_bbox_center(frame))

    valid = [c for c in centers if c is not None]
    if len(valid) < max(2, len(frames) // 3):
        # Yeterli bbox yoksa dokunma.
        return frames

    target_x = float(np.median([c[0] for c in valid]))
    target_y = float(np.median([c[1] for c in valid]))

    width = frames[0].width
    height = frames[0].height
    max_shift = max(2.0, STABILIZE_MAX_SHIFT_RATIO * min(width, height))

    stabilized: list[Image.Image] = []
    for frame, center in zip(frames, centers):
        if center is None:
            stabilized.append(frame)
            continue
        dx = target_x - center[0]
        dy = target_y - center[1]
        dx = max(-max_shift, min(max_shift, dx))
        dy = max(-max_shift, min(max_shift, dy))
        pad = sample_pad_color(frame)
        stabilized.append(_translate_frame(frame, dx, dy, pad))

    return stabilized
