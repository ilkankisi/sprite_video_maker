"""Dosya ve klasör yardımcı fonksiyonları."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Iterable

SUPPORTED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}
SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".webm", ".mkv"}


def ensure_directory(path: Path) -> Path:
    """Klasör yoksa oluşturur ve yolu döndürür."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_supported_image(path: Path) -> bool:
    """Dosya uzantısının desteklenen görsel formatlardan biri olup olmadığını kontrol eder."""
    return path.suffix.lower() in SUPPORTED_IMAGE_EXTENSIONS


def is_supported_video(path: Path) -> bool:
    """Dosya uzantısının desteklenen video formatlardan biri olup olmadığını kontrol eder."""
    return path.suffix.lower() in SUPPORTED_VIDEO_EXTENSIONS


def ensure_mp4_extension(filename: str) -> str:
    """Dosya adı .mp4 ile bitmiyorsa uzantıyı ekler."""
    name = filename.strip()
    if not name:
        return "output_video.mp4"
    if not name.lower().endswith(".mp4"):
        return f"{name}.mp4"
    return name


def sanitize_stem(filename: str) -> str:
    """Video dosya adından uzantısız güvenli bir kök ad üretir."""
    stem = Path(ensure_mp4_extension(filename)).stem
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in stem)
    return cleaned or "output_video"


def open_path(path: Path) -> None:
    """Dosya veya klasörü işletim sisteminin varsayılan uygulamasıyla açar."""
    target = str(path.resolve())
    system = platform.system()

    if system == "Windows":
        os.startfile(target)  # type: ignore[attr-defined]
        return

    if system == "Darwin":
        subprocess.run(["open", target], check=False)
        return

    subprocess.run(["xdg-open", target], check=False)


def clear_directory(path: Path) -> None:
    """Klasör içeriğini siler; klasörün kendisini korur."""
    if not path.exists():
        return

    for item in path.iterdir():
        if item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
        else:
            try:
                item.unlink(missing_ok=True)
            except OSError:
                pass


def remove_paths(paths: Iterable[Path]) -> None:
    """Verilen dosya veya klasör yollarını güvenli şekilde siler."""
    for path in paths:
        if not path.exists():
            continue
        try:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass
