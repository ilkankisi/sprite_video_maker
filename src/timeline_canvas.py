"""Canvas tabanlı timeline widget'ı: çoklu kart, sürükleme, hız boyutlandırma."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Callable, Optional

from PIL import Image, ImageTk

from src.timeline_models import (
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_VIDEO,
    TimelineClip,
    assign_audio_lanes,
    clamp_move_in_track,
    clamp_timeline_duration,
    clamp_timeline_start,
    max_resize_duration,
    snap_time,
)

RULER_HEIGHT = 28
TRACK_HEIGHT = 92
AUDIO_LANE_HEIGHT = 64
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
PLAYHEAD_COLOR = "#e05555"

# Kart etiketleri üstte; görseller alt şeritte.
LABEL_AREA_HEIGHT = 52
AUDIO_LABEL_AREA_HEIGHT = 34


def slice_peaks(peaks: list[float], clip: TimelineClip) -> list[float]:
    """Dosyanın tamamına ait peak listesinden klibin dilimine düşen aralığı alır."""
    if not peaks or clip.original_duration <= 0:
        return peaks
    count = len(peaks)
    start = int(count * clip.source_start / clip.original_duration)
    end = int(count * clip.source_end / clip.original_duration)
    start = max(0, min(start, count - 1))
    end = max(start + 1, min(end, count))
    return peaks[start:end]


class TimelineCanvas(tk.Canvas):
    """Çoklu video + ses kartlarını barındıran, zoom'lanabilir timeline."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_change: Callable[[], None],
        on_delete: Callable[[TimelineClip], None],
        on_seek: Optional[Callable[[float], None]] = None,
        on_select: Optional[Callable[[Optional[TimelineClip]], None]] = None,
        pixels_per_second: float = 100.0,
        **kwargs: object,
    ) -> None:
        super().__init__(
            master,
            bg=BG_COLOR,
            highlightthickness=0,
            **kwargs,
        )
        self._on_change = on_change
        self._on_delete = on_delete
        self._on_seek = on_seek
        self._on_select = on_select
        self.pixels_per_second = pixels_per_second
        self.playhead_time = 0.0

        self.video_clips: list[TimelineClip] = []
        self.audio_clips: list[TimelineClip] = []
        self._audio_lanes: list[int] = []

        # Dosya başına görsel önbellekleri (aynı dosya birden çok klipte paylaşılır).
        self._thumbnails: dict[Path, list[Image.Image]] = {}
        self._waveforms: dict[Path, list[float]] = {}
        self._thumb_photos: list[ImageTk.PhotoImage] = []

        self.selected: Optional[TimelineClip] = None
        self._drag_mode: Optional[str] = None  # "move" | "resize" | "playhead"
        self._drag_clip: Optional[TimelineClip] = None
        self._drag_start_x = 0.0
        self._drag_orig_start = 0.0
        self._drag_orig_duration = 0.0

        self.configure(height=self._total_height())

        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Delete>", self._on_delete_key)
        self.bind("<Configure>", lambda _e: self.redraw())

    # ------------------------------------------------------------------ #
    # Genel API
    # ------------------------------------------------------------------ #

    def set_selected(self, clip: Optional[TimelineClip]) -> None:
        if self.selected is not clip:
            self.selected = clip
            if self._on_select is not None:
                self._on_select(clip)

    def add_clip(self, clip: TimelineClip) -> None:
        if clip.media_type == MEDIA_TYPE_VIDEO:
            self.video_clips.append(clip)
        else:
            self.audio_clips.append(clip)
        self.set_selected(clip)
        self.redraw()

    def remove_clip(self, clip: TimelineClip) -> None:
        if clip in self.video_clips:
            self.video_clips.remove(clip)
        if clip in self.audio_clips:
            self.audio_clips.remove(clip)
        if clip.file_path not in {
            c.file_path for c in (*self.video_clips, *self.audio_clips)
        }:
            self._thumbnails.pop(clip.file_path, None)
            self._waveforms.pop(clip.file_path, None)
        if self.selected is clip:
            self.set_selected(None)
        self.redraw()

    def all_clips(self) -> list[TimelineClip]:
        return [*self.video_clips, *self.audio_clips]

    def has_thumbnails(self, path: Path) -> bool:
        return path in self._thumbnails

    def has_waveform(self, path: Path) -> bool:
        return path in self._waveforms

    def get_waveform(self, path: Path) -> Optional[list[float]]:
        """Dosyaya ait waveform tepe değerlerini döndürür (yoksa None)."""
        return self._waveforms.get(path)

    def set_thumbnails(self, path: Path, images: list[Image.Image]) -> None:
        """Dosyaya ait thumbnail'leri kaydeder ve yeniden çizer."""
        self._thumbnails[path] = images
        self.redraw()

    def set_waveform(self, path: Path, peaks: list[float]) -> None:
        """Dosyaya ait waveform tepe değerlerini (0..1) kaydeder."""
        self._waveforms[path] = peaks
        self.redraw()

    def set_zoom(self, pixels_per_second: float) -> None:
        self.pixels_per_second = max(10.0, pixels_per_second)
        self.redraw()

    # ------------------------------------------------------------------ #
    # Geometri
    # ------------------------------------------------------------------ #

    def _time_to_x(self, seconds: float) -> float:
        return seconds * self.pixels_per_second

    def _x_to_time(self, x: float) -> float:
        return x / self.pixels_per_second

    def _lane_count(self) -> int:
        return max(self._audio_lanes, default=-1) + 1 if self._audio_lanes else 1

    def _total_height(self) -> int:
        lanes = max(1, self._lane_count())
        return int(
            RULER_HEIGHT
            + TRACK_GAP
            + TRACK_HEIGHT
            + TRACK_GAP
            + lanes * (AUDIO_LANE_HEIGHT + TRACK_GAP)
        )

    def _content_width(self) -> float:
        ends = [clip.timeline_end for clip in self.all_clips()]
        max_end = max(ends) if ends else 0.0
        return max(self._time_to_x(max_end + 5.0), float(self.winfo_width()))

    def _video_track_y(self) -> float:
        return RULER_HEIGHT + TRACK_GAP

    def _audio_lane_y(self, lane: int) -> float:
        return (
            self._video_track_y()
            + TRACK_HEIGHT
            + TRACK_GAP
            + lane * (AUDIO_LANE_HEIGHT + TRACK_GAP)
        )

    def _clip_rect(self, clip: TimelineClip) -> tuple[float, float, float, float]:
        x1 = self._time_to_x(clip.timeline_start)
        x2 = self._time_to_x(clip.timeline_end)
        if clip.media_type == MEDIA_TYPE_VIDEO:
            y1 = self._video_track_y() + TRACK_PAD_Y
            y2 = self._video_track_y() + TRACK_HEIGHT - TRACK_PAD_Y
        else:
            try:
                lane = self._audio_lanes[self.audio_clips.index(clip)]
            except (ValueError, IndexError):
                lane = 0
            y1 = self._audio_lane_y(lane) + TRACK_PAD_Y
            y2 = self._audio_lane_y(lane) + AUDIO_LANE_HEIGHT - TRACK_PAD_Y
        return x1, y1, x2, y2

    # ------------------------------------------------------------------ #
    # Çizim
    # ------------------------------------------------------------------ #

    def redraw(self) -> None:
        self._audio_lanes = assign_audio_lanes(self.audio_clips)
        total_height = self._total_height()
        if int(self.cget("height")) != total_height:
            self.configure(height=total_height)

        self.delete("all")
        self._thumb_photos = []
        width = self._content_width()

        self._draw_tracks(width)
        self._draw_ruler(width, total_height)
        for clip in self.video_clips:
            self._draw_clip(clip)
        for clip in self.audio_clips:
            self._draw_clip(clip)
        self._draw_playhead()

        self.configure(scrollregion=(0, 0, width, total_height))

    def _draw_ruler(self, width: float, total_height: float) -> None:
        self.create_rectangle(0, 0, width, RULER_HEIGHT, fill=RULER_BG, outline="")

        step = 1.0
        while step * self.pixels_per_second < 60:
            step *= 2
        seconds = 0.0
        while self._time_to_x(seconds) <= width:
            x = self._time_to_x(seconds)
            self.create_line(x, RULER_HEIGHT - 8, x, RULER_HEIGHT, fill=RULER_TEXT)
            self.create_line(x, RULER_HEIGHT, x, total_height, fill=GRID_LINE)
            self.create_text(
                x + 4, 4, text=f"{seconds:g}s",
                anchor="nw", fill=RULER_TEXT, font=("Segoe UI", 8),
            )
            seconds += step

    def _draw_tracks(self, width: float) -> None:
        y = self._video_track_y()
        self.create_rectangle(0, y, width, y + TRACK_HEIGHT, fill=TRACK_BG, outline="")
        self.create_text(
            6, y + TRACK_HEIGHT / 2, text="VIDEO", anchor="w",
            fill=GRID_LINE, font=("Segoe UI", 14, "bold"),
        )
        for lane in range(max(1, self._lane_count())):
            y = self._audio_lane_y(lane)
            self.create_rectangle(
                0, y, width, y + AUDIO_LANE_HEIGHT, fill=TRACK_BG, outline=""
            )
            label = "SES" if lane == 0 else f"SES {lane + 1}"
            self.create_text(
                6, y + AUDIO_LANE_HEIGHT / 2, text=label, anchor="w",
                fill=GRID_LINE, font=("Segoe UI", 12, "bold"),
            )

    def _draw_playhead(self) -> None:
        x = self._time_to_x(self.playhead_time)
        bottom = self._total_height()
        self.create_line(
            x, 0, x, bottom, fill=PLAYHEAD_COLOR, width=2, tags="playhead"
        )
        self.create_polygon(
            x - 5, 0, x + 5, 0, x, 9,
            fill=PLAYHEAD_COLOR, outline="", tags="playhead",
        )

    def set_playhead_time(self, seconds: float) -> None:
        """Playhead'i taşır; oynatma sırasında akıcılık için tam redraw yapmaz."""
        self.playhead_time = max(0.0, seconds)
        x = self._time_to_x(self.playhead_time)
        bottom = self._total_height()
        items = self.find_withtag("playhead")
        if not items:
            self._draw_playhead()
            return
        for item in items:
            if self.type(item) == "line":
                self.coords(item, x, 0, x, bottom)
            else:
                self.coords(item, x - 5, 0, x + 5, 0, x, 9)

    def _draw_clip(self, clip: TimelineClip) -> None:
        x1, y1, x2, y2 = self._clip_rect(clip)

        is_video = clip.media_type == MEDIA_TYPE_VIDEO
        fill = VIDEO_FILL if is_video else AUDIO_FILL
        border = VIDEO_BORDER if is_video else AUDIO_BORDER
        if self.selected is clip:
            border = SELECT_BORDER

        self.create_rectangle(
            x1, y1, x2, y2, fill=fill, outline=border,
            width=3 if self.selected is clip else 1,
        )

        # Kart içi görsel şerit (alt bölüm).
        label_height = LABEL_AREA_HEIGHT if is_video else AUDIO_LABEL_AREA_HEIGHT
        visual_top = y1 + label_height
        if visual_top < y2 - 4:
            if is_video and self._thumbnails.get(clip.file_path):
                self._draw_thumbnails(
                    self._thumbnails[clip.file_path], x1, visual_top, x2, y2 - 2
                )
            elif not is_video and self._waveforms.get(clip.file_path):
                self._draw_waveform(
                    slice_peaks(self._waveforms[clip.file_path], clip),
                    x1, visual_top, x2, y2 - 2,
                )

        if is_video:
            label = (
                f"{clip.file_path.name}\n"
                f"Süre: {clip.timeline_duration:.2f}s\n"
                f"Hız: {clip.speed:.2f}x  Başlangıç: {clip.timeline_start:.2f}s"
            )
        else:
            label = (
                f"{clip.file_path.name}\n"
                f"{clip.timeline_duration:.2f}s  {clip.speed:.2f}x  "
                f"@{clip.timeline_start:.2f}s"
            )
        self.create_text(
            x1 + LABEL_MARGIN, y1 + 3, text=label, anchor="nw",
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
                x2 - HANDLE_WIDTH + 5 + offset, cy - 6,
                x2 - HANDLE_WIDTH + 5 + offset, cy + 6,
                fill="#55555f",
            )

    def _draw_thumbnails(
        self,
        images: list[Image.Image],
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> None:
        thumb_height = int(y2 - y1)
        if thumb_height <= 4:
            return
        cursor = x1
        for image in images:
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

    def _draw_waveform(
        self,
        peaks: list[float],
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> None:
        usable_width = (x2 - HANDLE_WIDTH) - x1
        if usable_width <= 2 or not peaks:
            return
        mid = (y1 + y2) / 2
        half = (y2 - y1) / 2 - 1
        count = len(peaks)
        step = max(1, int(count / max(1, usable_width / 2)))
        for i in range(0, count, step):
            peak = peaks[i]
            x = x1 + (i / count) * usable_width
            amplitude = max(1.0, peak * half)
            self.create_line(x, mid - amplitude, x, mid + amplitude, fill=WAVE_COLOR)

    # ------------------------------------------------------------------ #
    # Etkileşim
    # ------------------------------------------------------------------ #

    def _clip_at(
        self, x: float, y: float
    ) -> tuple[Optional[TimelineClip], Optional[str]]:
        """Verilen koordinattaki klibi ve bölgeyi ('body'|'handle') döndürür."""
        for clip in self.all_clips():
            x1, y1, x2, y2 = self._clip_rect(clip)
            if y1 <= y <= y2 and x1 <= x <= x2:
                zone = "handle" if x >= x2 - HANDLE_WIDTH else "body"
                return clip, zone
        return None, None

    def _event_xy(self, event: tk.Event) -> tuple[float, float]:
        return self.canvasx(event.x), self.canvasy(event.y)

    def _seek_to_x(self, x: float) -> None:
        seconds = max(0.0, self._x_to_time(x))
        self.set_playhead_time(seconds)
        if self._on_seek is not None:
            self._on_seek(seconds)

    def _on_press(self, event: tk.Event) -> None:
        self.focus_set()
        x, y = self._event_xy(event)

        near_playhead = abs(x - self._time_to_x(self.playhead_time)) <= 5
        if y <= RULER_HEIGHT or near_playhead:
            self._drag_mode = "playhead"
            self._seek_to_x(x)
            return

        clip, zone = self._clip_at(x, y)
        if clip is None:
            self.set_selected(None)
            self.redraw()
            return

        self.set_selected(clip)
        self._drag_clip = clip
        self._drag_mode = "resize" if zone == "handle" else "move"
        self._drag_start_x = x
        self._drag_orig_start = clip.timeline_start
        self._drag_orig_duration = clip.timeline_duration
        self.redraw()

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_mode == "playhead":
            x, _ = self._event_xy(event)
            self._seek_to_x(x)
            return
        if self._drag_mode is None or self._drag_clip is None:
            return
        clip = self._drag_clip

        x, _ = self._event_xy(event)
        delta_seconds = self._x_to_time(x - self._drag_start_x)

        if self._drag_mode == "move":
            new_start = snap_time(self._drag_orig_start + delta_seconds)
            new_start = clamp_timeline_start(new_start)
            if clip.media_type == MEDIA_TYPE_VIDEO:
                new_start = clamp_move_in_track(self.video_clips, clip, new_start)
            clip.timeline_start = new_start
        else:
            new_duration = snap_time(self._drag_orig_duration + delta_seconds)
            new_duration = clamp_timeline_duration(clip, new_duration)
            if clip.media_type == MEDIA_TYPE_VIDEO:
                limit = max_resize_duration(self.video_clips, clip)
                new_duration = min(new_duration, limit)
            clip.timeline_duration = new_duration

        self.redraw()
        self._on_change()

    def _on_release(self, _event: tk.Event) -> None:
        self._drag_mode = None
        self._drag_clip = None

    def _on_motion(self, event: tk.Event) -> None:
        if self._drag_mode is not None:
            return
        x, y = self._event_xy(event)
        if y <= RULER_HEIGHT or abs(x - self._time_to_x(self.playhead_time)) <= 5:
            self.configure(cursor="hand2")
            return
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
        clip = self.selected
        name = "video" if clip.media_type == MEDIA_TYPE_VIDEO else "ses"
        if messagebox.askyesno(
            "Kartı Kaldır",
            f"Seçili {name} kartını ({clip.file_path.name}) kaldırmak istiyor musunuz?",
        ):
            self._on_delete(clip)
