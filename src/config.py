"""Uygulama yapılandırma sabitleri."""

from __future__ import annotations

# Varsayılan tek hücre (kaynak frame) boyutu.
DEFAULT_FRAME_WIDTH = 1536
DEFAULT_FRAME_HEIGHT = 1024

DEFAULT_COLUMNS = 7
DEFAULT_ROWS = 7
DEFAULT_FPS = 25

# Beklenen / gerçek hücre oranı farkı eşiği (%).
ASPECT_RATIO_TOLERANCE = 0.01

# Validation toleransları.
FPS_TOLERANCE = 0.1
DURATION_TOLERANCE = 0.1

# Beyaz grid çizgisi tespiti (hibrit crop).
GRID_LINE_WHITE_MIN = 200
GRID_LINE_MIN_FRACTION = 0.35
GRID_LINE_MAX_COLOR_DELTA = 40

# Crop modları: auto | grid_lines | equal
SPLIT_MODE_AUTO = "auto"
SPLIT_MODE_GRID_LINES = "grid_lines"
SPLIT_MODE_EQUAL = "equal"
DEFAULT_SPLIT_MODE = SPLIT_MODE_AUTO
