"""Frame'leri hedef video boyutuna getirir — yalnızca padding / gerekirse contain scale."""

from __future__ import annotations

from PIL import Image

from src.sprite_processor import SpriteProcessingError, ensure_even_dimensions


def sample_pad_color(frame: Image.Image) -> tuple[int, int, int, int]:
    """Kenar piksellerinden padding rengi."""
    rgba = frame.convert("RGBA")
    width, height = rgba.size
    if width < 1 or height < 1:
        return (0, 0, 0, 255)
    pixels = rgba.load()
    samples = [
        pixels[0, 0],
        pixels[width - 1, 0],
        pixels[0, height - 1],
        pixels[width - 1, height - 1],
    ]
    return (
        sum(p[0] for p in samples) // len(samples),
        sum(p[1] for p in samples) // len(samples),
        sum(p[2] for p in samples) // len(samples),
        sum(p[3] for p in samples) // len(samples),
    )


def pad_frame_top_left(
    frame: Image.Image,
    target_size: tuple[int, int],
) -> Image.Image:
    """
    Frame'i hedef boyuta getirir.

    - Center crop YOK
    - İçeriği (0,0)'a yapıştırır (kaydırma/stabilize yok)
    - Küçükse sağ/alt padding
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
    Frame boyutlarını video için hizalar.

    video_size None ise ortak max(w)/max(h) kullanılır (yalnızca padding).
    Center crop uygulanmaz.
    """
    if not frames:
        raise SpriteProcessingError("Normalize edilecek frame yok.")

    if video_size is None:
        max_w = max(frame.width for frame in frames)
        max_h = max(frame.height for frame in frames)
        target = ensure_even_dimensions((max_w, max_h))
    else:
        target = ensure_even_dimensions(video_size)

    return [pad_frame_top_left(frame, target) for frame in frames]
