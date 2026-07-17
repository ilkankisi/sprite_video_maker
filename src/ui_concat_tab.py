"""Videoları uç uca birleştirme sekmesi."""

from __future__ import annotations

import threading
import traceback
import tkinter
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
from tkinter import filedialog, messagebox

from src.file_utils import (
    ensure_directory,
    ensure_mp4_extension,
    is_supported_video,
    open_path,
)
from src.video_concatenator import concatenate_videos
from src.video_creator import VideoCreationError


class VideoConcatTab(ctk.CTkFrame):
    """Birden fazla videoyu sırayla birleştirme arayüzü."""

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

        self.video_paths: list[Path] = []
        self.output_dir = default_output_dir
        self.last_output_path: Optional[Path] = None
        self._selected_index: Optional[int] = None
        self._is_processing = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_ui()
        self._refresh_list()

    def _build_ui(self) -> None:
        container = ctk.CTkScrollableFrame(self, fg_color="transparent")
        container.grid(row=0, column=0, sticky="nsew")
        container.grid_columnconfigure(0, weight=1)

        list_card = self._make_card(container, "1. Video Listesi (sıra = birleşme sırası)")
        list_card.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        list_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            list_card,
            text=(
                "Aynı video birden fazla eklenebilir. Seçip 'Kopyala' ile "
                "istediğiniz kadar tekrarlayın."
            ),
            text_color=("gray20", "gray70"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 8))

        self.list_box = ctk.CTkTextbox(list_card, height=180, activate_scrollbars=True)
        self.list_box.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))
        self.list_box.configure(state="disabled")
        self.list_box.bind("<ButtonRelease-1>", self._on_list_click)

        buttons = ctk.CTkFrame(list_card, fg_color="transparent")
        buttons.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 12))
        buttons.grid_columnconfigure((0, 1, 2, 3, 4), weight=1)

        ctk.CTkButton(buttons, text="Video Ekle", command=self._add_videos).grid(
            row=0, column=0, sticky="ew", padx=(0, 4)
        )
        ctk.CTkButton(buttons, text="Kopyala", command=self._duplicate_selected).grid(
            row=0, column=1, sticky="ew", padx=4
        )
        ctk.CTkButton(buttons, text="Kaldır", command=self._remove_selected).grid(
            row=0, column=2, sticky="ew", padx=4
        )
        ctk.CTkButton(buttons, text="Yukarı", command=self._move_up).grid(
            row=0, column=3, sticky="ew", padx=4
        )
        ctk.CTkButton(buttons, text="Aşağı", command=self._move_down).grid(
            row=0, column=4, sticky="ew", padx=(4, 0)
        )

        output_card = self._make_card(container, "2. Çıktı")
        output_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        output_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(output_card, text="Birleşik video dosya adı").grid(
            row=1, column=0, sticky="w", padx=12, pady=(0, 4)
        )
        self.filename_entry = ctk.CTkEntry(output_card)
        self.filename_entry.insert(0, "merged_video.mp4")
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

        self.match_size_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            container,
            text="Tüm videoları ilk videonun boyutuna ölçekle",
            variable=self.match_size_var,
        ).grid(row=2, column=0, sticky="w", pady=(0, 10))

        self.merge_btn = ctk.CTkButton(
            container,
            text="Videoları Birleştir",
            command=self._start_merge,
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
        )
        self.merge_btn.grid(row=3, column=0, sticky="ew", pady=(4, 10))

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

        self.open_video_btn = ctk.CTkButton(
            actions,
            text="Birleşik Videoyu Aç",
            command=self._open_merged_video,
            state="disabled",
        )
        self.open_video_btn.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        status_card = self._make_card(container, "Durum")
        status_card.grid(row=5, column=0, sticky="ew", pady=(0, 4))
        status_card.grid_columnconfigure(0, weight=1)

        self.progress = ctk.CTkProgressBar(status_card)
        self.progress.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        self.progress.set(0)

        self.status_label = ctk.CTkLabel(
            status_card,
            text="Hazır. En az iki video ekleyin.",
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

    def _refresh_list(self) -> None:
        self.list_box.configure(state="normal")
        self.list_box.delete("1.0", "end")
        if not self.video_paths:
            self._selected_index = None
            self.list_box.insert("end", "Henüz video eklenmedi.\n")
        else:
            if self._selected_index is not None and self._selected_index >= len(
                self.video_paths
            ):
                self._selected_index = len(self.video_paths) - 1
            for index, path in enumerate(self.video_paths, start=1):
                prefix = "▶ " if index - 1 == self._selected_index else "  "
                self.list_box.insert("end", f"{prefix}{index}. {path.name}\n    {path}\n")
        self.list_box.configure(state="disabled")

    def _on_list_click(self, event: object) -> None:
        if not self.video_paths:
            return
        try:
            line = int(self.list_box.index(f"@{event.x},{event.y}").split(".")[0])
            index = (line - 1) // 2
        except (ValueError, AttributeError, tkinter.TclError):
            return
        if 0 <= index < len(self.video_paths):
            self._selected_index = index
            self._refresh_list()

    def _get_selected_index(self) -> Optional[int]:
        if self._selected_index is not None and 0 <= self._selected_index < len(
            self.video_paths
        ):
            return self._selected_index
        return None

    def _add_videos(self) -> None:
        file_paths = filedialog.askopenfilenames(
            title="Video Seç",
            filetypes=[
                ("Video dosyaları", "*.mp4 *.mov *.avi *.webm *.mkv"),
                ("MP4", "*.mp4"),
                ("Tüm dosyalar", "*.*"),
            ],
        )
        if not file_paths:
            return

        added = 0
        for file_path in file_paths:
            path = Path(file_path)
            if not is_supported_video(path):
                messagebox.showwarning(
                    "Desteklenmeyen Format",
                    f"Atlandı (desteklenmiyor): {path.name}",
                )
                continue
            # Aynı dosyanın tekrar eklenmesi özellikle desteklenir.
            self.video_paths.append(path)
            added += 1

        self._refresh_list()
        if added:
            self._set_status(f"{added} video eklendi. Toplam: {len(self.video_paths)}")

    def _duplicate_selected(self) -> None:
        index = self._get_selected_index()
        if index is None:
            messagebox.showinfo(
                "Seçim Yok",
                "Kopyalamak için listeden bir video seçin.",
            )
            return

        path = self.video_paths[index]
        insert_at = index + 1
        self.video_paths.insert(insert_at, path)
        self._selected_index = insert_at
        self._refresh_list()
        self._set_status(
            f"Kopyalandı: {path.name} (listedeki toplam: {len(self.video_paths)})"
        )

    def _remove_selected(self) -> None:
        index = self._get_selected_index()
        if index is None:
            messagebox.showinfo("Seçim Yok", "Kaldırmak için listeden bir satıra tıklayın.")
            return
        removed = self.video_paths.pop(index)
        self._refresh_list()
        self._set_status(f"Kaldırıldı: {removed.name}")

    def _move_up(self) -> None:
        index = self._get_selected_index()
        if index is None or index == 0:
            return
        self.video_paths[index - 1], self.video_paths[index] = (
            self.video_paths[index],
            self.video_paths[index - 1],
        )
        self._selected_index = index - 1
        self._refresh_list()
        self._set_status(f"Sıra güncellendi: {self.video_paths[index - 1].name} yukarı taşındı.")

    def _move_down(self) -> None:
        index = self._get_selected_index()
        if index is None or index >= len(self.video_paths) - 1:
            return
        self.video_paths[index + 1], self.video_paths[index] = (
            self.video_paths[index],
            self.video_paths[index + 1],
        )
        self._selected_index = index + 1
        self._refresh_list()
        self._set_status(f"Sıra güncellendi: {self.video_paths[index + 1].name} aşağı taşındı.")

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

    def _start_merge(self) -> None:
        if self._is_processing:
            return
        if len(self.video_paths) < 2:
            messagebox.showerror(
                "Yetersiz Video",
                "Birleştirmek için en az iki video ekleyin.",
            )
            return

        output_path = ensure_directory(self.output_dir) / ensure_mp4_extension(
            self.filename_entry.get()
        )

        self._is_processing = True
        self._set_busy(True)
        self.merge_btn.configure(state="disabled")
        self.open_output_btn.configure(state="disabled")
        self.open_video_btn.configure(state="disabled")
        self.progress.set(0)
        self._set_status("Birleştirme başlatılıyor...")

        threading.Thread(
            target=self._merge_videos,
            args=(list(self.video_paths), output_path, self.match_size_var.get()),
            daemon=True,
        ).start()

    def _merge_videos(
        self,
        video_paths: list[Path],
        output_path: Path,
        match_size: bool,
    ) -> None:
        try:
            concatenate_videos(
                video_paths,
                output_path,
                match_size=match_size,
                progress=self._ui_progress,
            )
            self.after(0, lambda: self._on_success(output_path, len(video_paths)))
        except (VideoCreationError, OSError) as exc:
            self.after(0, lambda: self._on_error(str(exc)))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self.after(0, lambda: self._on_error(f"Beklenmeyen hata: {exc}"))

    def _ui_progress(self, value: float, message: str) -> None:
        self.after(0, lambda: self._apply_progress(value, message))

    def _apply_progress(self, value: float, message: str) -> None:
        self.progress.set(value)
        self.status_label.configure(text=message)

    def _on_success(self, output_path: Path, count: int) -> None:
        self._is_processing = False
        self._set_busy(False)
        self.merge_btn.configure(state="normal")
        self.last_output_path = output_path
        self.open_output_btn.configure(state="normal")
        self.open_video_btn.configure(state="normal")
        self.progress.set(1.0)
        self._set_status(
            f"Birleştirme tamamlandı.\n"
            f"Video sayısı: {count}\n"
            f"Çıktı: {output_path}"
        )

    def _on_error(self, message: str) -> None:
        self._is_processing = False
        self._set_busy(False)
        self.merge_btn.configure(state="normal")
        self.progress.set(0)
        self._set_status(f"Hata: {message}")
        messagebox.showerror("Birleştirme Hatası", message)

    def _set_status(self, message: str) -> None:
        self.status_label.configure(text=message)

    def _open_output_folder(self) -> None:
        target = self.output_dir
        ensure_directory(target)
        try:
            open_path(target)
        except OSError as exc:
            messagebox.showerror("Açılamadı", f"Klasör açılamadı: {exc}")

    def _open_merged_video(self) -> None:
        if self.last_output_path is None or not self.last_output_path.exists():
            messagebox.showwarning("Video Yok", "Açılacak birleşik video yok.")
            return
        try:
            open_path(self.last_output_path)
        except OSError as exc:
            messagebox.showerror("Açılamadı", f"Video açılamadı: {exc}")
