"""Video thumbnail ve ses waveform üretimi (FFmpeg tabanlı)."""

from __future__ import annotations

import hashlib
import logging
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

from src.ffmpeg_utils import PROJECT_ROOT, SUBPROCESS_FLAGS, find_ffmpeg

logger = logging.getLogger(__name__)

TEMP_DIR = PROJECT_ROOT / "temp"
THUMB_HEIGHT = 48


def _cache_key(path: Path) -> str:
    """Dosya yolu + mtime'dan önbellek anahtarı üretir."""
    stamp = f"{path.resolve()}:{path.stat().st_mtime_ns}"
    return hashlib.md5(stamp.encode("utf-8")).hexdigest()[:12]


def generate_thumbnails(
    video_path: Path,
    duration: float,
    count: int = 6,
) -> list[Image.Image]:
    """
    Videodan eşit aralıklı küçük kareler üretir.

    Kareler temp/ altına önbelleklenir; aynı dosya için yeniden üretilmez.
    """
    ffmpeg = find_ffmpeg()
    cache_dir = TEMP_DIR / f"thumbs_{_cache_key(video_path)}"
    cache_dir.mkdir(parents=True, exist_ok=True)

    images: list[Image.Image] = []
    for index in range(count):
        target = cache_dir / f"thumb_{index:02d}.png"
        if not target.exists():
            # Son kareye tam denk gelmemek için hafif içeriden örnekle.
            timestamp = duration * (index + 0.5) / count
            cmd = [
                ffmpeg,
                "-y",
                "-ss", f"{timestamp:.3f}",
                "-i", str(video_path),
                "-frames:v", "1",
                "-vf", f"scale=-2:{THUMB_HEIGHT}",
                str(target),
            ]
            result = subprocess.run(
                cmd,
                capture_output=True,
                creationflags=SUBPROCESS_FLAGS,
            )
            if result.returncode != 0 or not target.exists():
                logger.warning(
                    "Thumbnail üretilemedi (%s): %s",
                    timestamp,
                    result.stderr.decode(errors="replace")[-200:],
                )
                continue
        try:
            with Image.open(target) as img:
                images.append(img.convert("RGB").copy())
        except OSError as exc:
            logger.warning("Thumbnail okunamadı: %s", exc)
    return images


def generate_waveform_peaks(audio_path: Path, samples: int = 400) -> list[float]:
    """
    Ses dosyasından normalize (0..1) tepe değerleri çıkarır.

    FFmpeg ile mono 8 kHz s16le PCM alınır, numpy ile bloklara bölünüp
    her bloğun mutlak tepe değeri hesaplanır.
    """
    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-v", "error",
        "-i", str(audio_path),
        "-ac", "1",
        "-ar", "8000",
        "-f", "s16le",
        "-",
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        creationflags=SUBPROCESS_FLAGS,
    )
    if result.returncode != 0 or not result.stdout:
        logger.warning(
            "Waveform PCM alınamadı: %s",
            result.stderr.decode(errors="replace")[-200:],
        )
        return []

    data = np.frombuffer(result.stdout, dtype=np.int16)
    if data.size == 0:
        return []

    block_size = max(1, data.size // samples)
    usable = data[: block_size * (data.size // block_size)]
    blocks = usable.reshape(-1, block_size)
    peaks = np.abs(blocks).max(axis=1).astype(np.float64)

    max_peak = peaks.max()
    if max_peak <= 0:
        return [0.0] * len(peaks)
    return (peaks / max_peak).tolist()
