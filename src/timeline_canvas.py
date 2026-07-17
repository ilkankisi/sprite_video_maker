"""Canvas tabanlı timeline widget'ı: kart sürükleme, sağ kenardan hız boyutlandırma."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import Callable, Optional

from PIL import Image, ImageTk

from src.timeline_models import (
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_VIDEO,
    TimelineClip,
    clamp_timeline_duration,
    clamp_timeline_start,
    snap_time,
)

RULER_HEIGHT = 28
TRACK_HEIGHT = 92
TRACK_GAP = 8
TRACK_PAD_Y = 6
HANDLE_WIDTH = 10
LABEL_MARGIN = 6

BG_COLOR = "#1a1a1e"
RULER_BG = "#232329"
TRACK_BG = "#26262c"
RULER_TEXT = "#9a9aa4"
GRID_LINE = "#3a3a42"

VIDEO_FILL = "#1f4e79"
VIDEO_BORDER = "#3d85c8"
AUDIO_FILL = "#2e5d34"
AUDIO_BORDER = "#57b45f"
SELECT_BORDER = "#f2c14e"
HANDLE_FILL = "#d7d7e0"
WAVE_COLOR = "#a5e0aa"
LABEL_COLOR = "#f0f0f5"

# Kart etiketleri ve görseller kartın üst kısmında; görseller alt şeritte.
LABEL_AREA_HEIGHT = 52


class TimelineCanvas(tk.Canvas):
    """Video + ses kartlarını barındıran, zoom'lanabilir timeline."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_change: Callable[[], None],
        on_delete: Callable[[str], None],
        pixels_per_second: float = 100.0,
        **kwargs: object,
    ) -> None:
        height = RULER_HEIGHT + 2 * TRACK_HEIGHT + 3 * TRACK_GAP
        super().__init__(
            master,
            bg=BG_COLOR,
            highlightthickness=0,
            height=height,
            **kwargs,
        )
        self._on_change = on_change
        self._on_delete = on_delete
        self.pixels_per_second = pixels_per_second

        self.video_clip: Optional[TimelineClip] = None
        self.audio_clip: Optional[TimelineClip] = None

        # media_type -> PhotoImage listesi (GC'ye gitmesinler diye saklanır).
        self._thumbnails: list[Image.Image] = []
        self._thumb_photos: list[ImageTk.PhotoImage] = []
        self._waveform_peaks: list[float] = []

        self.selected: Optional[str] = None  # "video" | "audio"
        self._drag_mode: Optional[str] = None  # "move" | "resize"
        self._drag_media: Optional[str] = None
        self._drag_start_x = 0.0
        self._drag_orig_start = 0.0
        self._drag_orig_duration = 0.0

        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Delete>", self._on_delete_key)
        self.bind("<Configure>", lambda _e: self.redraw())

    # ------------------------------------------------------------------ #
    # Genel API
    # ------------------------------------------------------------------ #

    def set_video_clip(self, clip: Optional[TimelineClip]) -> None:
        self.video_clip = clip
        if clip is None:
            self._thumbnails = []
            self._thumb_photos = []
            if self.selected == MEDIA_TYPE_VIDEO:
                self.selected = None
        self.redraw()

    def set_audio_clip(self, clip: Optional[TimelineClip]) -> None:
        self.audio_clip = clip
        if clip is None:
            self._waveform_peaks = []
            if self.selected == MEDIA_TYPE_AUDIO:
                self.selected = None
        self.redraw()

    def set_thumbnails(self, images: list[Image.Image]) -> None:
        """Video kartında gösterilecek kaynak thumbnail'leri ayarlar."""
        self._thumbnails = images
        self.redraw()

    def set_waveform(self, peaks: list[float]) -> None:
        """Ses kartında gösterilecek tepe değerlerini (0..1) ayarlar."""
        self._waveform_peaks = peaks
        self.redraw()

    def set_zoom(self, pixels_per_second: float) -> None:
        self.pixels_per_second = max(10.0, pixels_per_second)
        self.redraw()

    # ------------------------------------------------------------------ #
    # Çizim
    # ------------------------------------------------------------------ #

    def _time_to_x(self, seconds: float) -> float:
        return seconds * self.pixels_per_second

    def _x_to_time(self, x: float) -> float:
        return x / self.pixels_per_second

    def _content_width(self) -> float:
        ends = [
            clip.timeline_end
            for clip in (self.video_clip, self.audio_clip)
            if clip is not None
        ]
        max_end = max(ends) if ends else 0.0
        # Kaydırma payı: içerik + 5 sn veya görünür alan.
        return max(self._time_to_x(max_end + 5.0), float(self.winfo_width()))

    def _track_y(self, media_type: str) -> float:
        index = 0 if media_type == MEDIA_TYPE_VIDEO else 1
        return RULER_HEIGHT + TRACK_GAP + index * (TRACK_HEIGHT + TRACK_GAP)

    def redraw(self) -> None:
        self.delete("all")
        width = self._content_width()

        self._draw_tracks(width)
        self._draw_ruler(width)
        if self.video_clip is not None:
            self._draw_clip(self.video_clip)
        if self.audio_clip is not None:
            self._draw_clip(self.audio_clip)

        total_height = RULER_HEIGHT + 2 * TRACK_HEIGHT + 3 * TRACK_GAP
        self.configure(scrollregion=(0, 0, width, total_height))

    def _draw_ruler(self, width: float) -> None:
        self.create_rectangle(0, 0, width, RULER_HEIGHT, fill=RULER_BG, outline="")

        # Zoom'a göre etiket aralığı seç (etiketler üst üste binmesin).
        step = 1.0
        while step * self.pixels_per_second < 60:
            step *= 2
        seconds = 0.0
        while self._time_to_x(seconds) <= width:
            x = self._time_to_x(seconds)
            self.create_line(x, RULER_HEIGHT - 8, x, RULER_HEIGHT, fill=RULER_TEXT)
            self.create_line(
                x, RULER_HEIGHT, x,
                RULER_HEIGHT + 2 * TRACK_HEIGHT + 3 * TRACK_GAP,
                fill=GRID_LINE,
            )
            self.create_text(
                x + 4, 4, text=f"{seconds:g}s",
                anchor="nw", fill=RULER_TEXT, font=("Segoe UI", 8),
            )
            seconds += step

    def _draw_tracks(self, width: float) -> None:
        for media_type, label in (
            (MEDIA_TYPE_VIDEO, "VIDEO"),
            (MEDIA_TYPE_AUDIO, "SES"),
        ):
            y = self._track_y(media_type)
            self.create_rectangle(
                0, y, width, y + TRACK_HEIGHT, fill=TRACK_BG, outline=""
            )
            self.create_text(
                6, y + TRACK_HEIGHT / 2, text=label, anchor="w",
                fill=GRID_LINE, font=("Segoe UI", 14, "bold"),
            )

    def _draw_clip(self, clip: TimelineClip) -> None:
        x1 = self._time_to_x(clip.timeline_start)
        x2 = self._time_to_x(clip.timeline_end)
        y1 = self._track_y(clip.media_type) + TRACK_PAD_Y
        y2 = y1 + TRACK_HEIGHT - 2 * TRACK_PAD_Y

        is_video = clip.media_type == MEDIA_TYPE_VIDEO
        fill = VIDEO_FILL if is_video else AUDIO_FILL
        border = VIDEO_BORDER if is_video else AUDIO_BORDER
        if self.selected == clip.media_type:
            border = SELECT_BORDER

        self.create_rectangle(
            x1, y1, x2, y2, fill=fill, outline=border,
            width=3 if self.selected == clip.media_type else 1,
        )

        # Kart içi görsel şerit (alt bölüm).
        visual_top = y1 + LABEL_AREA_HEIGHT
        if visual_top < y2 - 4:
            if is_video and self._thumbnails:
                self._draw_thumbnails(x1, visual_top, x2, y2 - 2)
            elif not is_video and self._waveform_peaks:
                self._draw_waveform(x1, visual_top, x2, y2 - 2)

        # Etiket metni.
        label = (
            f"{clip.file_path.name}\n"
            f"Süre: {clip.timeline_duration:.2f}s\n"
            f"Hız: {clip.speed:.2f}x  Başlangıç: {clip.timeline_start:.2f}s"
        )
        self.create_text(
            x1 + LABEL_MARGIN, y1 + 4, text=label, anchor="nw",
            fill=LABEL_COLOR, font=("Segoe UI", 8),
            width=max(20, x2 - x1 - HANDLE_WIDTH - 2 * LABEL_MARGIN),
        )

        # Sağ kenar boyutlandırma tutamacı.
        self.create_rectangle(
            x2 - HANDLE_WIDTH, y1, x2, y2,
            fill=HANDLE_FILL, outline=border,
        )
        cy = (y1 + y2) / 2
        for offset in (-3, 0, 3):
            self.create_line(
                x2 - HANDLE_WIDTH + 2 + offset + 3, cy - 6,
                x2 - HANDLE_WIDTH + 2 + offset + 3, cy + 6,
                fill="#55555f",
            )

    def _draw_thumbnails(self, x1: float, y1: float, x2: float, y2: float) -> None:
        thumb_height = int(y2 - y1)
        if thumb_height <= 4:
            return
        self._thumb_photos = []
        cursor = x1
        for image in self._thumbnails:
            if cursor >= x2 - HANDLE_WIDTH:
                break
            ratio = thumb_height / image.height
            thumb_width = max(1, int(image.width * ratio))
            available = int(x2 - HANDLE_WIDTH - cursor)
            if available <= 2:
                break
            resized = image.resize(
                (min(thumb_width, available), thumb_height), Image.BILINEAR
            )
            photo = ImageTk.PhotoImage(resized)
            self._thumb_photos.append(photo)
            self.create_image(cursor, y1, image=photo, anchor="nw")
            cursor += thumb_width

    def _draw_waveform(self, x1: float, y1: float, x2: float, y2: float) -> None:
        usable_width = (x2 - HANDLE_WIDTH) - x1
        if usable_width <= 2 or not self._waveform_peaks:
            return
        mid = (y1 + y2) / 2
        half = (y2 - y1) / 2 - 1
        count = len(self._waveform_peaks)
        step = max(1, int(count / max(1, usable_width / 2)))
        for i in range(0, count, step):
            peak = self._waveform_peaks[i]
            x = x1 + (i / count) * usable_width
            amplitude = max(1.0, peak * half)
            self.create_line(
                x, mid - amplitude, x, mid + amplitude, fill=WAVE_COLOR
            )

    # ------------------------------------------------------------------ #
    # Etkileşim
    # ------------------------------------------------------------------ #

    def _clip_at(self, x: float, y: float) -> tuple[Optional[TimelineClip], Optional[str]]:
        """Verilen canvas koordinatındaki kartı ve bölgeyi ('body'|'handle') döndürür."""
        for clip in (self.video_clip, self.audio_clip):
            if clip is None:
                continue
            x1 = self._time_to_x(clip.timeline_start)
            x2 = self._time_to_x(clip.timeline_end)
            y1 = self._track_y(clip.media_type) + TRACK_PAD_Y
            y2 = y1 + TRACK_HEIGHT - 2 * TRACK_PAD_Y
            if y1 <= y <= y2 and x1 <= x <= x2:
                zone = "handle" if x >= x2 - HANDLE_WIDTH else "body"
                return clip, zone
        return None, None

    def _event_xy(self, event: tk.Event) -> tuple[float, float]:
        return self.canvasx(event.x), self.canvasy(event.y)

    def _on_press(self, event: tk.Event) -> None:
        self.focus_set()
        x, y = self._event_xy(event)
        clip, zone = self._clip_at(x, y)
        if clip is None:
            self.selected = None
            self.redraw()
            return

        self.selected = clip.media_type
        self._drag_media = clip.media_type
        self._drag_mode = "resize" if zone == "handle" else "move"
        self._drag_start_x = x
        self._drag_orig_start = clip.timeline_start
        self._drag_orig_duration = clip.timeline_duration
        self.redraw()

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_mode is None or self._drag_media is None:
            return
        clip = (
            self.video_clip
            if self._drag_media == MEDIA_TYPE_VIDEO
            else self.audio_clip
        )
        if clip is None:
            return

        x, _ = self._event_xy(event)
        delta_seconds = self._x_to_time(x - self._drag_start_x)

        if self._drag_mode == "move":
            new_start = snap_time(self._drag_orig_start + delta_seconds)
            clip.timeline_start = clamp_timeline_start(new_start)
        else:
            new_duration = snap_time(self._drag_orig_duration + delta_seconds)
            clip.timeline_duration = clamp_timeline_duration(clip, new_duration)

        self.redraw()
        self._on_change()

    def _on_release(self, _event: tk.Event) -> None:
        self._drag_mode = None
        self._drag_media = None

    def _on_motion(self, event: tk.Event) -> None:
        if self._drag_mode is not None:
            return
        x, y = self._event_xy(event)
        _clip, zone = self._clip_at(x, y)
        if zone == "handle":
            self.configure(cursor="sb_h_double_arrow")
        elif zone == "body":
            self.configure(cursor="fleur")
        else:
            self.configure(cursor="")

    def _on_delete_key(self, _event: tk.Event) -> None:
        if self.selected is None:
            return
        name = "video" if self.selected == MEDIA_TYPE_VIDEO else "ses"
        if messagebox.askyesno(
            "Kartı Kaldır", f"Seçili {name} kartını kaldırmak istiyor musunuz?"
        ):
            self._on_delete(self.selected)
