"""Perception for the arm-mounted camera: frames in, cube positions out. Pure numpy and OpenCV (lazy
import), no hardware, testable on synthetic images.

Frames are RGB uint8 HxWx3 everywhere (the order ``RealBackend.capture()`` returns and the quackd
adapter produces). Pixel coordinates are (u, v) = (column, row). Table coordinates are metres in the
robot base frame: x forward, y left. A cube's yaw is the angle of its faces about z, modulo 90,
wrapped to [-45, 45), the convention of ``caap.backend_sim`` and ``caap.kinematics``.

How a cube is found (the camera rides on the arm, so this only works at the LOOK pose, where the
frame looks like the stored empty-table frame):

1. blur both frames, take the per-pixel maximum of the absolute RGB difference, threshold it inside
   the spawn region of interest, clean it with a morphological open and close;
2. keep the largest blob between a minimum and a maximum area, take its centroid, its
   ``cv2.minAreaRect`` and (for saturated cubes) re-segment it by colour to drop a grey shadow fringe;
3. map the centroid pixel to the table with the homography from ``caap calib spots`` and turn the
   edge direction of the rectangle into a table yaw through that homography's local Jacobian.

Without a stored background an HSV saturation threshold finds a coloured cube instead (a fallback
for the calibration helpers; the robot backend only trusts the vision path when both the background
and the homography exist).

The bowl check subtracts a stored empty-bowl frame inside the bowl polygon at the CHECK pose: a cube
is a connected blob that covers a few percent of the polygon.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from caap.types import Detection

MAX_LOO_MM = 8.0
"""``calib spots`` refuses to save a homography whose worst leave-one-out error is above this."""
BLACK_MEAN = 8.0
"""A frame whose mean brightness is below this (of 255), with no bright pixels, is a black frame."""
BLACK_PEAK = 40.0


# ----------------------------------------------------------------------------------- image helpers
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


def median_frame(frames: Sequence[np.ndarray]) -> np.ndarray:
    """Per-pixel median of several frames: less sensor noise and flicker in a stored reference."""
    return np.median(np.stack([np.asarray(f, dtype=np.uint8) for f in frames]), axis=0).astype(np.uint8)


# ------------------------------------------------------------------------------------- parameters
@dataclass(frozen=True)
class DetectorParams:
    """Detector knobs. Fractions are of the image area or of its short side, so they hold at any
    resolution. Override any of them under ``detector:`` in config/camera.yaml."""

    blur: int = 5
    threshold: float = 28.0
    """Per-channel absolute difference (of 255) that counts as changed."""
    min_area_frac: float = 0.0015
    max_area_frac: float = 0.30
    open_frac: float = 0.004
    close_frac: float = 0.010
    colour_clean: bool = True
    hsv_sat_min: int = 90
    hsv_val_min: int = 60
    bowl_min_fraction: float = 0.02
    """The bowl check says "cube" when a connected change covers at least this much of the bowl polygon."""

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "DetectorParams":
        base = cls()
        if not data:
            return base
        values: dict[str, Any] = {}
        for name in cls.__dataclass_fields__:
            if name in data and data[name] is not None:
                values[name] = type(getattr(base, name))(data[name])
        return cls(**values)


# ----------------------------------------------------------------------------------------- regions
def default_roi(width: int, height: int, margin: float = 0.05) -> list[int]:
    """The whole frame less a margin, as [u0, v0, u1, v1]."""
    return [int(width * margin), int(height * margin), int(width * (1 - margin)), int(height * (1 - margin))]


def default_bowl_polygon(width: int, height: int, frac: float = 0.7) -> list[list[int]]:
    """A centred rectangle covering ``frac`` of each side, as four corner points."""
    u0, u1 = int(width * (1 - frac) / 2), int(width * (1 + frac) / 2)
    v0, v1 = int(height * (1 - frac) / 2), int(height * (1 + frac) / 2)
    return [[u0, v0], [u1, v0], [u1, v1], [u0, v1]]


def region_mask(shape: tuple[int, ...], region: Sequence[Any] | None) -> np.ndarray:
    """uint8 mask (255 inside) of a rectangle [u0, v0, u1, v1], a polygon [[u, v], ...] or None (all)."""
    import cv2

    height, width = shape[:2]
    mask = np.zeros((height, width), np.uint8)
    if region is None:
        mask[:] = 255
        return mask
    pts = np.asarray(region, dtype=float)
    if pts.ndim == 1 and pts.size == 4:
        u0, v0, u1, v1 = (int(round(v)) for v in pts)
        mask[max(v0, 0) : max(v1, 0), max(u0, 0) : max(u1, 0)] = 255
    elif pts.ndim == 2 and pts.shape[1] == 2 and len(pts) >= 3:
        cv2.fillPoly(mask, [np.round(pts).astype(np.int32)], 255)
    else:
        raise ValueError(f"a region is [u0, v0, u1, v1] or a polygon [[u, v], ...], got {region!r}")
    return mask


# -------------------------------------------------------------------------------------------- blobs
@dataclass(frozen=True)
class Blob:
    """A candidate cube in pixel coordinates."""

    u: float
    v: float
    area_px: float
    rect: tuple[tuple[float, float], tuple[float, float], float]
    """cv2.minAreaRect: ((cx, cy), (w, h), angle in degrees, image axes)."""
    solidity: float
    """Contour area over convex hull area (a square is 1.0)."""
    fill: float
    """Contour area over rectangle area (a square is 1.0)."""
    hull: tuple[tuple[float, float], ...] = ()
    """Convex hull of the blob in pixels. The yaw is measured on these points mapped to the table, so
    a camera that looks at the table at an angle (squares become parallelograms) is handled."""

    @property
    def quality(self) -> float:
        """0..1: how much the blob looks like a cube seen from above."""
        return float(max(0.0, min(1.0, 0.5 * self.solidity + 0.5 * min(1.0, self.fill))))


def _odd(n: int) -> int:
    return max(3, int(n) | 1)


def _clean(mask: np.ndarray, params: DetectorParams) -> np.ndarray:
    import cv2

    short = min(mask.shape[:2])
    k_open = _odd(round(params.open_frac * short))
    k_close = _odd(round(params.close_frac * short))
    opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_open, k_open)))
    return cv2.morphologyEx(opened, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_close, k_close)))


def _largest_blob(mask: np.ndarray, params: DetectorParams) -> Blob | None:
    import cv2

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    image_area = float(mask.shape[0] * mask.shape[1])
    best: tuple[float, Any] | None = None
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < params.min_area_frac * image_area or area > params.max_area_frac * image_area:
            continue
        if best is None or area > best[0]:
            best = (area, contour)
    if best is None:
        return None
    area, contour = best
    m = cv2.moments(contour)
    if m["m00"] <= 0:
        return None
    rect = cv2.minAreaRect(contour)
    hull_points = cv2.convexHull(contour)
    hull_area = float(cv2.contourArea(hull_points)) or area
    rect_area = float(rect[1][0] * rect[1][1]) or area
    return Blob(
        u=float(m["m10"] / m["m00"]),
        v=float(m["m01"] / m["m00"]),
        area_px=area,
        rect=((float(rect[0][0]), float(rect[0][1])), (float(rect[1][0]), float(rect[1][1])), float(rect[2])),
        solidity=min(1.0, area / hull_area),
        fill=min(1.0, area / rect_area),
        hull=tuple((float(p[0]), float(p[1])) for p in hull_points.reshape(-1, 2)),
    )


def _colour_clean(frame: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Drop a grey shadow fringe: a saturated cube keeps only pixels near its own hue."""
    import cv2

    hsv = cv2.cvtColor(np.ascontiguousarray(frame, dtype=np.uint8), cv2.COLOR_RGB2HSV)
    core = cv2.erode(mask, np.ones((5, 5), np.uint8))
    sel = core > 0
    if sel.sum() < 30:
        return mask
    hue, sat = hsv[..., 0][sel].astype(float), hsv[..., 1][sel].astype(float)
    sat_med = float(np.median(sat))
    if sat_med < 70.0:
        return mask  # a white or grey cube: there is no colour to follow
    angle = hue * (2.0 * math.pi / 180.0)
    hue_med = (math.atan2(float(np.sin(angle).mean()), float(np.cos(angle).mean())) * 180.0 / (2.0 * math.pi)) % 180.0
    d_hue = np.abs(hsv[..., 0].astype(float) - hue_med)
    d_hue = np.minimum(d_hue, 180.0 - d_hue)
    keep = (d_hue <= 18.0) & (hsv[..., 1] >= 0.4 * sat_med)
    refined = np.where(keep & (mask > 0), 255, 0).astype(np.uint8)
    return refined if refined.sum() >= 0.4 * mask.sum() else mask


def diff_mask(frame: np.ndarray, background: np.ndarray, params: DetectorParams) -> np.ndarray:
    """uint8 mask (255 = changed) of ``frame`` against the stored empty-table frame."""
    import cv2

    if frame.shape != background.shape:
        raise ValueError(
            f"the frame is {frame.shape[1]}x{frame.shape[0]} but the stored background is "
            f"{background.shape[1]}x{background.shape[0]}: run `caap calib bg` again"
        )
    k = _odd(params.blur)
    a = cv2.GaussianBlur(np.ascontiguousarray(frame, dtype=np.uint8), (k, k), 0).astype(np.int16)
    b = cv2.GaussianBlur(np.ascontiguousarray(background, dtype=np.uint8), (k, k), 0).astype(np.int16)
    changed = np.abs(a - b).max(axis=2) >= params.threshold
    return changed.astype(np.uint8) * 255


def detect_blob(
    frame: np.ndarray,
    background: np.ndarray,
    roi: Sequence[Any] | None = None,
    params: DetectorParams | None = None,
) -> Blob | None:
    """The largest changed blob inside the region of interest, or None."""
    params = params or DetectorParams()
    mask = diff_mask(frame, background, params) & region_mask(frame.shape, roi)
    mask = _clean(mask, params)
    blob = _largest_blob(mask, params)
    if blob is not None and params.colour_clean:
        cleaned = _colour_clean(frame, mask)
        if cleaned is not mask:
            again = _largest_blob(_clean(cleaned, params), params)
            if again is not None:
                blob = again
    return blob


def detect_blob_hsv(
    frame: np.ndarray, roi: Sequence[Any] | None = None, params: DetectorParams | None = None
) -> Blob | None:
    """Fallback with no stored background: the largest saturated, bright blob inside the region."""
    import cv2

    params = params or DetectorParams()
    hsv = cv2.cvtColor(np.ascontiguousarray(frame, dtype=np.uint8), cv2.COLOR_RGB2HSV)
    mask = ((hsv[..., 1] >= params.hsv_sat_min) & (hsv[..., 2] >= params.hsv_val_min)).astype(np.uint8) * 255
    return _largest_blob(_clean(mask & region_mask(frame.shape, roi), params), params)


# ------------------------------------------------------------------------------------------ geometry
def wrap90(angle_deg: float) -> float:
    """Wrap to [-45, 45): a cube looks the same every 90 degrees."""
    return (angle_deg + 45.0) % 90.0 - 45.0


def pixel_to_table(H: np.ndarray, u: float, v: float) -> tuple[float, float]:
    import cv2

    out = cv2.perspectiveTransform(np.array([[[u, v]]], dtype=np.float64), np.asarray(H, dtype=np.float64))
    return float(out[0, 0, 0]), float(out[0, 0, 1])


def table_to_pixel(H: np.ndarray, x: float, y: float) -> tuple[float, float]:
    return pixel_to_table(np.linalg.inv(np.asarray(H, dtype=np.float64)), x, y)


def table_yaw_deg(H: np.ndarray, blob: Blob) -> float:
    """The cube's yaw in the base frame. The blob's convex hull is mapped to the table and fitted with
    a minimum-area rectangle THERE, because a tilted camera turns a square into a parallelogram whose
    pixel edges are not at right angles and a pixel-space angle would be biased. The rectangle angle is
    measured from +x towards +y (counter-clockwise from above), modulo 90, wrapped to [-45, 45)."""
    import cv2

    if len(blob.hull) >= 3:
        pts = np.asarray(blob.hull, dtype=np.float64).reshape(-1, 1, 2)
        table = cv2.perspectiveTransform(pts, np.asarray(H, dtype=np.float64)).reshape(-1, 2)
        (_, _), (_, _), angle = cv2.minAreaRect((table * 1000.0).astype(np.float32))  # millimetres
        return wrap90(float(angle))
    angle = math.radians(blob.rect[2])  # no hull (a hand-made blob): carry one edge through the Jacobian
    step = 12.0
    x0, y0 = pixel_to_table(H, blob.u, blob.v)
    x1, y1 = pixel_to_table(H, blob.u + step * math.cos(angle), blob.v + step * math.sin(angle))
    return wrap90(math.degrees(math.atan2(y1 - y0, x1 - x0)))


def blob_detection(H: np.ndarray, blob: Blob) -> Detection:
    x, y = pixel_to_table(H, blob.u, blob.v)
    return Detection(
        x=round(x, 5),
        y=round(y, 5),
        yaw_deg=round(table_yaw_deg(H, blob), 2),
        conf=round(blob.quality, 2),
        u=round(blob.u, 2),
        v=round(blob.v, 2),
    )


MODELS = ("affine", "homography")
MIN_SPOTS = {"affine": 5, "homography": 6}
"""Spots needed per model: one more than the model needs, so that a leave-one-out fit still has a
spare point. (A homography has 8 parameters and a leave-one-out fit from 4 points has none: it turns
1 mm of noise into 15 mm of error, so it needs 6 or more spots to mean anything.)"""
MIN_TRIANGLE_MM2 = 300.0
"""Spots whose smallest triangle is thinner than this are nearly on a line and fit badly."""


@dataclass
class MapFit:
    """A pixel -> table map with its leave-one-out error. ``H`` is always 3x3 (an affine map has the
    last row 0 0 1), so it is stored under ``homography`` in config/camera.yaml either way."""

    H: np.ndarray
    model: str
    in_sample_mm: list[float]
    loo_mm: list[float]
    hull_frac: float
    """Area of the convex hull of the pixels over the image area (0 when the size is unknown)."""
    min_triangle_mm2: float
    triangle: tuple[int, int, int] = (0, 1, 2)
    """The three spots that make that smallest triangle (zero-based)."""

    @property
    def loo_max_mm(self) -> float:
        return max(self.loo_mm)

    @property
    def loo_mean_mm(self) -> float:
        return sum(self.loo_mm) / len(self.loo_mm)

    @property
    def worst(self) -> int:
        """Index of the spot with the largest leave-one-out error."""
        return int(np.argmax(self.loo_mm))

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "spots": len(self.loo_mm),
            "loo_mean_mm": round(self.loo_mean_mm, 2),
            "loo_max_mm": round(self.loo_max_mm, 2),
            "in_sample_max_mm": round(max(self.in_sample_mm), 2),
        }


HomographyFit = MapFit  # the name the first version used


def _fit_matrix(src: np.ndarray, dst: np.ndarray, model: str) -> np.ndarray | None:
    """3x3 matrix mapping src pixels to dst table points, or None when the points do not define one."""
    import cv2

    if model == "affine":
        design = np.hstack([src, np.ones((len(src), 1))])
        sol, _, rank, _ = np.linalg.lstsq(design, dst, rcond=None)
        if rank < 3:
            return None
        H = np.array([[sol[0, 0], sol[1, 0], sol[2, 0]], [sol[0, 1], sol[1, 1], sol[2, 1]], [0.0, 0.0, 1.0]])
    else:
        H, _ = cv2.findHomography(src.astype(np.float64), dst.astype(np.float64), 0)
    if H is None or not np.all(np.isfinite(H)) or abs(np.linalg.det(H)) < 1e-18:
        return None
    return H


def fit_map(
    pixels: Sequence[Sequence[float]],
    table_xy: Sequence[Sequence[float]],
    model: str = "affine",
    image_size: tuple[int, int] | None = None,
) -> MapFit:
    """Least-squares pixel -> table map and its leave-one-out error in millimetres.

    ``affine`` (6 parameters, the default) suits a camera that looks nearly straight down at the table
    from the LOOK pose; ``homography`` (cv2.findHomography, 8 parameters) allows for a tilted camera
    but needs more spots. The leave-one-out error of a spot is the distance between its measured
    table position and the position predicted by the map fitted to all the OTHER spots, so it
    measures prediction and not just fit."""
    import cv2

    if model not in MODELS:
        raise ValueError(f"model must be one of {MODELS}, got {model!r}")
    src = np.asarray(pixels, dtype=np.float64).reshape(-1, 2)
    dst = np.asarray(table_xy, dtype=np.float64).reshape(-1, 2)
    n = len(src)
    if n != len(dst):
        raise ValueError("pixels and table positions must pair up")
    if n < MIN_SPOTS[model]:
        raise ValueError(f"the {model} map needs at least {MIN_SPOTS[model]} spots, got {n}")
    H = _fit_matrix(src, dst, model)
    if H is None:
        raise ValueError("the spots do not define a map (are they on one line?)")

    def predict(Hm: np.ndarray, pts: np.ndarray) -> np.ndarray:
        return cv2.perspectiveTransform(pts.reshape(-1, 1, 2), Hm).reshape(-1, 2)

    in_sample = (np.linalg.norm(predict(H, src) - dst, axis=1) * 1000.0).tolist()
    loo: list[float] = []
    for i in range(n):
        keep = [j for j in range(n) if j != i]
        Hi = _fit_matrix(src[keep], dst[keep], model)
        if Hi is None:
            raise ValueError(f"the spots without spot {i + 1} do not define a map (are they on one line?)")
        loo.append(float(np.linalg.norm(predict(Hi, src[i : i + 1])[0] - dst[i]) * 1000.0))
    hull = float(cv2.contourArea(cv2.convexHull(src.astype(np.float32))))
    frac = hull / float(image_size[0] * image_size[1]) if image_size else 0.0
    smallest, triple = float("inf"), (0, 1, 2)
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                a, b, c = dst[i], dst[j], dst[k]
                area = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2.0 * 1e6
                if area < smallest:
                    smallest, triple = area, (i, j, k)
    return MapFit(
        H=H,
        model=model,
        in_sample_mm=in_sample,
        loo_mm=loo,
        hull_frac=frac,
        min_triangle_mm2=smallest,
        triangle=triple,
    )


def fit_homography(
    pixels: Sequence[Sequence[float]],
    table_xy: Sequence[Sequence[float]],
    image_size: tuple[int, int] | None = None,
) -> MapFit:
    """The full projective fit (needs 6 spots). ``fit_map`` with the default model is the affine one."""
    return fit_map(pixels, table_xy, "homography", image_size)


# ------------------------------------------------------------------------------------------ bowl check
def bowl_changed_fraction(
    frame: np.ndarray, empty: np.ndarray, polygon: Sequence[Any], params: DetectorParams | None = None
) -> float:
    """Fraction of the bowl polygon covered by the largest connected change against the empty bowl."""
    import cv2

    params = params or DetectorParams()
    region = region_mask(frame.shape, polygon)
    area = float((region > 0).sum())
    if area <= 0:
        return 0.0
    mask = _clean(diff_mask(frame, empty, params) & region, params)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 1:
        return 0.0
    return float(stats[1:, cv2.CC_STAT_AREA].max()) / area


def cube_in_bowl(
    frame: np.ndarray, empty: np.ndarray, polygon: Sequence[Any], params: DetectorParams | None = None
) -> bool:
    params = params or DetectorParams()
    return bowl_changed_fraction(frame, empty, polygon, params) >= params.bowl_min_fraction


# ----------------------------------------------------------------------------- the calibrated detector
def _matrix(value: Any) -> np.ndarray | None:
    try:
        arr = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError):
        return None
    return arr if arr.shape == (3, 3) and np.all(np.isfinite(arr)) else None


@dataclass
class Perception:
    """The detector as ``config/camera.yaml`` configures it. Cheap to build; images load on first use.

    ``missing()`` names the calibration steps that are not done yet; the robot backend uses the
    vision path only when it is empty."""

    cfg: Mapping[str, Any]
    base_dir: Path
    params: DetectorParams = field(init=False)
    H: np.ndarray | None = field(init=False)
    _images: dict[str, np.ndarray | None] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self.base_dir = Path(self.base_dir)
        self.params = DetectorParams.from_mapping(self.cfg.get("detector"))
        fraction = self.cfg.get("bowl_min_fraction")  # saved by `caap calib bg`
        if fraction is not None:
            self.params = replace(self.params, bowl_min_fraction=float(fraction))
        self.H = _matrix(self.cfg.get("homography"))

    # ---- calibration state ---------------------------------------------------------------------
    def _path(self, key: str) -> Path | None:
        value = self.cfg.get(key)
        if not value:
            return None
        path = Path(str(value))
        return path if path.is_absolute() else self.base_dir / path

    def _image(self, key: str) -> np.ndarray | None:
        if key not in self._images:
            path = self._path(key)
            try:
                self._images[key] = load_image(path) if path is not None else None
            except (FileNotFoundError, OSError):
                self._images[key] = None
        return self._images[key]

    @property
    def has_background(self) -> bool:
        return self._image("background") is not None

    @property
    def has_homography(self) -> bool:
        return self.H is not None

    @property
    def has_bowl(self) -> bool:
        return self._image("bowl_background") is not None and bool(self.cfg.get("bowl_roi"))

    def missing(self) -> list[str]:
        """The vision steps still to do: ``calib bg`` (the empty-table frame), ``calib spots`` (the
        homography)."""
        todo = []
        if not self.has_background:
            todo.append("calib bg")
        if not self.has_homography:
            todo.append("calib spots")
        return todo

    def residual_text(self) -> str:
        cal = self.cfg.get("calibration") or {}
        model = str(cal.get("model") or "homography")
        if cal.get("loo_max_mm") is None:
            return model
        return f"{model}, leave-one-out max {float(cal['loo_max_mm']):.1f} mm over {int(cal.get('spots', 0))} spots"

    # ---- detection -----------------------------------------------------------------------------
    def find_blob(self, frame: np.ndarray) -> Blob | None:
        """The cube's pixel blob: background subtraction, or HSV when there is no background."""
        roi = self.cfg.get("roi")
        background = self._image("background")
        if background is None:
            return detect_blob_hsv(frame, roi, self.params)
        return detect_blob(frame, background, roi, self.params)

    def detect(self, frame: np.ndarray) -> Detection | None:
        """The cube in the base frame (metres), or None. Needs the homography."""
        if self.H is None:
            raise RuntimeError("no homography: run `caap calib spots`")
        blob = self.find_blob(frame)
        return None if blob is None else blob_detection(self.H, blob)

    def bowl_fraction(self, frame: np.ndarray) -> float | None:
        if not self.has_bowl:
            return None
        return bowl_changed_fraction(frame, self._image("bowl_background"), self.cfg["bowl_roi"], self.params)  # type: ignore[arg-type]

    def cube_in_bowl(self, frame: np.ndarray) -> bool | None:
        """True or False by the diff against the empty bowl, or None when it was never stored."""
        fraction = self.bowl_fraction(frame)
        return None if fraction is None else fraction >= self.params.bowl_min_fraction


# ------------------------------------------------------------------------------------------ annotation
def _region_points(region: Sequence[Any]) -> np.ndarray:
    pts = np.asarray(region, dtype=float)
    if pts.ndim == 1 and pts.size == 4:
        u0, v0, u1, v1 = (int(round(v)) for v in pts)
        pts = np.array([[u0, v0], [u1, v0], [u1, v1], [u0, v1]], dtype=float)
    return np.round(pts).astype(np.int32).reshape(-1, 1, 2)


def annotate_frame(
    frame: np.ndarray,
    *,
    roi: Sequence[Any] | None = None,
    polygon: Sequence[Any] | None = None,
    blob: Blob | None = None,
    changed: np.ndarray | None = None,
    markers: Sequence[tuple[float, float, str]] = (),
    lines: Sequence[str] = (),
) -> np.ndarray:
    """A copy of an RGB frame with what the detector sees drawn on it: the spawn region of interest
    (yellow), the bowl polygon (cyan), changed pixels (red tint), the detected cube (a green rotated
    rectangle and a red cross), markers (magenta) and text lines on a dark strip at the top."""
    import cv2

    img = np.ascontiguousarray(frame, dtype=np.uint8).copy()
    height, width = img.shape[:2]
    scale = max(0.5, min(width, height) / 480.0 * 0.6)
    thick = max(1, int(round(scale * 2)))
    if changed is not None:
        tint = img.copy()
        tint[changed > 0] = (255, 40, 40)
        img = cv2.addWeighted(tint, 0.5, img, 0.5, 0)
    if roi is not None:
        cv2.polylines(img, [_region_points(roi)], True, (255, 220, 0), thick, cv2.LINE_AA)
    if polygon is not None:
        cv2.polylines(img, [_region_points(polygon)], True, (0, 220, 255), thick, cv2.LINE_AA)
    if blob is not None:
        box = np.round(cv2.boxPoints(blob.rect)).astype(np.int32).reshape(-1, 1, 2)
        cv2.polylines(img, [box], True, (0, 255, 0), thick, cv2.LINE_AA)
        cv2.drawMarker(img, (int(round(blob.u)), int(round(blob.v))), (255, 0, 0), cv2.MARKER_CROSS, int(24 * scale) + 8, thick)
    for u, v, label in markers:
        cv2.drawMarker(img, (int(round(u)), int(round(v))), (255, 0, 255), cv2.MARKER_DIAMOND, int(24 * scale) + 8, thick)
        cv2.putText(img, label, (int(u) + 12, int(v) - 8), cv2.FONT_HERSHEY_SIMPLEX, scale * 0.8, (255, 0, 255), thick, cv2.LINE_AA)
    y = 6
    for text in lines:
        (tw, th), baseline = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
        cv2.rectangle(img, (0, y), (min(width, tw + 16), y + th + baseline + 6), (0, 0, 0), -1)
        cv2.putText(img, text, (8, y + th + 2), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), thick, cv2.LINE_AA)
        y += th + baseline + 8
    return img


def bowl_changed_mask(
    frame: np.ndarray, empty: np.ndarray, polygon: Sequence[Any], params: DetectorParams | None = None
) -> np.ndarray:
    """The cleaned changed-pixel mask inside the bowl polygon (what ``bowl_changed_fraction`` counts)."""
    params = params or DetectorParams()
    return _clean(diff_mask(frame, empty, params) & region_mask(frame.shape, polygon), params)


def annotate_look(
    frame: np.ndarray,
    per: "Perception",
    *,
    mode_text: str = "",
    why: str = "",
    fixed_xy: tuple[float, float] | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """What the cube detector sees at the LOOK pose: the region of interest, the blob it finds (when an
    empty-table frame exists) and, with a map, the cube's table position; the taught fixed spot too."""
    lines = [f"LOOK   detector: {mode_text}" if mode_text else "LOOK"]
    if why:
        lines.append(why)
    blob = detection = None
    info: dict[str, Any] = {"blob": False}
    if per.has_background:
        try:
            blob = per.find_blob(frame)
        except ValueError as exc:
            lines.append(str(exc))
        if blob is None and len(lines) < 4:
            lines.append("no cube found in the region of interest")
        elif blob is not None:
            info.update(blob=True, u=round(blob.u, 1), v=round(blob.v, 1), area_px=round(blob.area_px), quality=round(blob.quality, 2))
            if per.H is not None:
                detection = blob_detection(per.H, blob)
                info.update(x=detection.x, y=detection.y, yaw_deg=detection.yaw_deg, conf=detection.conf)
                lines.append(
                    f"cube x={detection.x:.3f} y={detection.y:.3f} m  yaw={detection.yaw_deg:.0f}  conf={detection.conf:.2f}"
                    f"  (pixel {blob.u:.0f}, {blob.v:.0f}; {blob.area_px:.0f} px)"
                )
            else:
                lines.append(f"cube at pixel ({blob.u:.0f}, {blob.v:.0f}), {blob.area_px:.0f} px (no map yet: run caap calib spots)")
    else:
        lines.append("no empty-table frame: run caap calib bg (the detector cannot run)")
    markers: list[tuple[float, float, str]] = []
    if per.H is not None and fixed_xy is not None:
        u, v = table_to_pixel(per.H, fixed_xy[0], fixed_xy[1])
        markers.append((u, v, "fixed spot"))
        info["fixed_spot_px"] = [round(u, 1), round(v, 1)]
    image = annotate_frame(frame, roi=per.cfg.get("roi"), blob=blob, markers=markers, lines=lines)
    info["lines"] = lines
    return image, info


def annotate_check(frame: np.ndarray, per: "Perception") -> tuple[np.ndarray, dict[str, Any]]:
    """What the bowl check sees at the CHECK pose: the bowl polygon, the pixels that changed against
    the empty bowl (red) and the verdict."""
    lines = ["CHECK"]
    polygon = per.cfg.get("bowl_roi")
    changed = None
    info: dict[str, Any] = {"calibrated": per.has_bowl}
    if per.has_bowl:
        try:
            empty = per._image("bowl_background")
            changed = bowl_changed_mask(frame, empty, polygon, per.params)  # type: ignore[arg-type]
            fraction = bowl_changed_fraction(frame, empty, polygon, per.params)  # type: ignore[arg-type]
            verdict = fraction >= per.params.bowl_min_fraction
            info.update(fraction=round(fraction, 4), threshold=per.params.bowl_min_fraction, cube_in_bowl=bool(verdict))
            lines.append(
                f"bowl: {fraction * 100:.1f}% of the bowl region changed (cube if {per.params.bowl_min_fraction * 100:.1f}% or more): "
                + ("CUBE IN BOWL" if verdict else "empty")
            )
        except ValueError as exc:
            lines.append(str(exc))
    else:
        lines.append("no empty-bowl frame: run caap calib bg (the bowl check is inferred from the grip history)")
    image = annotate_frame(frame, polygon=polygon, changed=changed, lines=lines)
    info["lines"] = lines
    return image, info
