"""Ana uygulama penceresi — sekmeli arayüz."""

from __future__ import annotations

from pathlib import Path

import customtkinter as ctk

from src.file_utils import ensure_directory
from src.ui_concat_tab import VideoConcatTab
from src.ui_sprite_tab import SpriteSheetTab
from src.ui_timeline_tab import TimelineTab

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"


class SpriteVideoMakerApp(ctk.CTk):
    """Sprite sheet ve video birleştirme sekmelerini barındıran ana pencere."""

    def __init__(self) -> None:
        super().__init__()

        ensure_directory(DEFAULT_OUTPUT_DIR)
        ensure_directory(PROJECT_ROOT / "temp")

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("Sprite Sheet Video Maker")
        self.geometry("780x820")
        self.minsize(720, 700)

        self._busy = False
        self._build_ui()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            self,
            text="Sprite Sheet Video Maker",
            font=ctk.CTkFont(size=22, weight="bold"),
        ).grid(row=0, column=0, sticky="w", padx=20, pady=(16, 8))

        self.tabs = ctk.CTkTabview(self)
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 16))
        self.tabs.add("Sprite Sheet → Video")
        self.tabs.add("Video Birleştir")
        self.tabs.add("Video + Ses")

        sprite_parent = self.tabs.tab("Sprite Sheet → Video")
        concat_parent = self.tabs.tab("Video Birleştir")
        timeline_parent = self.tabs.tab("Video + Ses")
        sprite_parent.grid_columnconfigure(0, weight=1)
        sprite_parent.grid_rowconfigure(0, weight=1)
        concat_parent.grid_columnconfigure(0, weight=1)
        concat_parent.grid_rowconfigure(0, weight=1)
        timeline_parent.grid_columnconfigure(0, weight=1)
        timeline_parent.grid_rowconfigure(0, weight=1)

        self.sprite_tab = SpriteSheetTab(
            sprite_parent,
            project_root=PROJECT_ROOT,
            default_output_dir=DEFAULT_OUTPUT_DIR,
            set_busy=self._set_busy,
        )
        self.sprite_tab.grid(row=0, column=0, sticky="nsew")

        self.concat_tab = VideoConcatTab(
            concat_parent,
            default_output_dir=DEFAULT_OUTPUT_DIR,
            set_busy=self._set_busy,
        )
        self.concat_tab.grid(row=0, column=0, sticky="nsew")

        self.timeline_tab = TimelineTab(
            timeline_parent,
            default_output_dir=DEFAULT_OUTPUT_DIR,
            set_busy=self._set_busy,
        )
        self.timeline_tab.grid(row=0, column=0, sticky="nsew")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.tabs.configure(state=state)


def run_app() -> None:
    ensure_directory(DEFAULT_OUTPUT_DIR)
    app = SpriteVideoMakerApp()
    app.mainloop()
