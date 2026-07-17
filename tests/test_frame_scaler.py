"""Beyaz kenar trim ve merkez kırpma birim testleri."""

from __future__ import annotations

import unittest

from PIL import Image

from src.frame_scaler import (
    crop_frame_center,
    even_floor_dimensions,
    normalize_frames_to_video_size,
    trim_white_borders,
)

BLUE = (40, 90, 200, 255)
WHITE = (255, 255, 255, 255)


def _frame_with_white_borders(
    width: int,
    height: int,
    left: int = 0,
    top: int = 0,
    right: int = 0,
    bottom: int = 0,
) -> Image.Image:
    """Mavi içerik + istenen kenarlarda beyaz bant."""
    image = Image.new("RGBA", (width, height), BLUE)
    if left:
        image.paste(WHITE, (0, 0, left, height))
    if top:
        image.paste(WHITE, (0, 0, width, top))
    if right:
        image.paste(WHITE, (width - right, 0, width, height))
    if bottom:
        image.paste(WHITE, (0, height - bottom, width, height))
    return image


class TrimWhiteBordersTests(unittest.TestCase):
    def test_no_white_borders_returns_same_size(self) -> None:
        frame = Image.new("RGBA", (100, 80), BLUE)
        trimmed = trim_white_borders(frame)
        self.assertEqual(trimmed.size, (100, 80))

    def test_trims_all_white_edges(self) -> None:
        frame = _frame_with_white_borders(200, 150, left=5, top=3, right=7, bottom=4)
        trimmed = trim_white_borders(frame)
        self.assertEqual(trimmed.size, (200 - 5 - 7, 150 - 3 - 4))
        # Kalan içerikte beyaz kenar olmamalı.
        self.assertEqual(trim_white_borders(trimmed).size, trimmed.size)

    def test_trim_is_capped_by_max_ratio(self) -> None:
        # 40 px beyaz sol bant, %8 sınırı = 16 px → en fazla 16 kırpılır.
        frame = _frame_with_white_borders(200, 150, left=40)
        trimmed = trim_white_borders(frame)
        self.assertEqual(trimmed.size, (200 - 16, 150))

    def test_white_content_column_inside_is_not_trimmed(self) -> None:
        frame = Image.new("RGBA", (100, 80), BLUE)
        # İç bölgede beyaz blok kenar taramasını etkilememeli.
        frame.paste(WHITE, (40, 20, 60, 60))
        self.assertEqual(trim_white_borders(frame).size, (100, 80))


class CenterCropTests(unittest.TestCase):
    def test_even_floor_dimensions(self) -> None:
        self.assertEqual(even_floor_dimensions((201, 151)), (200, 150))
        self.assertEqual(even_floor_dimensions((200, 150)), (200, 150))

    def test_center_crop_keeps_center_content(self) -> None:
        frame = Image.new("RGBA", (104, 84), WHITE)
        frame.paste(BLUE, (2, 2, 102, 82))  # kenarlarda 2 px beyaz
        cropped = crop_frame_center(frame, (100, 80))
        self.assertEqual(cropped.size, (100, 80))
        self.assertEqual(cropped.getpixel((0, 0)), BLUE)
        self.assertEqual(cropped.getpixel((99, 79)), BLUE)

    def test_normalize_uses_min_dimensions(self) -> None:
        frames = [
            Image.new("RGBA", (104, 84), BLUE),
            Image.new("RGBA", (101, 81), BLUE),
            Image.new("RGBA", (102, 82), BLUE),
        ]
        normalized = normalize_frames_to_video_size(frames)
        self.assertTrue(all(f.size == (100, 80) for f in normalized))

    def test_normalize_with_explicit_target(self) -> None:
        frames = [Image.new("RGBA", (104, 84), BLUE)]
        normalized = normalize_frames_to_video_size(frames, (102, 82))
        self.assertEqual(normalized[0].size, (102, 82))


if __name__ == "__main__":
    unittest.main()
