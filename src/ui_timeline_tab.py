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
from src.file_utils import ensure_directory, ensure_mp4_extension, open_path
from src.media_visuals import TEMP_DIR, generate_thumbnails, generate_waveform_peaks
from src.timeline_canvas import TimelineCanvas
from src.timeline_export import ExportError, build_export_command, run_export
from src.timeline_models import (
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_VIDEO,
    TimelineClip,
    clamp_timeline_duration,
    total_timeline_duration,
)

SUPPORTED_TIMELINE_VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
SUPPORTED_TIMELINE_AUDIO = {".mp3", ".wav", ".aac", ".m4a", ".ogg", ".flac"}

MIN_ZOOM = 20.0
MAX_ZOOM = 300.0
DEFAULT_ZOOM = 100.0


class TimelineTab(ctk.CTkFrame):
    """Bir video ve bir ses kartını timeline üzerinde birleştirme arayüzü."""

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

        self.video_clip: Optional[TimelineClip] = None
        self.audio_clip: Optional[TimelineClip] = None
        self.video_info: Optional[MediaInfo] = None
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
        media_card.grid_columnconfigure((0, 1, 2), weight=1)

        self.add_video_btn = ctk.CTkButton(
            media_card, text="Video Ekle", command=self._add_video
        )
        self.add_video_btn.grid(row=1, column=0, sticky="ew", padx=(12, 4), pady=(0, 8))

        self.add_audio_btn = ctk.CTkButton(
            media_card, text="Ses Ekle", command=self._add_audio
        )
        self.add_audio_btn.grid(row=1, column=1, sticky="ew", padx=4, pady=(0, 8))

        self.fit_audio_btn = ctk.CTkButton(
            media_card,
            text="Sesi Videoya Uydur",
            command=self._fit_audio_to_video,
            state="disabled",
        )
        self.fit_audio_btn.grid(row=1, column=2, sticky="ew", padx=(4, 12), pady=(0, 8))

        self.media_info_label = ctk.CTkLabel(
            media_card,
            text=(
                "Kartı gövdesinden sürükleyerek başlangıcı, sağ kenarından "
                "çekiştirerek süreyi (ve hızı) değiştirin. Delete: seçili kartı kaldır."
            ),
            text_color=("gray20", "gray70"),
            anchor="w",
            wraplength=660,
            justify="left",
        )
        self.media_info_label.grid(
            row=2, column=0, columnspan=3, sticky="ew", padx=12, pady=(0, 12)
        )

        # --- 2. Timeline ---
        timeline_card = self._make_card(container, "2. Timeline")
        timeline_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        timeline_card.grid_columnconfigure(0, weight=1)

        canvas_frame = ctk.CTkFrame(timeline_card, fg_color="transparent")
        canvas_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 4))
        canvas_frame.grid_columnconfigure(0, weight=1)

        self.timeline = TimelineCanvas(
            canvas_frame,
            on_change=self._on_timeline_change,
            on_delete=self._on_clip_delete,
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

        # --- 3. Çıktı ---
        output_card = self._make_card(container, "3. Çıktı")
        output_card.grid(row=2, column=0, sticky="ew", pady=(0, 10))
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
        actions.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        actions.grid_columnconfigure((0, 1), weight=1)

        self.preview_btn = ctk.CTkButton(
            actions,
            text="Önizleme Oluştur ve Aç",
            command=self._start_preview,
            height=42,
        )
        self.preview_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.export_btn = ctk.CTkButton(
            actions,
            text="MP4 Olarak Dışa Aktar",
            command=self._start_export,
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.export_btn.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        open_row = ctk.CTkFrame(container, fg_color="transparent")
        open_row.grid(row=4, column=0, sticky="ew", pady=(0, 10))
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
        status_card.grid(row=5, column=0, sticky="ew", pady=(0, 4))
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
                self.preview_btn,
                self.export_btn,
            ):
                btn.configure(state="disabled")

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

        self.video_info = info
        self.video_clip = TimelineClip(
            file_path=path,
            media_type=MEDIA_TYPE_VIDEO,
            original_duration=info.duration,
        )
        self.timeline.set_video_clip(self.video_clip)
        self._update_status_from_state()
        self._set_status(
            f"Video eklendi: {path.name} ({info.duration:.2f}s"
            + (f", {info.width}x{info.height}" if info.width else "")
            + ")"
        )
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

        self.audio_clip = TimelineClip(
            file_path=path,
            media_type=MEDIA_TYPE_AUDIO,
            original_duration=info.duration,
        )
        self.timeline.set_audio_clip(self.audio_clip)
        self._update_status_from_state()
        self._set_status(f"Ses eklendi: {path.name} ({info.duration:.2f}s)")
        threading.Thread(
            target=self._load_waveform, args=(path,), daemon=True
        ).start()

    def _load_thumbnails(self, path: Path, duration: float) -> None:
        try:
            images = generate_thumbnails(path, duration)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return
        if images and self.video_clip is not None and self.video_clip.file_path == path:
            self.after(0, lambda: self.timeline.set_thumbnails(images))

    def _load_waveform(self, path: Path) -> None:
        try:
            peaks = generate_waveform_peaks(path)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return
        if peaks and self.audio_clip is not None and self.audio_clip.file_path == path:
            self.after(0, lambda: self.timeline.set_waveform(peaks))

    # ------------------------------------------------------------------ #
    # Timeline olayları
    # ------------------------------------------------------------------ #

    def _on_timeline_change(self) -> None:
        self._update_duration_label()

    def _on_clip_delete(self, media_type: str) -> None:
        if media_type == MEDIA_TYPE_VIDEO:
            self.video_clip = None
            self.video_info = None
            self.timeline.set_video_clip(None)
            self._set_status("Video kartı kaldırıldı.")
        else:
            self.audio_clip = None
            self.timeline.set_audio_clip(None)
            self._set_status("Ses kartı kaldırıldı.")
        self._update_status_from_state()

    def _on_zoom_change(self, value: float) -> None:
        self.timeline.set_zoom(float(value))

    def _fit_audio_to_video(self) -> None:
        if self.video_clip is None or self.audio_clip is None:
            return
        self.audio_clip.timeline_start = self.video_clip.timeline_start
        self.audio_clip.timeline_duration = clamp_timeline_duration(
            self.audio_clip, self.video_clip.timeline_duration
        )
        self.timeline.redraw()
        self._update_duration_label()
        self._set_status(
            f"Ses videoya uyduruldu: süre {self.audio_clip.timeline_duration:.2f}s, "
            f"hız {self.audio_clip.speed:.2f}x"
        )

    def _update_duration_label(self) -> None:
        total = total_timeline_duration(self.video_clip, self.audio_clip)
        self.duration_label.configure(text=f"Toplam: {total:.2f}s")

    def _update_status_from_state(self) -> None:
        self._update_duration_label()
        has_both = self.video_clip is not None and self.audio_clip is not None
        self.fit_audio_btn.configure(state="normal" if has_both else "disabled")
        if self._ffmpeg_ok and not self._is_processing:
            can_export = self.video_clip is not None
            state = "normal" if can_export else "disabled"
            self.export_btn.configure(state=state)
            self.preview_btn.configure(state=state)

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
        output_path = TEMP_DIR / "timeline_preview.mp4"
        self._start_render(output_path, preview=True)

    def _start_render(self, output_path: Path, *, preview: bool) -> None:
        if self._is_processing:
            return
        if self.video_clip is None or self.video_info is None:
            messagebox.showerror(
                "Video Gerekli", "Dışa aktarmak için önce bir video ekleyin."
            )
            return

        try:
            cmd = build_export_command(
                self.video_clip,
                self.audio_clip,
                self.video_info,
                output_path,
                preview=preview,
            )
        except (ExportError, FFmpegNotFoundError) as exc:
            messagebox.showerror("Export Hatası", str(exc))
            return

        total = total_timeline_duration(self.video_clip, self.audio_clip)
        self._is_processing = True
        self._cancel_event.clear()
        self._set_busy(True)
        self.export_btn.configure(state="disabled")
        self.preview_btn.configure(state="disabled")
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
            self.after(0, lambda: self._on_render_success(output_path, preview))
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

    def _on_render_success(self, output_path: Path, preview: bool) -> None:
        self._finish_processing()
        self.progress.set(1.0)
        if preview:
            self._set_status(f"Önizleme hazır: {output_path}")
            try:
                open_path(output_path)
            except OSError as exc:
                messagebox.showerror("Açılamadı", f"Önizleme açılamadı: {exc}")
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
