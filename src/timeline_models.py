"""Timeline veri modeli ve hız hesaplama mantığı."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Sequence

MIN_TIMELINE_DURATION = 0.25
MIN_SPEED = 0.1
MAX_SPEED = 10.0
SNAP_STEP = 0.05

MEDIA_TYPE_VIDEO = "video"
MEDIA_TYPE_AUDIO = "audio"


@dataclass
class TimelineClip:
    """Timeline üzerindeki tek bir medya kartı.

    Klip, kaynak dosyanın bir dilimini temsil eder (source_start /
    source_duration); varsayılan dilim dosyanın tamamıdır. Kart boyutu
    dilimi kırpmaz; genişlik değişince oynatma hızı değişir:
    speed = source_duration / timeline_duration
    """

    file_path: Path
    media_type: str  # "video" | "audio"
    original_duration: float
    timeline_start: float = 0.0
    timeline_duration: float = field(default=0.0)
    source_start: float = 0.0
    source_duration: float = field(default=0.0)

    def __post_init__(self) -> None:
        if self.source_duration <= 0:
            self.source_duration = self.original_duration
        if self.timeline_duration <= 0:
            self.timeline_duration = self.source_duration

    @property
    def speed(self) -> float:
        """Oynatma hızı; kart kısaldıkça hızlanır, uzadıkça yavaşlar."""
        if self.timeline_duration <= 0:
            return 1.0
        return self.source_duration / self.timeline_duration

    @property
    def timeline_end(self) -> float:
        return self.timeline_start + self.timeline_duration

    @property
    def source_end(self) -> float:
        return self.source_start + self.source_duration


def snap_time(value: float, step: float = SNAP_STEP) -> float:
    """Zamanı en yakın snap adımına yuvarlar."""
    return round(value / step) * step


def clamp_timeline_duration(clip: TimelineClip, new_duration: float) -> float:
    """Yeni süreyi hem minimum süre hem hız limitlerine göre kırpar."""
    # speed = source_duration / duration olduğundan:
    # MAX_SPEED sınırı → minimum süre, MIN_SPEED sınırı → maksimum süre.
    min_duration = max(MIN_TIMELINE_DURATION, clip.source_duration / MAX_SPEED)
    max_duration = clip.source_duration / MIN_SPEED
    return min(max(new_duration, min_duration), max_duration)


def clamp_timeline_start(new_start: float) -> float:
    """Başlangıç zamanı negatif olamaz."""
    return max(0.0, new_start)


def build_atempo_chain(speed: float) -> str:
    """
    FFmpeg atempo filtresi zinciri üretir.

    atempo yalnızca 0.5–2.0 aralığını destekler; aralık dışı değerler
    zincire bölünür. Örn. 4.0 → 'atempo=2.0,atempo=2.0'.
    """
    if speed <= 0:
        raise ValueError(f"Geçersiz hız: {speed}")

    parts: list[float] = []
    remaining = speed
    while remaining > 2.0:
        parts.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        parts.append(0.5)
        remaining /= 0.5
    parts.append(remaining)

    return ",".join(f"atempo={part:g}" for part in parts)


def total_timeline_duration(clips: Iterable[Optional[TimelineClip]]) -> float:
    """Timeline'ın toplam süresi: kliplerin en geç bitiş zamanı."""
    ends = [clip.timeline_end for clip in clips if clip is not None]
    return max(ends) if ends else 0.0


def clamp_move_in_track(
    clips: Sequence[TimelineClip],
    clip: TimelineClip,
    new_start: float,
) -> float:
    """
    Çakışmaya izin verilmeyen track'te taşınan klibin başlangıcını sıkıştırır.

    Klip, önceki komşusunun bitişi ile sonraki komşusunun başlangıcı
    arasında kalır; track'te tek klipse yalnız 0'a sıkıştırılır.
    """
    lower = 0.0
    upper = float("inf")
    for other in clips:
        if other is clip:
            continue
        # Klibin mevcut konumuna göre komşuları belirle (orta noktadan).
        if other.timeline_start + other.timeline_duration / 2 <= (
            clip.timeline_start + clip.timeline_duration / 2
        ):
            lower = max(lower, other.timeline_end)
        else:
            upper = min(upper, other.timeline_start - clip.timeline_duration)
    if upper < lower:
        # Aralık kalmadıysa klip yerinde kalır.
        return clip.timeline_start
    return min(max(new_start, lower), upper)


def max_resize_duration(
    clips: Sequence[TimelineClip],
    clip: TimelineClip,
) -> float:
    """
    Çakışmasız track'te sağ kenar boyutlandırmasının üst süre sınırı.

    Sonraki klibin başlangıcını geçemez; sonraki klip yoksa sınırsızdır.
    """
    next_starts = [
        other.timeline_start
        for other in clips
        if other is not clip and other.timeline_start >= clip.timeline_end - 1e-9
    ]
    if not next_starts:
        return float("inf")
    return min(next_starts) - clip.timeline_start


def assign_audio_lanes(audio_clips: Sequence[TimelineClip]) -> list[int]:
    """
    Çakışan ses kliplerine farklı şerit indeksleri atar (açgözlü boyama).

    Dönen liste `audio_clips` ile aynı sıradadır; çakışmayanlar mümkün olan
    en üst (küçük indeksli) şeridi paylaşır.
    """
    order = sorted(range(len(audio_clips)), key=lambda i: audio_clips[i].timeline_start)
    lanes: list[int] = [0] * len(audio_clips)
    lane_ends: list[float] = []  # şerit indeksi -> son bitiş zamanı
    for index in order:
        clip = audio_clips[index]
        for lane, end in enumerate(lane_ends):
            if clip.timeline_start >= end - 1e-9:
                lanes[index] = lane
                lane_ends[lane] = clip.timeline_end
                break
        else:
            lanes[index] = len(lane_ends)
            lane_ends.append(clip.timeline_end)
    return lanes


def split_audio_clip(clip: TimelineClip, source_offset: float) -> TimelineClip:
    """
    Ses klibini dilim içi kaynak-saniye offset'inden ikiye böler.

    Mevcut klip ilk parça olur; yeni oluşturulan ikinci parça döndürülür ve
    ilk parçanın hemen bitişiğinde başlar. Her iki parça da klibin hızını
    korur; toplam kaynak/timeline süresi değişmez.
    """
    if clip.media_type != MEDIA_TYPE_AUDIO:
        raise ValueError("Yalnızca ses klipleri bölünebilir.")

    speed = clip.speed
    first_timeline = source_offset / speed
    second_timeline = clip.timeline_duration - first_timeline
    if (
        first_timeline < MIN_TIMELINE_DURATION
        or second_timeline < MIN_TIMELINE_DURATION
    ):
        raise ValueError(
            "Bölme noktası kenara çok yakın; her parça en az "
            f"{MIN_TIMELINE_DURATION:.2f}s olmalı."
        )

    second = TimelineClip(
        file_path=clip.file_path,
        media_type=MEDIA_TYPE_AUDIO,
        original_duration=clip.original_duration,
        timeline_start=clip.timeline_start + first_timeline,
        timeline_duration=second_timeline,
        source_start=clip.source_start + source_offset,
        source_duration=clip.source_duration - source_offset,
    )

    clip.source_duration = source_offset
    clip.timeline_duration = first_timeline
    return second


def pack_sequentially(clips: Sequence[TimelineClip]) -> None:
    """Klipleri başlangıç sırasına göre 0'dan itibaren boşluksuz dizer."""
    cursor = 0.0
    for clip in sorted(clips, key=lambda c: c.timeline_start):
        clip.timeline_start = cursor
        cursor = clip.timeline_end
