"""Ses paneli: seçili ses klibini büyük waveform'da dinletme ve bölme."""

from __future__ import annotations

import logging
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk

from src.ffmpeg_utils import SUBPROCESS_FLAGS, find_ffmpeg
from src.media_visuals import TEMP_DIR
from src.timeline_models import MIN_TIMELINE_DURATION, TimelineClip
from src.timeline_canvas import slice_peaks

logger = logging.getLogger(__name__)

WAVE_HEIGHT = 120
WAVE_BG = "#1a1a1e"
WAVE_COLOR = "#57b45f"
WAVE_MID = "#2e5d34"
MARKER_COLOR = "#e05555"
PROGRESS_COLOR = "#f2c14e"
TEXT_COLOR = "#8a8a94"
TICK_MS = 40

PLACEHOLDER = "Bölmek için timeline'dan bir ses kartı seçin."
SLICE_WAV = TEMP_DIR / "audio_panel_slice.wav"


def _init_mixer() -> tuple[bool, str]:
    """pygame mixer'ı tembel başlatır; (başarı, hata) döndürür."""
    try:
        import os

        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame

        if not pygame.mixer.get_init():
            pygame.mixer.init()
        return True, ""
    except ModuleNotFoundError:
        return False, "pygame kurulu değil (pip install pygame)"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


class AudioPanel(ctk.CTkFrame):
    """Seçili ses klibinin dilimini gösteren dinleme/bölme paneli.

    Dinleme, önizleme oynatıcısının `mixer.music`'i ile çakışmaması için
    `pygame.mixer.Sound` + ayrı bir kanal üzerinden yapılır.
    """

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        on_split: Callable[[TimelineClip, float], None],
        **kwargs: object,
    ) -> None:
        super().__init__(master, fg_color="transparent", **kwargs)
        self._on_split = on_split

        self._clip: Optional[TimelineClip] = None
        self._peaks: list[float] = []
        # Bölme/oynatma konumları dilim içi kaynak-saniye cinsindendir.
        self._split_offset: Optional[float] = None
        self._playing = False
        self._preparing = False
        self._play_from = 0.0
        self._play_started = 0.0
        self._tick_job: Optional[str] = None
        self._channel: Optional[object] = None
        self._sound: Optional[object] = None

        self.grid_columnconfigure(0, weight=1)
        self._build_ui()
        self._show_placeholder()

    # ------------------------------------------------------------------ #
    # UI
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        self.info_label = ctk.CTkLabel(self, text=PLACEHOLDER, anchor="w")
        self.info_label.grid(row=0, column=0, sticky="ew", pady=(0, 4))

        self.wave = tk.Canvas(
            self, bg=WAVE_BG, height=WAVE_HEIGHT, highlightthickness=0
        )
        self.wave.grid(row=1, column=0, sticky="ew")
        self.wave.bind("<Button-1>", self._on_wave_click)
        self.wave.bind("<Configure>", lambda _e: self._redraw())

        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        controls.grid_columnconfigure(3, weight=1)

        self.play_btn = ctk.CTkButton(
            controls, text="Dinle", width=90, command=self._toggle_play,
            state="disabled",
        )
        self.play_btn.grid(row=0, column=0, padx=(0, 12))

        self.marker_label = ctk.CTkLabel(controls, text="Bölme: —", width=110)
        self.marker_label.grid(row=0, column=1, padx=(0, 12))

        self.split_btn = ctk.CTkButton(
            controls, text="Bu Noktadan Böl", command=self._do_split,
            state="disabled",
        )
        self.split_btn.grid(row=0, column=2)

        self.warning_label = ctk.CTkLabel(
            controls, text="", text_color="#f2c14e", anchor="e"
        )
        self.warning_label.grid(row=0, column=3, sticky="ew", padx=(12, 0))

    # ------------------------------------------------------------------ #
    # Genel API
    # ------------------------------------------------------------------ #

    def load(self, clip: Optional[TimelineClip], peaks: Optional[list[float]]) -> None:
        """Seçili ses klibinin dilimini panele yükler; None ise temizler."""
        self.stop()
        self._clip = clip
        self._split_offset = None
        self.warning_label.configure(text="")
        if clip is None:
            self._peaks = []
            self._show_placeholder()
            return

        self._peaks = slice_peaks(peaks, clip) if peaks else []
        self.info_label.configure(
            text=(
                f"{clip.file_path.name} — dilim "
                f"{clip.source_start:.2f}s → {clip.source_end:.2f}s "
                f"({clip.source_duration:.2f}s), timeline'da {clip.speed:.2f}x"
            )
        )
        self.play_btn.configure(state="normal", text="Dinle")
        self._update_marker_ui()
        self._redraw()

    def refresh(self, peaks: Optional[list[float]]) -> None:
        """Aynı klip için waveform verisi sonradan geldiğinde çağrılır."""
        if self._clip is not None:
            self.load(self._clip, peaks)

    @property
    def clip(self) -> Optional[TimelineClip]:
        return self._clip

    def destroy(self) -> None:  # noqa: D102
        self._cancel_tick()
        self._stop_sound()
        super().destroy()

    # ------------------------------------------------------------------ #
    # Çizim
    # ------------------------------------------------------------------ #

    def _show_placeholder(self) -> None:
        self.info_label.configure(text=PLACEHOLDER)
        self.play_btn.configure(state="disabled", text="Dinle")
        self.split_btn.configure(state="disabled")
        self.marker_label.configure(text="Bölme: —")
        self.wave.delete("all")
        self.wave.create_text(
            max(10, self.wave.winfo_width() // 2),
            WAVE_HEIGHT // 2,
            text=PLACEHOLDER,
            fill=TEXT_COLOR,
            font=("Segoe UI", 11),
        )

    def _redraw(self) -> None:
        if self._clip is None:
            self._show_placeholder()
            return
        self.wave.delete("all")
        width = max(1, self.wave.winfo_width())
        mid = WAVE_HEIGHT / 2
        self.wave.create_line(0, mid, width, mid, fill=WAVE_MID)

        if self._peaks:
            count = len(self._peaks)
            half = WAVE_HEIGHT / 2 - 4
            step = max(1, int(count / max(1, width / 2)))
            for i in range(0, count, step):
                x = (i / count) * width
                amplitude = max(1.0, self._peaks[i] * half)
                self.wave.create_line(
                    x, mid - amplitude, x, mid + amplitude, fill=WAVE_COLOR
                )
        else:
            self.wave.create_text(
                width // 2, mid,
                text="Waveform hazırlanıyor...",
                fill=TEXT_COLOR, font=("Segoe UI", 10),
            )

        if self._split_offset is not None:
            x = self._offset_to_x(self._split_offset)
            self.wave.create_line(
                x, 0, x, WAVE_HEIGHT, fill=MARKER_COLOR, width=2, tags="marker"
            )
            self.wave.create_polygon(
                x - 5, 0, x + 5, 0, x, 9,
                fill=MARKER_COLOR, outline="", tags="marker",
            )
        self._draw_progress(self._play_from if not self._playing else None)

    def _draw_progress(self, at: Optional[float]) -> None:
        self.wave.delete("progress")
        if self._clip is None:
            return
        offset = at if at is not None else self._current_play_offset()
        if offset <= 0:
            return
        x = self._offset_to_x(offset)
        self.wave.create_line(
            x, 0, x, WAVE_HEIGHT, fill=PROGRESS_COLOR, tags="progress"
        )

    def _offset_to_x(self, offset: float) -> float:
        if self._clip is None or self._clip.source_duration <= 0:
            return 0.0
        width = max(1, self.wave.winfo_width())
        return (offset / self._clip.source_duration) * width

    def _x_to_offset(self, x: float) -> float:
        if self._clip is None:
            return 0.0
        width = max(1, self.wave.winfo_width())
        ratio = min(1.0, max(0.0, x / width))
        return ratio * self._clip.source_duration

    # ------------------------------------------------------------------ #
    # Bölme işaretçisi
    # ------------------------------------------------------------------ #

    def _on_wave_click(self, event: tk.Event) -> None:
        if self._clip is None:
            return
        self._split_offset = self._x_to_offset(event.x)
        self._update_marker_ui()
        self._redraw()

    def _update_marker_ui(self) -> None:
        if self._clip is None or self._split_offset is None:
            self.marker_label.configure(text="Bölme: —")
            self.split_btn.configure(state="disabled")
            return
        self.marker_label.configure(text=f"Bölme: {self._split_offset:.2f}s")
        self.split_btn.configure(state="normal")

    def _do_split(self) -> None:
        if self._clip is None or self._split_offset is None:
            return
        clip = self._clip
        speed = clip.speed
        first = self._split_offset / speed
        second = clip.timeline_duration - first
        if first < MIN_TIMELINE_DURATION or second < MIN_TIMELINE_DURATION:
            self.warning_label.configure(
                text=(
                    "Bölme noktası kenara çok yakın "
                    f"(her parça ≥ {MIN_TIMELINE_DURATION:.2f}s olmalı)."
                )
            )
            return
        self.stop()
        self._on_split(clip, self._split_offset)

    # ------------------------------------------------------------------ #
    # Dinleme (pygame.mixer.Sound + ayrı kanal)
    # ------------------------------------------------------------------ #

    def _toggle_play(self) -> None:
        if self._playing or self._preparing:
            self.stop()
        else:
            self._start_play()

    def _start_play(self) -> None:
        if self._clip is None:
            return
        ok, error = _init_mixer()
        if not ok:
            self.warning_label.configure(text=f"Ses çalınamıyor: {error}")
            return
        self.warning_label.configure(text="")

        offset = self._split_offset or 0.0
        if offset >= self._clip.source_duration - 0.05:
            offset = 0.0
        self._play_from = offset
        self._preparing = True
        self.play_btn.configure(text="Durdur")
        clip = self._clip
        threading.Thread(
            target=self._prepare_and_play, args=(clip, offset), daemon=True
        ).start()

    def _prepare_and_play(self, clip: TimelineClip, offset: float) -> None:
        """Dilimi (işaretçiden itibaren) WAV'a çıkarır ve çalmaya başlar."""
        try:
            wav = self._extract_slice(clip, offset)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Ses dilimi çıkarılamadı: %s", exc)
            self.after(0, lambda: self._on_play_failed(str(exc)))
            return
        self.after(0, lambda: self._play_wav(clip, wav, offset))

    def _extract_slice(self, clip: TimelineClip, offset: float) -> Path:
        ffmpeg = find_ffmpeg()
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        start = clip.source_start + offset
        duration = clip.source_duration - offset
        cmd = [
            ffmpeg, "-y",
            "-ss", f"{start:.3f}",
            "-t", f"{duration:.3f}",
            "-i", str(clip.file_path),
            "-ac", "2",
            "-ar", "44100",
            "-c:a", "pcm_s16le",
            "-v", "error",
            str(SLICE_WAV),
        ]
        result = subprocess.run(
            cmd, capture_output=True, creationflags=SUBPROCESS_FLAGS
        )
        if result.returncode != 0 or not SLICE_WAV.exists():
            raise RuntimeError(
                result.stderr.decode(errors="replace")[-200:] or "FFmpeg hatası"
            )
        return SLICE_WAV

    def _play_wav(self, clip: TimelineClip, wav: Path, offset: float) -> None:
        self._preparing = False
        # Hazırlık sırasında seçim değiştiyse veya durdurulduysa çalma.
        if self._clip is not clip or self.play_btn.cget("text") != "Durdur":
            return
        try:
            import pygame

            self._sound = pygame.mixer.Sound(str(wav))
            self._channel = self._sound.play()
        except Exception as exc:  # noqa: BLE001
            self._on_play_failed(str(exc))
            return
        self._playing = True
        self._play_from = offset
        self._play_started = time.monotonic()
        self._schedule_tick()

    def _on_play_failed(self, message: str) -> None:
        self._preparing = False
        self._playing = False
        self.play_btn.configure(text="Dinle")
        self.warning_label.configure(text=f"Ses çalınamıyor: {message}")

    def stop(self) -> None:
        """Dinlemeyi durdurur (panel içi ses; önizleme sesine dokunmaz)."""
        self._preparing = False
        self._playing = False
        self._cancel_tick()
        self._stop_sound()
        self._play_from = self._split_offset or 0.0
        if self._clip is not None:
            self.play_btn.configure(text="Dinle")
        self.wave.delete("progress")

    def _stop_sound(self) -> None:
        try:
            if self._sound is not None:
                self._sound.stop()
        except Exception:  # noqa: BLE001
            pass
        self._sound = None
        self._channel = None

    def _current_play_offset(self) -> float:
        if not self._playing:
            return 0.0
        return self._play_from + (time.monotonic() - self._play_started)

    def _schedule_tick(self) -> None:
        self._tick_job = self.after(TICK_MS, self._tick)

    def _cancel_tick(self) -> None:
        if self._tick_job is not None:
            self.after_cancel(self._tick_job)
            self._tick_job = None

    def _tick(self) -> None:
        self._tick_job = None
        if not self._playing or self._clip is None:
            return
        busy = False
        try:
            busy = bool(self._channel is not None and self._channel.get_busy())
        except Exception:  # noqa: BLE001
            busy = False
        offset = self._current_play_offset()
        if not busy or offset >= self._clip.source_duration:
            self.stop()
            return
        self._draw_progress(offset)
        self._schedule_tick()
