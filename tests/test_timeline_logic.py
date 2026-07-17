"""Timeline hız hesaplama ve atempo zinciri birim testleri."""

from __future__ import annotations

import unittest
from pathlib import Path

from src.timeline_models import (
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_VIDEO,
    MIN_TIMELINE_DURATION,
    TimelineClip,
    build_atempo_chain,
    clamp_timeline_duration,
    snap_time,
    total_timeline_duration,
)


def _clip(
    media_type: str = MEDIA_TYPE_VIDEO,
    original: float = 10.0,
    start: float = 0.0,
    duration: float = 0.0,
) -> TimelineClip:
    return TimelineClip(
        file_path=Path("dummy.mp4"),
        media_type=media_type,
        original_duration=original,
        timeline_start=start,
        timeline_duration=duration,
    )


class SpeedTests(unittest.TestCase):
    def test_default_duration_is_original(self) -> None:
        clip = _clip(original=10.0)
        self.assertAlmostEqual(clip.timeline_duration, 10.0)
        self.assertAlmostEqual(clip.speed, 1.0)

    def test_shorter_card_speeds_up(self) -> None:
        clip = _clip(original=10.0, duration=5.0)
        self.assertAlmostEqual(clip.speed, 2.0)

    def test_longer_card_slows_down(self) -> None:
        clip = _clip(original=10.0, duration=20.0)
        self.assertAlmostEqual(clip.speed, 0.5)

    def test_timeline_end(self) -> None:
        clip = _clip(original=10.0, start=3.0, duration=5.0)
        self.assertAlmostEqual(clip.timeline_end, 8.0)


class ClampTests(unittest.TestCase):
    def test_min_duration_from_max_speed(self) -> None:
        clip = _clip(original=10.0)
        # 10s / 10x = 1.0s alt sınır (MIN_TIMELINE_DURATION'dan büyük).
        self.assertAlmostEqual(clamp_timeline_duration(clip, 0.1), 1.0)

    def test_min_absolute_duration(self) -> None:
        clip = _clip(original=1.0)
        # 1s / 10x = 0.1s ama mutlak minimum 0.25s geçerli.
        self.assertAlmostEqual(
            clamp_timeline_duration(clip, 0.01), MIN_TIMELINE_DURATION
        )

    def test_max_duration_from_min_speed(self) -> None:
        clip = _clip(original=10.0)
        # 10s / 0.1x = 100s üst sınır.
        self.assertAlmostEqual(clamp_timeline_duration(clip, 500.0), 100.0)

    def test_valid_duration_unchanged(self) -> None:
        clip = _clip(original=10.0)
        self.assertAlmostEqual(clamp_timeline_duration(clip, 7.5), 7.5)


class SnapTests(unittest.TestCase):
    def test_snap_to_step(self) -> None:
        self.assertAlmostEqual(snap_time(1.02), 1.0)
        self.assertAlmostEqual(snap_time(1.03), 1.05)
        self.assertAlmostEqual(snap_time(0.0), 0.0)


class AtempoChainTests(unittest.TestCase):
    def test_speed_4x(self) -> None:
        self.assertEqual(build_atempo_chain(4.0), "atempo=2,atempo=2")

    def test_speed_3x(self) -> None:
        self.assertEqual(build_atempo_chain(3.0), "atempo=2,atempo=1.5")

    def test_speed_quarter(self) -> None:
        self.assertEqual(build_atempo_chain(0.25), "atempo=0.5,atempo=0.5")

    def test_speed_075(self) -> None:
        self.assertEqual(build_atempo_chain(0.75), "atempo=0.75")

    def test_speed_1(self) -> None:
        self.assertEqual(build_atempo_chain(1.0), "atempo=1")

    def test_invalid_speed_raises(self) -> None:
        with self.assertRaises(ValueError):
            build_atempo_chain(0.0)

    def test_chain_product_matches_speed(self) -> None:
        for speed in (0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0, 7.3, 10.0):
            chain = build_atempo_chain(speed)
            product = 1.0
            for part in chain.split(","):
                product *= float(part.split("=", 1)[1])
            self.assertAlmostEqual(product, speed, places=6, msg=f"speed={speed}")

    def test_all_factors_in_supported_range(self) -> None:
        for speed in (0.1, 0.3, 0.9, 2.5, 6.0, 10.0):
            for part in build_atempo_chain(speed).split(","):
                factor = float(part.split("=", 1)[1])
                self.assertGreaterEqual(factor, 0.5)
                self.assertLessEqual(factor, 2.0)


class TotalDurationTests(unittest.TestCase):
    def test_both_clips(self) -> None:
        video = _clip(MEDIA_TYPE_VIDEO, original=10.0, start=0.0, duration=10.0)
        audio = _clip(MEDIA_TYPE_AUDIO, original=8.0, start=5.0, duration=8.0)
        self.assertAlmostEqual(total_timeline_duration(video, audio), 13.0)

    def test_video_only(self) -> None:
        video = _clip(MEDIA_TYPE_VIDEO, original=10.0, start=2.0, duration=5.0)
        self.assertAlmostEqual(total_timeline_duration(video, None), 7.0)

    def test_empty(self) -> None:
        self.assertAlmostEqual(total_timeline_duration(None, None), 0.0)


if __name__ == "__main__":
    unittest.main()
