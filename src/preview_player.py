"""Gömülü önizleme oynatıcısı: OpenCV kare döngüsü + pygame ses."""

from __future__ import annotations

import logging
import time
import tkinter as tk
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
import cv2
from PIL import Image, ImageTk

logger = logging.getLogger(__name__)

VIEW_HEIGHT = 240
VIEW_BG = "#101014"
STALE_BG = "#3a2f10"
STALE_TEXT = "#f2c14e"
FRAME_TICK_MS = 15


def _init_mixer() -> tuple[bool, str]:
    """
    pygame mixer'ı tembel başlatır.

    (başarı, hata_mesajı) döndürür; başarısızsa ses devre dışı kalır ve
    mesaj arayüzde gösterilir.
    """
    try:
        import os

        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame

        if not pygame.mixer.get_init():
            pygame.mixer.init()
        return True, ""
    except ModuleNotFoundError:
        message = "pygame kurulu değil (pip install pygame)"
        logger.warning("pygame mixer başlatılamadı, ses devre dışı: %s", message)
        return False, message
    except Exception as exc:  # noqa: BLE001
        logger.warning("pygame mixer başlatılamadı, ses devre dışı: %s", exc)
        return False, str(exc)


class PreviewPlayer(ctk.CTkFrame):
    """Önizleme MP4'ünü görüntü + ses senkronuyla oynatan widget."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        on_time_changed: Optional[Callable[[float], None]] = None,
        **kwargs: object,
    ) -> None:
        super().__init__(master, fg_color="transparent", **kwargs)
        self._on_time_changed = on_time_changed

        self._capture: Optional[cv2.VideoCapture] = None
        self._video_path: Optional[Path] = None
        self._audio_path: Optional[Path] = None
        self._audio_ready = False

        self._fps = 25.0
        self._duration = 0.0
        self._frame_count = 0
        self._next_frame_index = 0

        self._playing = False
        self._position = 0.0  # duraklatıldığında/dururken geçerli zaman
        self._clock_start = 0.0  # play anındaki duvar saati
        self._clock_offset = 0.0  # play anındaki timeline zamanı
        self._tick_job: Optional[str] = None
        self._stale = False
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._last_image: Optional[Image.Image] = None
        self._slider_dragging = False

        self.grid_columnconfigure(0, weight=1)
        self._build_ui()
        self._show_placeholder("Önizleme yok — 'Önizlemeyi Güncelle' ile oluşturun.")

    # ------------------------------------------------------------------ #
    # UI
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        self.view = tk.Canvas(
            self, bg=VIEW_BG, height=VIEW_HEIGHT, highlightthickness=0
        )
        self.view.grid(row=0, column=0, sticky="ew")
        self.view.bind("<Configure>", lambda _e: self._redraw_current())

        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        controls.grid_columnconfigure(3, weight=1)

        self.play_btn = ctk.CTkButton(
            controls, text="Oynat", width=90, command=self.toggle_play,
            state="disabled",
        )
        self.play_btn.grid(row=0, column=0, padx=(0, 6))

        self.stop_btn = ctk.CTkButton(
            controls, text="Durdur", width=70, command=self.stop, state="disabled"
        )
        self.stop_btn.grid(row=0, column=1, padx=(0, 12))

        self.time_label = ctk.CTkLabel(controls, text="0.00 / 0.00s", width=110)
        self.time_label.grid(row=0, column=2, padx=(0, 8))

        self.seek_slider = ctk.CTkSlider(
            controls, from_=0.0, to=1.0, command=self._on_slider_move,
            state="disabled",
        )
        self.seek_slider.set(0.0)
        self.seek_slider.grid(row=0, column=3, sticky="ew")
        self.seek_slider.bind("<Button-1>", lambda _e: self._set_slider_drag(True))
        self.seek_slider.bind("<ButtonRelease-1>", self._on_slider_release)

        self.audio_warning_label = ctk.CTkLabel(
            self, text="", text_color="#f2c14e", anchor="w"
        )
        self.audio_warning_label.grid(row=2, column=0, sticky="ew", pady=(2, 0))

    def _show_placeholder(self, message: str) -> None:
        self.view.delete("all")
        self.view.create_text(
            max(10, self.view.winfo_width() // 2),
            VIEW_HEIGHT // 2,
            text=message,
            fill="#8a8a94",
            font=("Segoe UI", 11),
        )

    # ------------------------------------------------------------------ #
    # Yükleme / temizleme
    # ------------------------------------------------------------------ #

    def load(self, mp4_path: Path, ogg_path: Optional[Path]) -> None:
        """Önizleme dosyasını açar, ilk kareyi gösterir."""
        self.stop()
        self._release_capture()

        capture = cv2.VideoCapture(str(mp4_path))
        if not capture.isOpened():
            self._show_placeholder("Önizleme dosyası açılamadı.")
            return

        self._capture = capture
        self._video_path = mp4_path
        self._fps = capture.get(cv2.CAP_PROP_FPS) or 25.0
        if self._fps <= 0:
            self._fps = 25.0
        self._frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self._duration = self._frame_count / self._fps if self._frame_count else 0.0
        self._next_frame_index = 0
        self._position = 0.0
        self._stale = False

        self._audio_path = ogg_path if ogg_path and ogg_path.exists() else None
        self._audio_ready = False
        warning = ""
        if self._audio_path is not None:
            ok, error = _init_mixer()
            self._audio_ready = ok
            if not ok:
                warning = f"Ses çalınamıyor: {error}"
        self.audio_warning_label.configure(text=warning)

        self.play_btn.configure(state="normal", text="Oynat")
        self.stop_btn.configure(state="normal")
        self.seek_slider.configure(state="normal")
        self._render_frame_at(0.0)
        self._update_time_ui(0.0)

    def _release_capture(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None

    def unload(self) -> None:
        """Oynatıcıyı kapatır (dosya kilitleri kalksın diye export öncesi çağrılır)."""
        self.stop()
        self._release_capture()
        self._stop_audio(unload_file=True)
        self._video_path = None
        self._audio_path = None
        self._audio_ready = False
        self._last_image = None
        self.audio_warning_label.configure(text="")
        self.play_btn.configure(state="disabled")
        self.stop_btn.configure(state="disabled")
        self.seek_slider.configure(state="disabled")
        self._show_placeholder("Önizleme yok — 'Önizlemeyi Güncelle' ile oluşturun.")

    def destroy(self) -> None:  # noqa: D102
        self._cancel_tick()
        self._release_capture()
        self._stop_audio(unload_file=True)
        super().destroy()

    # ------------------------------------------------------------------ #
    # Oynatma kontrolü
    # ------------------------------------------------------------------ #

    @property
    def is_loaded(self) -> bool:
        return self._capture is not None

    @property
    def is_playing(self) -> bool:
        return self._playing

    def toggle_play(self) -> None:
        if not self.is_loaded:
            return
        if self._playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        if not self.is_loaded or self._playing:
            return
        if self._duration > 0 and self._position >= self._duration - 0.02:
            self._position = 0.0
            self._seek_capture(0.0)

        self._playing = True
        self._clock_start = time.monotonic()
        self._clock_offset = self._position
        self._start_audio(self._position)
        self.play_btn.configure(text="Duraklat")
        self._schedule_tick()

    def pause(self) -> None:
        if not self._playing:
            return
        self._position = self._current_clock_time()
        self._playing = False
        self._cancel_tick()
        self._pause_audio()
        self.play_btn.configure(text="Oynat")

    def stop(self) -> None:
        was_loaded = self.is_loaded
        self._playing = False
        self._cancel_tick()
        self._stop_audio()
        self._position = 0.0
        self.play_btn.configure(text="Oynat")
        if was_loaded:
            self._seek_capture(0.0)
            self._render_frame_at(0.0)
            self._update_time_ui(0.0)

    def seek(self, seconds: float) -> None:
        """Belirtilen zamana atlar; oynatma sürüyorsa devam eder."""
        if not self.is_loaded:
            return
        seconds = min(max(0.0, seconds), max(0.0, self._duration - 0.01))
        was_playing = self._playing

        self._cancel_tick()
        self._stop_audio()
        self._playing = False
        self._position = seconds
        self._seek_capture(seconds)
        self._render_next_frame()
        self._update_time_ui(seconds)

        if was_playing:
            self.play()

    def mark_stale(self) -> None:
        """Timeline değişti; önizlemenin eski olduğunu görsel olarak belirtir."""
        self._stale = True
        self._redraw_current()

    # ------------------------------------------------------------------ #
    # Ses
    # ------------------------------------------------------------------ #

    def _start_audio(self, offset: float) -> None:
        if not self._audio_ready or self._audio_path is None:
            return
        try:
            import pygame

            pygame.mixer.music.load(str(self._audio_path))
            pygame.mixer.music.play(start=offset)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Ses başlatılamadı: %s", exc)

    def _pause_audio(self) -> None:
        if not self._audio_ready:
            return
        try:
            import pygame

            pygame.mixer.music.pause()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Ses duraklatılamadı: %s", exc)

    def _stop_audio(self, unload_file: bool = False) -> None:
        try:
            import pygame

            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
                if unload_file:
                    pygame.mixer.music.unload()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ #
    # Kare döngüsü
    # ------------------------------------------------------------------ #

    def _current_clock_time(self) -> float:
        return self._clock_offset + (time.monotonic() - self._clock_start)

    def _schedule_tick(self) -> None:
        self._tick_job = self.after(FRAME_TICK_MS, self._tick)

    def _cancel_tick(self) -> None:
        if self._tick_job is not None:
            self.after_cancel(self._tick_job)
            self._tick_job = None

    def _tick(self) -> None:
        self._tick_job = None
        if not self._playing or self._capture is None:
            return

        now = self._current_clock_time()
        if self._duration > 0 and now >= self._duration:
            self._playing = False
            self._position = self._duration
            self._stop_audio()
            self.play_btn.configure(text="Oynat")
            self._update_time_ui(self._duration)
            return

        target_frame = int(now * self._fps)
        if target_frame >= self._next_frame_index:
            # Geride kaldıysak arada kalan kareleri atla (decode edip çizme).
            while self._next_frame_index < target_frame:
                if not self._capture.grab():
                    break
                self._next_frame_index += 1
            self._render_next_frame()

        self._update_time_ui(now)
        self._schedule_tick()

    def _seek_capture(self, seconds: float) -> None:
        if self._capture is None:
            return
        frame_index = int(seconds * self._fps)
        self._capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        self._next_frame_index = frame_index

    def _render_frame_at(self, seconds: float) -> None:
        self._seek_capture(seconds)
        self._render_next_frame()

    def _render_next_frame(self) -> None:
        if self._capture is None:
            return
        ok, frame = self._capture.read()
        if not ok:
            return
        self._next_frame_index += 1

        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = Image.fromarray(frame)
        self._draw_image(image)

    def _draw_image(self, image: Image.Image) -> None:
        view_width = max(1, self.view.winfo_width())
        view_height = max(1, self.view.winfo_height())

        scale = min(view_width / image.width, view_height / image.height)
        new_size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
        resized = image.resize(new_size, Image.BILINEAR)

        self._last_image = image
        self._photo = ImageTk.PhotoImage(resized)
        self.view.delete("all")
        self.view.create_image(
            view_width // 2, view_height // 2, image=self._photo, anchor="center"
        )
        if self._stale:
            self.view.create_rectangle(
                0, 0, view_width, 24, fill=STALE_BG, outline=""
            )
            self.view.create_text(
                view_width // 2, 12,
                text="Önizleme güncel değil — 'Önizlemeyi Güncelle'ye basın.",
                fill=STALE_TEXT, font=("Segoe UI", 10, "bold"),
            )

    def _redraw_current(self) -> None:
        if getattr(self, "_last_image", None) is not None:
            self._draw_image(self._last_image)
        elif not self.is_loaded:
            self._show_placeholder(
                "Önizleme yok — 'Önizlemeyi Güncelle' ile oluşturun."
            )

    # ------------------------------------------------------------------ #
    # Zaman göstergesi / slider
    # ------------------------------------------------------------------ #

    def _update_time_ui(self, seconds: float) -> None:
        self.time_label.configure(
            text=f"{seconds:.2f} / {self._duration:.2f}s"
        )
        if not self._slider_dragging and self._duration > 0:
            self.seek_slider.set(min(1.0, seconds / self._duration))
        if self._on_time_changed is not None:
            self._on_time_changed(seconds)

    def _set_slider_drag(self, dragging: bool) -> None:
        if self.is_loaded:
            self._slider_dragging = dragging

    def _on_slider_move(self, value: float) -> None:
        if self._slider_dragging and self._duration > 0:
            self.time_label.configure(
                text=f"{value * self._duration:.2f} / {self._duration:.2f}s"
            )

    def _on_slider_release(self, _event: tk.Event) -> None:
        if not self._slider_dragging:
            return
        self._slider_dragging = False
        if self._duration > 0:
            self.seek(float(self.seek_slider.get()) * self._duration)
