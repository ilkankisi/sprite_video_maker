"""Sprite sheet → video sekmesi."""

from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image
from tkinter import filedialog, messagebox

from src.config import (
    DEFAULT_FPS,
    SPLIT_MODE_AUTO,
    SPLIT_MODE_EQUAL,
    SPLIT_MODE_GRID_LINES,
)
from src.file_utils import (
    ensure_directory,
    ensure_mp4_extension,
    is_supported_image,
    open_path,
)
from src.pipeline import PipelineRequest, PipelineResult, run_pipeline
from src.sprite_processor import GridDetection, SpriteProcessingError, detect_grid_structure
from src.video_creator import VideoCreationError

PREVIEW_SIZE = (260, 260)
ProgressCallback = Callable[[float, str], None]


class SpriteSheetTab(ctk.CTkFrame):
    """Sprite sheet'ten video üretme arayüzü."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        project_root: Path,
        default_output_dir: Path,
        set_busy: Callable[[bool], None],
        **kwargs: object,
    ) -> None:
        super().__init__(master, fg_color="transparent", **kwargs)
        self.project_root = project_root
        self.default_output_dir = default_output_dir
        self._set_busy = set_busy

        self.sprite_path: Optional[Path] = None
        self._sprite_size: Optional[tuple[int, int]] = None
        self._grid: Optional[GridDetection] = None
        self.output_dir = default_output_dir
        self.last_output_dir: Optional[Path] = None
        self.last_frame_path: Optional[Path] = None
        self._preview_image: Optional[ctk.CTkImage] = None
        self._is_processing = False

        self.grid_columnconfigure(0, weight=1)
        self._build_ui()
        self._set_result_buttons_enabled(False)

    def _build_ui(self) -> None:
        container = ctk.CTkScrollableFrame(self, fg_color="transparent")
        container.grid(row=0, column=0, sticky="nsew")
        container.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        sheet_card = self._make_card(container, "1. Sprite Sheet Seç")
        sheet_card.grid(row=0, column=0, sticky="ew", pady=(0, 10))

        ctk.CTkButton(
            sheet_card,
            text="Dosya Seç",
            command=self._select_sprite_sheet,
            width=140,
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 8))

        self.path_label = ctk.CTkLabel(
            sheet_card,
            text="Dosya seçilmedi",
            anchor="w",
            wraplength=660,
            text_color=("gray20", "gray70"),
        )
        self.path_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))

        self.preview_label = ctk.CTkLabel(
            sheet_card,
            text="Önizleme yok",
            width=PREVIEW_SIZE[0],
            height=PREVIEW_SIZE[1],
            fg_color=("gray85", "gray25"),
            corner_radius=8,
        )
        self.preview_label.grid(row=3, column=0, sticky="w", padx=12, pady=(0, 8))

        self.grid_info_label = ctk.CTkLabel(
            sheet_card,
            text="Grid: sheet seçilince otomatik tespit edilir",
            anchor="w",
            justify="left",
            wraplength=660,
            text_color=("gray20", "gray70"),
        )
        self.grid_info_label.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 12))

        video_card = self._make_card(container, "2. Video")
        video_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        video_card.grid_columnconfigure(0, weight=1)

        self.fps_entry = self._labeled_entry(video_card, "FPS", str(DEFAULT_FPS), 1, 0)

        ctk.CTkLabel(video_card, text="Video dosya adı").grid(
            row=3, column=0, sticky="w", padx=12, pady=(4, 4)
        )
        self.filename_entry = ctk.CTkEntry(video_card)
        self.filename_entry.insert(0, "output_video.mp4")
        self.filename_entry.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 8))

        ctk.CTkButton(
            video_card,
            text="Çıktı Klasörü Seç",
            command=self._select_output_dir,
            width=160,
        ).grid(row=5, column=0, sticky="w", padx=12, pady=(0, 4))

        self.output_dir_label = ctk.CTkLabel(
            video_card,
            text=f"Çıktı klasörü: {self.output_dir}",
            anchor="w",
            wraplength=660,
            text_color=("gray20", "gray70"),
        )
        self.output_dir_label.grid(row=6, column=0, sticky="ew", padx=12, pady=(0, 12))

        options_card = self._make_card(container, "3. Seçenekler")
        options_card.grid(row=2, column=0, sticky="ew", pady=(0, 10))

        self.save_last_var = ctk.BooleanVar(value=True)
        self.save_debug_grid_var = ctk.BooleanVar(value=True)
        self.split_mode_var = ctk.StringVar(value="Otomatik (Hibrit)")

        ctk.CTkLabel(options_card, text="Crop modu", anchor="w").grid(
            row=1, column=0, sticky="w", padx=12, pady=(0, 4)
        )
        ctk.CTkOptionMenu(
            options_card,
            variable=self.split_mode_var,
            values=["Otomatik (Hibrit)", "Beyaz çizgiler", "Eşit bölme"],
            width=220,
        ).grid(row=2, column=0, sticky="w", padx=12, pady=(0, 8))

        ctk.CTkCheckBox(
            options_card,
            text="Son frame'i kaydet",
            variable=self.save_last_var,
        ).grid(row=3, column=0, sticky="w", padx=12, pady=(0, 6))

        ctk.CTkCheckBox(
            options_card,
            text="debug_grid.png oluştur",
            variable=self.save_debug_grid_var,
        ).grid(row=4, column=0, sticky="w", padx=12, pady=(0, 12))

        self.create_btn = ctk.CTkButton(
            container,
            text="Videoyu Oluştur",
            command=self._start_processing,
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.create_btn.grid(row=3, column=0, sticky="ew", pady=(4, 10))

        actions = ctk.CTkFrame(container, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", pady=(0, 10))
        actions.grid_columnconfigure((0, 1), weight=1)

        self.open_output_btn = ctk.CTkButton(
            actions,
            text="Çıktı Klasörünü Aç",
            command=self._open_output_folder,
            state="disabled",
        )
        self.open_output_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))

        self.open_last_frame_btn = ctk.CTkButton(
            actions,
            text="Son Frame'i Aç",
            command=self._open_last_frame,
            state="disabled",
        )
        self.open_last_frame_btn.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        status_card = self._make_card(container, "Durum")
        status_card.grid(row=5, column=0, sticky="ew", pady=(0, 4))
        status_card.grid_columnconfigure(0, weight=1)

        self.progress = ctk.CTkProgressBar(status_card)
        self.progress.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        self.progress.set(0)

        self.status_label = ctk.CTkLabel(
            status_card,
            text="Hazır. Sprite sheet seçin — grid otomatik tespit edilir.",
            anchor="w",
            wraplength=660,
            justify="left",
        )
        self.status_label.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))

    def _make_card(self, parent: ctk.CTkBaseClass, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(parent, corner_radius=10)
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 8))
        return card

    def _labeled_entry(
        self,
        parent: ctk.CTkFrame,
        label: str,
        default: str,
        row: int,
        column: int,
    ) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label).grid(
            row=row, column=column, sticky="w", padx=12, pady=(0, 4)
        )
        entry = ctk.CTkEntry(parent, width=140)
        entry.insert(0, default)
        entry.grid(row=row + 1, column=column, sticky="w", padx=12, pady=(0, 8))
        return entry

    def _parse_positive_int(self, value: str, name: str) -> int:
        try:
            number = int(value.strip())
        except ValueError as exc:
            raise ValueError(f"{name} pozitif bir tam sayı olmalıdır.") from exc
        if number < 1:
            raise ValueError(f"{name} 1 veya daha büyük olmalıdır.")
        return number

    def _resolve_split_mode(self, label: str) -> str:
        mapping = {
            "Otomatik (Hibrit)": SPLIT_MODE_AUTO,
            "Beyaz çizgiler": SPLIT_MODE_GRID_LINES,
            "Eşit bölme": SPLIT_MODE_EQUAL,
        }
        mode = mapping.get(label)
        if mode is None:
            raise ValueError("Geçersiz crop modu seçildi.")
        return mode

    def _select_sprite_sheet(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Sprite Sheet Seç",
            filetypes=[
                ("Görsel dosyaları", "*.png *.jpg *.jpeg"),
                ("PNG", "*.png"),
                ("JPEG", "*.jpg *.jpeg"),
                ("Tüm dosyalar", "*.*"),
            ],
        )
        if not file_path:
            return

        path = Path(file_path)
        if not is_supported_image(path):
            messagebox.showerror(
                "Desteklenmeyen Format",
                "Yalnızca PNG, JPG ve JPEG dosyaları desteklenir.",
            )
            return

        try:
            image = Image.open(path)
            image.load()
            grid = detect_grid_structure(image)
        except SpriteProcessingError as exc:
            messagebox.showerror("Grid Tespit Hatası", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Görsel Hatası", str(exc))
            return

        self.sprite_path = path
        self._sprite_size = (image.width, image.height)
        self._grid = grid
        self.path_label.configure(text=str(path))
        self.grid_info_label.configure(
            text=(
                f"Tespit edilen grid: {grid.columns}×{grid.rows}  |  "
                f"Hücre ≈ {grid.cell_width}×{grid.cell_height}  |  "
                f"Frame: {grid.columns * grid.rows}  |  "
                f"Yöntem: {grid.method}"
            )
        )
        self._show_preview(image)
        self._set_status(
            f"Sprite seçildi: {image.width}x{image.height} → "
            f"{grid.columns}×{grid.rows} grid, hücre ≈ {grid.cell_width}x{grid.cell_height}"
        )

    def _show_preview(self, image: Image.Image) -> None:
        preview = image.copy()
        preview.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
        self._preview_image = ctk.CTkImage(
            light_image=preview.convert("RGBA"),
            dark_image=preview.convert("RGBA"),
            size=preview.size,
        )
        self.preview_label.configure(image=self._preview_image, text="")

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

    def _build_request(self) -> PipelineRequest:
        if self.sprite_path is None or self._grid is None:
            raise ValueError("Lütfen önce bir sprite sheet seçin.")
        if not self.sprite_path.exists():
            raise ValueError("Seçilen sprite sheet dosyası bulunamadı.")
        if not is_supported_image(self.sprite_path):
            raise ValueError("Desteklenmeyen dosya formatı.")

        fps = self._parse_positive_int(self.fps_entry.get(), "FPS")
        grid = self._grid

        return PipelineRequest(
            sprite_path=self.sprite_path,
            columns=grid.columns,
            rows=grid.rows,
            fps=fps,
            filename=ensure_mp4_extension(self.filename_entry.get()),
            output_dir=ensure_directory(self.output_dir),
            temp_root=ensure_directory(self.project_root / "temp"),
            save_last=self.save_last_var.get(),
            save_debug_grid=self.save_debug_grid_var.get(),
            split_mode=self._resolve_split_mode(self.split_mode_var.get()),
            frame_width=grid.cell_width,
            frame_height=grid.cell_height,
        )

    def _start_processing(self) -> None:
        if self._is_processing:
            return
        try:
            request = self._build_request()
        except ValueError as exc:
            messagebox.showerror("Doğrulama Hatası", str(exc))
            self._set_status(str(exc))
            return

        self._is_processing = True
        self._set_busy(True)
        self.create_btn.configure(state="disabled")
        self._set_result_buttons_enabled(False)
        self.progress.set(0)
        self._set_status("İşlem başlatılıyor...")

        threading.Thread(
            target=self._process_video,
            args=(request,),
            daemon=True,
        ).start()

    def _process_video(self, request: PipelineRequest) -> None:
        try:
            result = run_pipeline(request, progress=self._ui_progress)
            self.after(0, lambda: self._on_success(result))
        except (SpriteProcessingError, VideoCreationError, ValueError, OSError) as exc:
            self.after(0, lambda: self._on_error(str(exc)))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self.after(0, lambda: self._on_error(f"Beklenmeyen hata: {exc}"))

    def _ui_progress(self, value: float, message: str) -> None:
        self.after(0, lambda: self._apply_progress(value, message))

    def _apply_progress(self, value: float, message: str) -> None:
        self.progress.set(value)
        self.status_label.configure(text=message)

    def _on_success(self, result: PipelineResult) -> None:
        self._is_processing = False
        self._set_busy(False)
        self.create_btn.configure(state="normal")
        self.last_output_dir = result.output_dir
        self.last_frame_path = result.last_frame_path
        self._set_result_buttons_enabled(
            True, has_last_frame=result.last_frame_path is not None
        )

        lines = [
            "Video başarıyla oluşturuldu.",
            f"Video: {result.video_path}",
            f"Frames folder: {result.frames_dir}",
            f"Grid: {result.inspection.columns}×{result.inspection.rows}",
            f"Video size: {result.video_size[0]}x{result.video_size[1]}",
            f"FPS: {result.fps} | Frames: {result.frame_count} | "
            f"Duration ≈ {result.frame_count / result.fps:.2f}s",
        ]
        if result.last_frame_path is not None:
            lines.append(f"Last frame: {result.last_frame_path}")
        if result.debug_grid_path is not None:
            lines.append(f"Debug grid: {result.debug_grid_path}")

        self.status_label.configure(text="\n".join(lines))
        self.progress.set(1.0)

    def _on_error(self, message: str) -> None:
        self._is_processing = False
        self._set_busy(False)
        self.create_btn.configure(state="normal")
        self.progress.set(0)
        self.status_label.configure(text=f"Hata: {message}")
        messagebox.showerror("İşlem Hatası", message)

    def _set_result_buttons_enabled(
        self, enabled: bool, has_last_frame: bool = False
    ) -> None:
        self.open_output_btn.configure(state="normal" if enabled else "disabled")
        self.open_last_frame_btn.configure(
            state="normal" if enabled and has_last_frame else "disabled"
        )

    def _set_status(self, message: str) -> None:
        self.status_label.configure(text=message)

    def _open_output_folder(self) -> None:
        target = self.last_output_dir or self.output_dir
        ensure_directory(target)
        try:
            open_path(target)
        except OSError as exc:
            messagebox.showerror("Açılamadı", f"Klasör açılamadı: {exc}")

    def _open_last_frame(self) -> None:
        if self.last_frame_path is None or not self.last_frame_path.exists():
            messagebox.showwarning("Son Frame Yok", "Açılacak son frame yok.")
            return
        try:
            open_path(self.last_frame_path)
        except OSError as exc:
            messagebox.showerror("Açılamadı", f"Son frame açılamadı: {exc}")
