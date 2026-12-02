"""Perception for the arm-mounted camera: frames in, cube positions out. Pure numpy and OpenCV (lazy
import), no hardware, testable on synthetic images.

Frames are RGB uint8 HxWx3 everywhere (the order ``RealBackend.capture()`` returns and the quackd
adapter produces). Pixel coordinates are (u, v) = (column, row). Table coordinates are metres in the
robot base frame: x forward, y left.

This first part holds the image helpers ``robot look`` needs. The detector, the affine pixel -> table
map and the bowl check follow in the same module.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

BLACK_MEAN = 8.0
"""A frame whose mean brightness is below this (of 255), with no bright pixels, is a black frame."""
BLACK_PEAK = 40.0


@dataclass(frozen=True)
class FrameStats:
    width: int
    height: int
    mean: float
    std: float
    peak: float
    """99th percentile brightness."""
    black: bool


def frame_stats(frame: np.ndarray) -> FrameStats:
    """Size and brightness of an RGB frame, so an operator can tell a black frame from a real one."""
    arr = np.asarray(frame)
    if arr.ndim < 2:
        raise ValueError(f"expected an image, got shape {arr.shape}")
    gray = arr.mean(axis=2) if arr.ndim == 3 else arr.astype(float)
    mean = float(gray.mean())
    peak = float(np.percentile(gray, 99))
    return FrameStats(
        width=int(arr.shape[1]),
        height=int(arr.shape[0]),
        mean=round(mean, 2),
        std=round(float(gray.std()), 2),
        peak=round(peak, 2),
        black=mean < BLACK_MEAN and peak < BLACK_PEAK,
    )


def is_black_frame(frame: np.ndarray) -> bool:
    return frame_stats(frame).black


def save_image(path: str | Path, frame: np.ndarray, *, quality: int = 92) -> Path:
    """Write an RGB frame as JPEG or PNG (by the file suffix). The folder is created."""
    import cv2  # lazy: the sim and the web extras never need it

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    bgr = cv2.cvtColor(np.ascontiguousarray(frame, dtype=np.uint8), cv2.COLOR_RGB2BGR)
    params: list[Any] = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)] if out.suffix.lower() in (".jpg", ".jpeg") else []
    if not cv2.imwrite(str(out), bgr, params):
        raise OSError(f"could not write the image {out}")
    return out


def load_image(path: str | Path) -> np.ndarray:
    """Read an image file as an RGB uint8 array."""
    import cv2

    bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if bgr is None:
        raise FileNotFoundError(f"cannot read the image {path}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
