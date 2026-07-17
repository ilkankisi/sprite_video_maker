"""Video + ses birleştirme sekmesi — timeline tabanlı hız/offset düzenleme."""

from __future__ import annotations

import threading
import tkinter as tk
import traceback
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
from tkinter import filedialog, messagebox

from src.ffmpeg_utils import (
    FFmpegNotFoundError,
    MediaInfo,
    MediaProbeError,
    find_ffmpeg,
    probe_media,
)
from src.audio_panel import AudioPanel
from src.file_utils import ensure_directory, ensure_mp4_extension, open_path
from src.media_visuals import TEMP_DIR, generate_thumbnails, generate_waveform_peaks
from src.preview_player import PreviewPlayer
from src.timeline_canvas import TimelineCanvas
from src.timeline_export import (
    ExportError,
    build_export_command,
    extract_preview_audio,
    run_export,
)
from src.timeline_models import (
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_VIDEO,
    TimelineClip,
    clamp_timeline_duration,
    pack_sequentially,
    split_audio_clip,
    total_timeline_duration,
)

SUPPORTED_TIMELINE_VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
SUPPORTED_TIMELINE_AUDIO = {".mp3", ".wav", ".aac", ".m4a", ".ogg", ".flac"}

MIN_ZOOM = 20.0
MAX_ZOOM = 300.0
DEFAULT_ZOOM = 100.0


class TimelineTab(ctk.CTkFrame):
    """Birden çok video ve ses kartını timeline üzerinde birleştirme arayüzü."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        default_output_dir: Path,
        set_busy: Callable[[bool], None],
        **kwargs: object,
    ) -> None:
        super().__init__(master, fg_color="transparent", **kwargs)
        self.default_output_dir = default_output_dir
        self._set_busy = set_busy

        # Dosya başına probe önbelleği; base info = ilk video klibinin bilgisi.
        self._media_infos: dict[Path, MediaInfo] = {}
        self.output_dir = default_output_dir
        self.last_output_path: Optional[Path] = None
        self._is_processing = False
        self._cancel_event = threading.Event()

        self._ffmpeg_ok = True
        try:
            find_ffmpeg()
        except FFmpegNotFoundError:
            self._ffmpeg_ok = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_ui()
        self._update_status_from_state()

    @property
    def video_clips(self) -> list[TimelineClip]:
        return self.timeline.video_clips

    @property
    def audio_clips(self) -> list[TimelineClip]:
        return self.timeline.audio_clips

    @property
    def base_video_info(self) -> Optional[MediaInfo]:
        """Export hedef çözünürlük/fps kaynağı: ilk video klibinin bilgisi."""
        if not self.video_clips:
            return None
        return self._media_infos.get(self.video_clips[0].file_path)

    # ------------------------------------------------------------------ #
    # UI kurulumu
    # ------------------------------------------------------------------ #

    def _build_ui(self) -> None:
        container = ctk.CTkScrollableFrame(self, fg_color="transparent")
        container.grid(row=0, column=0, sticky="nsew")
        container.grid_columnconfigure(0, weight=1)

        # --- 1. Medya ekleme ---
        media_card = self._make_card(container, "1. Medya Ekle")
        media_card.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        media_card.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self.add_video_btn = ctk.CTkButton(
            media_card, text="Video Ekle", command=self._add_video
        )
        self.add_video_btn.grid(row=1, column=0, sticky="ew", padx=(12, 4), pady=(0, 8))

        self.add_audio_btn = ctk.CTkButton(
            media_card, text="Ses Ekle", command=self._add_audio
        )
        self.add_audio_btn.grid(row=1, column=1, sticky="ew", padx=4, pady=(0, 8))

        self.pack_videos_btn = ctk.CTkButton(
            media_card,
            text="Videoları Uç Uca Diz",
            command=self._pack_videos,
            state="disabled",
        )
        self.pack_videos_btn.grid(row=1, column=2, sticky="ew", padx=4, pady=(0, 8))

        self.fit_audio_btn = ctk.CTkButton(
            media_card,
            text="Sesi Videoya Uydur",
            command=self._fit_audio_to_video,
            state="disabled",
        )
        self.fit_audio_btn.grid(row=1, column=3, sticky="ew", padx=(4, 12), pady=(0, 8))

        self.media_info_label = ctk.CTkLabel(
            media_card,
            text=(
                "Birden çok video (uç uca) ve ses (istenirse iç içe) eklenebilir. "
                "Kartı gövdesinden sürükleyerek başlangıcı, sağ kenarından "
                "çekiştirerek süreyi (ve hızı) değiştirin. Yeni ses playhead "
                "konumuna eklenir; çakışan sesler alt alta gösterilir ve "
                "export'ta karıştırılır. Delete: seçili kartı kaldır."
            ),
            text_color=("gray20", "gray70"),
            anchor="w",
            wraplength=660,
            justify="left",
        )
        self.media_info_label.grid(
            row=2, column=0, columnspan=4, sticky="ew", padx=12, pady=(0, 12)
        )

        # --- 2. Önizleme ---
        preview_card = self._make_card(container, "2. Önizleme")
        preview_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        preview_card.grid_columnconfigure(0, weight=1)

        self.player = PreviewPlayer(
            preview_card,
            on_time_changed=self._on_player_time_changed,
        )
        self.player.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))

        self.update_preview_btn = ctk.CTkButton(
            preview_card,
            text="Önizlemeyi Güncelle",
            command=self._start_preview,
        )
        self.update_preview_btn.grid(
            row=2, column=0, sticky="w", padx=12, pady=(0, 12)
        )

        # --- 3. Timeline ---
        timeline_card = self._make_card(container, "3. Timeline")
        timeline_card.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        timeline_card.grid_columnconfigure(0, weight=1)

        canvas_frame = ctk.CTkFrame(timeline_card, fg_color="transparent")
        canvas_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 4))
        canvas_frame.grid_columnconfigure(0, weight=1)

        self.timeline = TimelineCanvas(
            canvas_frame,
            on_change=self._on_timeline_change,
            on_delete=self._on_clip_delete,
            on_seek=self._on_timeline_seek,
            on_select=self._on_clip_select,
        )
        self.timeline.grid(row=0, column=0, sticky="ew")

        scrollbar = ctk.CTkScrollbar(
            canvas_frame, orientation="horizontal", command=self.timeline.xview
        )
        scrollbar.grid(row=1, column=0, sticky="ew")
        self.timeline.configure(xscrollcommand=scrollbar.set)

        zoom_row = ctk.CTkFrame(timeline_card, fg_color="transparent")
        zoom_row.grid(row=2, column=0, sticky="ew", padx=12, pady=(4, 12))
        zoom_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(zoom_row, text="Zoom").grid(row=0, column=0, padx=(0, 8))
        self.zoom_slider = ctk.CTkSlider(
            zoom_row,
            from_=MIN_ZOOM,
            to=MAX_ZOOM,
            command=self._on_zoom_change,
        )
        self.zoom_slider.set(DEFAULT_ZOOM)
        self.zoom_slider.grid(row=0, column=1, sticky="ew")

        self.duration_label = ctk.CTkLabel(zoom_row, text="Toplam: 0.00s")
        self.duration_label.grid(row=0, column=2, padx=(12, 0))

        # --- 4. Ses Paneli ---
        audio_card = self._make_card(container, "4. Ses Paneli")
        audio_card.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        audio_card.grid_columnconfigure(0, weight=1)

        self.audio_panel = AudioPanel(audio_card, on_split=self._on_audio_split)
        self.audio_panel.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))

        # --- 5. Çıktı ---
        output_card = self._make_card(container, "5. Çıktı")
        output_card.grid(row=4, column=0, sticky="ew", pady=(0, 10))
        output_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(output_card, text="Çıktı dosya adı").grid(
            row=1, column=0, sticky="w", padx=12, pady=(0, 4)
        )
        self.filename_entry = ctk.CTkEntry(output_card)
        self.filename_entry.insert(0, "video_ses_birlesik.mp4")
        self.filename_entry.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))

        ctk.CTkButton(
            output_card,
            text="Çıktı Klasörü Seç",
            command=self._select_output_dir,
            width=160,
        ).grid(row=3, column=0, sticky="w", padx=12, pady=(0, 4))

        self.output_dir_label = ctk.CTkLabel(
            output_card,
            text=f"Çıktı klasörü: {self.output_dir}",
            anchor="w",
            wraplength=660,
            text_color=("gray20", "gray70"),
        )
        self.output_dir_label.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 12))

        # --- Aksiyon butonları ---
        actions = ctk.CTkFrame(container, fg_color="transparent")
        actions.grid(row=5, column=0, sticky="ew", pady=(0, 10))
        actions.grid_columnconfigure(0, weight=1)

        self.export_btn = ctk.CTkButton(
            actions,
            text="MP4 Olarak Dışa Aktar",
            command=self._start_export,
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.export_btn.grid(row=0, column=0, sticky="ew")

        open_row = ctk.CTkFrame(container, fg_color="transparent")
        open_row.grid(row=6, column=0, sticky="ew", pady=(0, 10))
        open_row.grid_columnconfigure((0, 1, 2), weight=1)

        self.cancel_btn = ctk.CTkButton(
            open_row,
            text="İptal",
            command=self._cancel_export,
            state="disabled",
            fg_color="#8a3333",
            hover_color="#a54040",
        )
        self.cancel_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.open_output_btn = ctk.CTkButton(
            open_row,
            text="Çıktı Klasörünü Aç",
            command=self._open_output_folder,
            state="disabled",
        )
        self.open_output_btn.grid(row=0, column=1, sticky="ew", padx=6)

        self.open_video_btn = ctk.CTkButton(
            open_row,
            text="Çıktı Videosunu Aç",
            command=self._open_output_video,
            state="disabled",
        )
        self.open_video_btn.grid(row=0, column=2, sticky="ew", padx=(6, 0))

        # --- Durum ---
        status_card = self._make_card(container, "Durum")
        status_card.grid(row=7, column=0, sticky="ew", pady=(0, 4))
        status_card.grid_columnconfigure(0, weight=1)

        self.progress = ctk.CTkProgressBar(status_card)
        self.progress.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        self.progress.set(0)

        self.status_label = ctk.CTkLabel(
            status_card,
            text="Hazır. Bir video ve isteğe bağlı bir ses dosyası ekleyin.",
            anchor="w",
            wraplength=660,
            justify="left",
        )
        self.status_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))

        if not self._ffmpeg_ok:
            self._set_status(
                "FFmpeg bulunamadı. PATH'e ekleyin veya tools/ klasörüne "
                "ffmpeg.exe koyun; ardından uygulamayı yeniden başlatın."
            )
            for btn in (
                self.add_video_btn,
                self.add_audio_btn,
                self.update_preview_btn,
                self.export_btn,
            ):
                btn.configure(state="disabled")

        # Space: önizlemeyi oynat/duraklat (odak bir giriş alanında değilken).
        self.winfo_toplevel().bind("<space>", self._on_space_key, add="+")

    def _make_card(self, parent: ctk.CTkBaseClass, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, corner_radius=10)
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 8))
        return card

    # ------------------------------------------------------------------ #
    # Medya ekleme
    # ------------------------------------------------------------------ #

    def _add_video(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Video Seç",
            filetypes=[
                ("Video dosyaları", "*.mp4 *.mov *.mkv *.avi *.webm"),
                ("Tüm dosyalar", "*.*"),
            ],
        )
        if not file_path:
            return
        path = Path(file_path)
        if path.suffix.lower() not in SUPPORTED_TIMELINE_VIDEO:
            messagebox.showwarning(
                "Desteklenmeyen Format", f"Desteklenmeyen video: {path.name}"
            )
            return

        try:
            info = probe_media(path)
        except (MediaProbeError, FFmpegNotFoundError) as exc:
            messagebox.showerror("Medya Okunamadı", str(exc))
            return
        if info.duration <= 0 or not info.has_video:
            messagebox.showerror(
                "Geçersiz Video", f"Video akışı veya süresi okunamadı: {path.name}"
            )
            return

        self._media_infos[path] = info
        # Yeni video, video track'inin en sonuna (son klibin bitişine) yerleşir.
        start = max((clip.timeline_end for clip in self.video_clips), default=0.0)
        clip = TimelineClip(
            file_path=path,
            media_type=MEDIA_TYPE_VIDEO,
            original_duration=info.duration,
            timeline_start=start,
        )
        self.timeline.add_clip(clip)
        self._update_status_from_state()
        self._set_status(
            f"Video eklendi ({len(self.video_clips)}. klip): {path.name} "
            f"({info.duration:.2f}s"
            + (f", {info.width}x{info.height}" if info.width else "")
            + f"), başlangıç {start:.2f}s"
        )
        if not self.timeline.has_thumbnails(path):
            threading.Thread(
                target=self._load_thumbnails, args=(path, info.duration), daemon=True
            ).start()

    def _add_audio(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Ses Seç",
            filetypes=[
                ("Ses dosyaları", "*.mp3 *.wav *.aac *.m4a *.ogg *.flac"),
                ("Tüm dosyalar", "*.*"),
            ],
        )
        if not file_path:
            return
        path = Path(file_path)
        if path.suffix.lower() not in SUPPORTED_TIMELINE_AUDIO:
            messagebox.showwarning(
                "Desteklenmeyen Format", f"Desteklenmeyen ses: {path.name}"
            )
            return

        try:
            info = probe_media(path)
        except (MediaProbeError, FFmpegNotFoundError) as exc:
            messagebox.showerror("Medya Okunamadı", str(exc))
            return
        if info.duration <= 0:
            messagebox.showerror(
                "Geçersiz Ses", f"Ses süresi okunamadı: {path.name}"
            )
            return

        self._media_infos[path] = info
        # Yeni ses playhead konumuna eklenir; iç içe (çakışık) yerleşim serbest.
        start = max(0.0, self.timeline.playhead_time)
        clip = TimelineClip(
            file_path=path,
            media_type=MEDIA_TYPE_AUDIO,
            original_duration=info.duration,
            timeline_start=start,
        )
        self.timeline.add_clip(clip)
        self._update_status_from_state()
        self._set_status(
            f"Ses eklendi ({len(self.audio_clips)}. klip): {path.name} "
            f"({info.duration:.2f}s), başlangıç {start:.2f}s"
        )
        if not self.timeline.has_waveform(path):
            threading.Thread(
                target=self._load_waveform, args=(path,), daemon=True
            ).start()

    def _load_thumbnails(self, path: Path, duration: float) -> None:
        try:
            images = generate_thumbnails(path, duration)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return
        if images and any(c.file_path == path for c in self.video_clips):
            self.after(0, lambda: self.timeline.set_thumbnails(path, images))

    def _load_waveform(self, path: Path) -> None:
        try:
            peaks = generate_waveform_peaks(path)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return
        if peaks and any(c.file_path == path for c in self.audio_clips):
            self.after(0, lambda: self._apply_waveform(path, peaks))

    def _apply_waveform(self, path: Path, peaks: list[float]) -> None:
        self.timeline.set_waveform(path, peaks)
        panel_clip = self.audio_panel.clip
        if panel_clip is not None and panel_clip.file_path == path:
            self.audio_panel.refresh(peaks)

    # ------------------------------------------------------------------ #
    # Timeline olayları
    # ------------------------------------------------------------------ #

    def _on_timeline_change(self) -> None:
        self._update_duration_label()
        if self.player.is_loaded:
            self.player.mark_stale()

    def _on_timeline_seek(self, seconds: float) -> None:
        if self.player.is_loaded:
            self.player.seek(seconds)

    def _on_player_time_changed(self, seconds: float) -> None:
        self.timeline.set_playhead_time(seconds)

    def _on_space_key(self, event: tk.Event) -> str | None:
        # Yazı alanlarında boşluk tuşuna karışma.
        widget_class = getattr(event.widget, "winfo_class", lambda: "")()
        if widget_class in ("Entry", "Text", "TEntry"):
            return None
        if not self.winfo_viewable() or not self.player.is_loaded:
            return None
        self.player.toggle_play()
        return "break"

    def _on_clip_delete(self, clip: TimelineClip) -> None:
        self.timeline.remove_clip(clip)
        kind = "Video" if clip.media_type == MEDIA_TYPE_VIDEO else "Ses"
        self._set_status(f"{kind} kartı kaldırıldı: {clip.file_path.name}")
        self._update_status_from_state()

    def _on_clip_select(self, clip: Optional[TimelineClip]) -> None:
        if clip is not None and clip.media_type == MEDIA_TYPE_AUDIO:
            self.audio_panel.load(clip, self.timeline.get_waveform(clip.file_path))
        else:
            self.audio_panel.load(None, None)

    def _on_audio_split(self, clip: TimelineClip, source_offset: float) -> None:
        try:
            second = split_audio_clip(clip, source_offset)
        except ValueError as exc:
            messagebox.showwarning("Bölünemedi", str(exc))
            return
        self.timeline.audio_clips.append(second)
        self.timeline.set_selected(clip)
        self.timeline.redraw()
        self._on_timeline_change()
        # Panel ilk parçayı seçili tutar; dilim bilgisi güncellenir.
        self.audio_panel.load(clip, self.timeline.get_waveform(clip.file_path))
        self._set_status(
            f"Ses bölündü: {clip.timeline_duration:.2f}s / "
            f"{second.timeline_duration:.2f}s ({clip.file_path.name})"
        )

    def _on_zoom_change(self, value: float) -> None:
        self.timeline.set_zoom(float(value))

    def _pack_videos(self) -> None:
        if len(self.video_clips) < 2:
            return
        pack_sequentially(self.video_clips)
        self.timeline.redraw()
        self._on_timeline_change()
        self._set_status(f"{len(self.video_clips)} video uç uca dizildi.")

    def _fit_audio_to_video(self) -> None:
        """Seçili (yoksa tek) ses klibini video track'inin tam aralığına uydurur."""
        if not self.video_clips or not self.audio_clips:
            return
        selected = self.timeline.selected
        if selected is not None and selected.media_type == MEDIA_TYPE_AUDIO:
            audio = selected
        elif len(self.audio_clips) == 1:
            audio = self.audio_clips[0]
        else:
            messagebox.showinfo(
                "Ses Seçin",
                "Birden çok ses var; uydurmak istediğiniz ses kartını seçin.",
            )
            return

        video_start = min(c.timeline_start for c in self.video_clips)
        video_end = max(c.timeline_end for c in self.video_clips)
        audio.timeline_start = video_start
        audio.timeline_duration = clamp_timeline_duration(
            audio, video_end - video_start
        )
        self.timeline.redraw()
        self._on_timeline_change()
        self._set_status(
            f"Ses video aralığına uyduruldu: süre {audio.timeline_duration:.2f}s, "
            f"hız {audio.speed:.2f}x"
        )

    def _update_duration_label(self) -> None:
        total = total_timeline_duration(self.timeline.all_clips())
        self.duration_label.configure(text=f"Toplam: {total:.2f}s")

    def _update_status_from_state(self) -> None:
        self._update_duration_label()
        has_fit = bool(self.video_clips) and bool(self.audio_clips)
        self.fit_audio_btn.configure(state="normal" if has_fit else "disabled")
        self.pack_videos_btn.configure(
            state="normal" if len(self.video_clips) >= 2 else "disabled"
        )
        if self._ffmpeg_ok and not self._is_processing:
            can_export = bool(self.video_clips)
            state = "normal" if can_export else "disabled"
            self.export_btn.configure(state=state)
            self.update_preview_btn.configure(state=state)

    # ------------------------------------------------------------------ #
    # Export / önizleme
    # ------------------------------------------------------------------ #

    def _select_output_dir(self) -> None:
        selected = filedialog.askdirectory(
            title="Çıktı Klasörü Seç",
            initialdir=str(self.output_dir),
        )
        if not selected:
            return
        self.output_dir = Path(selected)
        ensure_directory(self.output_dir)
        self.output_dir_label.configure(text=f"Çıktı klasörü: {self.output_dir}")

    def _start_export(self) -> None:
        output_path = ensure_directory(self.output_dir) / ensure_mp4_extension(
            self.filename_entry.get()
        )
        self._start_render(output_path, preview=False)

    def _start_preview(self) -> None:
        ensure_directory(TEMP_DIR)
        # Oynatıcı dosyayı açık tutuyorsa FFmpeg üzerine yazamaz; önce bırak.
        self.player.unload()
        output_path = TEMP_DIR / "timeline_preview.mp4"
        self._start_render(output_path, preview=True)

    def _start_render(self, output_path: Path, *, preview: bool) -> None:
        if self._is_processing:
            return
        base_info = self.base_video_info
        if not self.video_clips or base_info is None:
            messagebox.showerror(
                "Video Gerekli", "Dışa aktarmak için önce bir video ekleyin."
            )
            return

        try:
            cmd = build_export_command(
                list(self.video_clips),
                list(self.audio_clips),
                base_info,
                output_path,
                preview=preview,
            )
        except (ExportError, FFmpegNotFoundError) as exc:
            messagebox.showerror("Export Hatası", str(exc))
            return

        total = total_timeline_duration(self.timeline.all_clips())
        self._is_processing = True
        self._cancel_event.clear()
        self._set_busy(True)
        self.export_btn.configure(state="disabled")
        self.update_preview_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.open_output_btn.configure(state="disabled")
        self.open_video_btn.configure(state="disabled")
        self.progress.set(0)
        self._set_status(
            "Önizleme oluşturuluyor..." if preview else "Export başlatılıyor..."
        )

        threading.Thread(
            target=self._render_worker,
            args=(cmd, total, output_path, preview),
            daemon=True,
        ).start()

    def _render_worker(
        self,
        cmd: list[str],
        total: float,
        output_path: Path,
        preview: bool,
    ) -> None:
        try:
            run_export(cmd, total, self._ui_progress, self._cancel_event)
            ogg_path: Optional[Path] = None
            if preview:
                candidate = output_path.with_suffix(".ogg")
                if extract_preview_audio(output_path, candidate):
                    ogg_path = candidate
            self.after(
                0, lambda: self._on_render_success(output_path, preview, ogg_path)
            )
        except ExportError as exc:
            self.after(0, lambda: self._on_render_error(str(exc)))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self.after(0, lambda: self._on_render_error(f"Beklenmeyen hata: {exc}"))

    def _cancel_export(self) -> None:
        if self._is_processing:
            self._cancel_event.set()
            self._set_status("İptal ediliyor...")

    def _ui_progress(self, value: float, message: str) -> None:
        self.after(0, lambda: self._apply_progress(value, message))

    def _apply_progress(self, value: float, message: str) -> None:
        self.progress.set(value)
        self.status_label.configure(text=message)

    def _finish_processing(self) -> None:
        self._is_processing = False
        self._set_busy(False)
        self.cancel_btn.configure(state="disabled")
        self._update_status_from_state()

    def _on_render_success(
        self,
        output_path: Path,
        preview: bool,
        ogg_path: Optional[Path] = None,
    ) -> None:
        self._finish_processing()
        self.progress.set(1.0)
        if preview:
            self.player.load(output_path, ogg_path)
            self._set_status(
                "Önizleme hazır. Oynat ile izleyin; cetvele tıklayarak "
                "veya playhead'i sürükleyerek konum değiştirin."
            )
        else:
            self.last_output_path = output_path
            self.open_output_btn.configure(state="normal")
            self.open_video_btn.configure(state="normal")
            self._set_status(f"Export tamamlandı.\nÇıktı: {output_path}")

    def _on_render_error(self, message: str) -> None:
        self._finish_processing()
        self.progress.set(0)
        self._set_status(f"Hata: {message}")
        if "iptal" not in message.lower():
            messagebox.showerror("Export Hatası", message)

    def _set_status(self, message: str) -> None:
        self.status_label.configure(text=message)

    def _open_output_folder(self) -> None:
        target = self.output_dir
        ensure_directory(target)
        try:
            open_path(target)
        except OSError as exc:
            messagebox.showerror("Açılamadı", f"Klasör açılamadı: {exc}")

    def _open_output_video(self) -> None:
        if self.last_output_path is None or not self.last_output_path.exists():
            messagebox.showwarning("Video Yok", "Açılacak çıktı videosu yok.")
            return
        try:
            open_path(self.last_output_path)
        except OSError as exc:
            messagebox.showerror("Açılamadı", f"Video açılamadı: {exc}")
