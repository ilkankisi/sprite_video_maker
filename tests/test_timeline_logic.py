"""Timeline hız hesaplama ve atempo zinciri birim testleri."""

from __future__ import annotations

import unittest
from pathlib import Path

from src.timeline_models import (
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_VIDEO,
    MIN_TIMELINE_DURATION,
    TimelineClip,
    assign_audio_lanes,
    build_atempo_chain,
    clamp_move_in_track,
    clamp_timeline_duration,
    max_resize_duration,
    pack_sequentially,
    snap_time,
    split_audio_clip,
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


class ExtractAudioCommandTests(unittest.TestCase):
    def test_command_shape(self) -> None:
        from src.timeline_export import build_extract_audio_command

        cmd = build_extract_audio_command(
            Path("temp/preview.mp4"), Path("temp/preview.ogg")
        )
        self.assertIn("-vn", cmd)
        self.assertIn("libvorbis", cmd)
        self.assertEqual(cmd[-1], str(Path("temp/preview.ogg")))
        self.assertIn(str(Path("temp/preview.mp4")), cmd)


class TotalDurationTests(unittest.TestCase):
    def test_multiple_clips(self) -> None:
        video = _clip(MEDIA_TYPE_VIDEO, original=10.0, start=0.0, duration=10.0)
        audio = _clip(MEDIA_TYPE_AUDIO, original=8.0, start=5.0, duration=8.0)
        self.assertAlmostEqual(total_timeline_duration([video, audio]), 13.0)

    def test_single_clip(self) -> None:
        video = _clip(MEDIA_TYPE_VIDEO, original=10.0, start=2.0, duration=5.0)
        self.assertAlmostEqual(total_timeline_duration([video, None]), 7.0)

    def test_empty(self) -> None:
        self.assertAlmostEqual(total_timeline_duration([]), 0.0)


class AudioLaneTests(unittest.TestCase):
    def test_non_overlapping_share_lane(self) -> None:
        a = _clip(MEDIA_TYPE_AUDIO, original=5.0, start=0.0, duration=5.0)
        b = _clip(MEDIA_TYPE_AUDIO, original=5.0, start=5.0, duration=5.0)
        self.assertEqual(assign_audio_lanes([a, b]), [0, 0])

    def test_overlapping_get_different_lanes(self) -> None:
        a = _clip(MEDIA_TYPE_AUDIO, original=5.0, start=0.0, duration=5.0)
        b = _clip(MEDIA_TYPE_AUDIO, original=5.0, start=2.0, duration=5.0)
        lanes = assign_audio_lanes([a, b])
        self.assertNotEqual(lanes[0], lanes[1])

    def test_chain_of_three(self) -> None:
        # a: 0-6, b: 2-8, c: 7-10 → c, a ile çakışmaz ama b ile çakışır.
        a = _clip(MEDIA_TYPE_AUDIO, original=6.0, start=0.0, duration=6.0)
        b = _clip(MEDIA_TYPE_AUDIO, original=6.0, start=2.0, duration=6.0)
        c = _clip(MEDIA_TYPE_AUDIO, original=3.0, start=7.0, duration=3.0)
        lanes = assign_audio_lanes([a, b, c])
        self.assertNotEqual(lanes[0], lanes[1])
        self.assertEqual(lanes[2], lanes[0])  # c en üstteki boş şeride döner

    def test_empty(self) -> None:
        self.assertEqual(assign_audio_lanes([]), [])


class TrackOverlapTests(unittest.TestCase):
    def _three(self) -> list[TimelineClip]:
        return [
            _clip(MEDIA_TYPE_VIDEO, original=5.0, start=0.0, duration=5.0),
            _clip(MEDIA_TYPE_VIDEO, original=5.0, start=5.0, duration=5.0),
            _clip(MEDIA_TYPE_VIDEO, original=5.0, start=10.0, duration=5.0),
        ]

    def test_move_clamped_between_neighbors(self) -> None:
        clips = self._three()
        middle = clips[1]
        # Sola aşırı taşıma → önceki klibin bitişine dayanır.
        self.assertAlmostEqual(clamp_move_in_track(clips, middle, -3.0), 5.0)
        # Sağa aşırı taşıma → sonraki klip başlangıcı - kendi süresi.
        self.assertAlmostEqual(clamp_move_in_track(clips, middle, 50.0), 5.0)

    def test_move_first_clip_clamped_to_zero(self) -> None:
        clips = self._three()
        self.assertAlmostEqual(clamp_move_in_track(clips, clips[0], -5.0), 0.0)

    def test_move_last_clip_unbounded_right(self) -> None:
        clips = self._three()
        self.assertAlmostEqual(clamp_move_in_track(clips, clips[2], 42.0), 42.0)

    def test_single_clip_free(self) -> None:
        clip = _clip(MEDIA_TYPE_VIDEO, original=5.0, start=0.0, duration=5.0)
        self.assertAlmostEqual(clamp_move_in_track([clip], clip, 7.0), 7.0)

    def test_resize_limited_by_next_clip(self) -> None:
        clips = self._three()
        # Orta klip 5-10 arasında; sonraki 10'da başlıyor → max süre 5.
        self.assertAlmostEqual(max_resize_duration(clips, clips[1]), 5.0)

    def test_resize_last_clip_unlimited(self) -> None:
        clips = self._three()
        self.assertEqual(max_resize_duration(clips, clips[2]), float("inf"))


class SliceSpeedTests(unittest.TestCase):
    def test_slice_speed(self) -> None:
        clip = TimelineClip(
            file_path=Path("dummy.wav"),
            media_type=MEDIA_TYPE_AUDIO,
            original_duration=10.0,
            source_start=1.0,
            source_duration=4.0,
            timeline_duration=2.0,
        )
        self.assertAlmostEqual(clip.speed, 2.0)
        self.assertAlmostEqual(clip.source_end, 5.0)

    def test_default_slice_is_full_file(self) -> None:
        clip = _clip(MEDIA_TYPE_AUDIO, original=8.0)
        self.assertAlmostEqual(clip.source_start, 0.0)
        self.assertAlmostEqual(clip.source_duration, 8.0)
        self.assertAlmostEqual(clip.timeline_duration, 8.0)

    def test_clamp_uses_source_duration(self) -> None:
        clip = TimelineClip(
            file_path=Path("dummy.wav"),
            media_type=MEDIA_TYPE_AUDIO,
            original_duration=100.0,
            source_duration=10.0,
        )
        # 10s dilim / 10x = 1.0s alt sınır; 10s / 0.1x = 100s üst sınır.
        self.assertAlmostEqual(clamp_timeline_duration(clip, 0.1), 1.0)
        self.assertAlmostEqual(clamp_timeline_duration(clip, 500.0), 100.0)


class SplitAudioClipTests(unittest.TestCase):
    def _audio(self) -> TimelineClip:
        return TimelineClip(
            file_path=Path("dummy.wav"),
            media_type=MEDIA_TYPE_AUDIO,
            original_duration=10.0,
            timeline_start=2.0,
            timeline_duration=5.0,  # hız 2.0x
        )

    def test_split_source_and_timeline_values(self) -> None:
        clip = self._audio()
        second = split_audio_clip(clip, 6.0)
        self.assertAlmostEqual(clip.source_start, 0.0)
        self.assertAlmostEqual(clip.source_duration, 6.0)
        self.assertAlmostEqual(clip.timeline_duration, 3.0)
        self.assertAlmostEqual(second.source_start, 6.0)
        self.assertAlmostEqual(second.source_duration, 4.0)
        self.assertAlmostEqual(second.timeline_duration, 2.0)

    def test_split_parts_are_adjacent(self) -> None:
        clip = self._audio()
        second = split_audio_clip(clip, 6.0)
        self.assertAlmostEqual(clip.timeline_end, second.timeline_start)

    def test_split_preserves_speed(self) -> None:
        clip = self._audio()
        second = split_audio_clip(clip, 6.0)
        self.assertAlmostEqual(clip.speed, 2.0)
        self.assertAlmostEqual(second.speed, 2.0)

    def test_split_near_edge_raises(self) -> None:
        with self.assertRaises(ValueError):
            split_audio_clip(self._audio(), 0.1)
        with self.assertRaises(ValueError):
            split_audio_clip(self._audio(), 9.9)

    def test_split_video_raises(self) -> None:
        with self.assertRaises(ValueError):
            split_audio_clip(_clip(MEDIA_TYPE_VIDEO, original=10.0), 5.0)

    def test_split_split_part_again(self) -> None:
        clip = self._audio()
        second = split_audio_clip(clip, 6.0)
        third = split_audio_clip(second, 2.0)
        self.assertAlmostEqual(second.source_start, 6.0)
        self.assertAlmostEqual(second.source_duration, 2.0)
        self.assertAlmostEqual(third.source_start, 8.0)
        self.assertAlmostEqual(third.source_duration, 2.0)
        self.assertAlmostEqual(second.timeline_end, third.timeline_start)


class ExportAtrimTests(unittest.TestCase):
    def test_atrim_in_export_command(self) -> None:
        from src.ffmpeg_utils import MediaInfo
        from src.timeline_export import build_export_command

        video = _clip(MEDIA_TYPE_VIDEO, original=10.0, duration=10.0)
        audio = TimelineClip(
            file_path=Path("dummy.wav"),
            media_type=MEDIA_TYPE_AUDIO,
            original_duration=10.0,
            timeline_start=1.0,
            timeline_duration=3.0,
            source_start=2.5,
            source_duration=6.0,
        )
        info = MediaInfo(
            duration=10.0, width=320, height=240, fps=25.0, has_video=True
        )
        cmd = build_export_command([video], [audio], info, Path("out.mp4"))
        filter_complex = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("atrim=start=2.500:duration=6.000", filter_complex)
        self.assertIn("asetpts=PTS-STARTPTS", filter_complex)
        self.assertIn("adelay=1000:all=1", filter_complex)


class PackSequentiallyTests(unittest.TestCase):
    def test_pack_removes_gaps_preserves_order(self) -> None:
        a = _clip(MEDIA_TYPE_VIDEO, original=5.0, start=3.0, duration=5.0)
        b = _clip(MEDIA_TYPE_VIDEO, original=4.0, start=20.0, duration=4.0)
        c = _clip(MEDIA_TYPE_VIDEO, original=2.0, start=0.5, duration=2.0)
        pack_sequentially([a, b, c])
        self.assertAlmostEqual(c.timeline_start, 0.0)
        self.assertAlmostEqual(a.timeline_start, 2.0)
        self.assertAlmostEqual(b.timeline_start, 7.0)


if __name__ == "__main__":
    unittest.main()
