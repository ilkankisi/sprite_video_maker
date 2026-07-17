"""Timeline veri modeli ve hız hesaplama mantığı."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

MIN_TIMELINE_DURATION = 0.25
MIN_SPEED = 0.1
MAX_SPEED = 10.0
SNAP_STEP = 0.05

MEDIA_TYPE_VIDEO = "video"
MEDIA_TYPE_AUDIO = "audio"


@dataclass
class TimelineClip:
    """Timeline üzerindeki tek bir medya kartı.

    Kart boyutu medyayı kırpmaz; genişlik değişince oynatma hızı değişir:
    speed = original_duration / timeline_duration
    """

    file_path: Path
    media_type: str  # "video" | "audio"
    original_duration: float
    timeline_start: float = 0.0
    timeline_duration: float = field(default=0.0)

    def __post_init__(self) -> None:
        if self.timeline_duration <= 0:
            self.timeline_duration = self.original_duration

    @property
    def speed(self) -> float:
        """Oynatma hızı; kart kısaldıkça hızlanır, uzadıkça yavaşlar."""
        if self.timeline_duration <= 0:
            return 1.0
        return self.original_duration / self.timeline_duration

    @property
    def timeline_end(self) -> float:
        return self.timeline_start + self.timeline_duration


def snap_time(value: float, step: float = SNAP_STEP) -> float:
    """Zamanı en yakın snap adımına yuvarlar."""
    return round(value / step) * step


def clamp_timeline_duration(clip: TimelineClip, new_duration: float) -> float:
    """Yeni süreyi hem minimum süre hem hız limitlerine göre kırpar."""
    # speed = original / duration olduğundan:
    # MAX_SPEED sınırı → minimum süre, MIN_SPEED sınırı → maksimum süre.
    min_duration = max(MIN_TIMELINE_DURATION, clip.original_duration / MAX_SPEED)
    max_duration = clip.original_duration / MIN_SPEED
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


def total_timeline_duration(
    video: Optional[TimelineClip],
    audio: Optional[TimelineClip],
) -> float:
    """Timeline'ın toplam süresi: kartların en geç bitiş zamanı."""
    ends = [clip.timeline_end for clip in (video, audio) if clip is not None]
    return max(ends) if ends else 0.0
