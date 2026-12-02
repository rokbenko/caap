"""Perception on synthetic frames: a flat table with a static gripper, a coloured square cube drawn at
a known table pose through a known homography. No camera, no hardware."""

from __future__ import annotations

import math

import cv2
import numpy as np
import pytest

from caap import perception as P

W, H = 640, 480
CUBE_M = 0.03
TABLE_RGB = (200, 190, 170)
RED = (215, 45, 40)

# a known pixel -> table homography: image up = +x (forward), image left = +y (left), mild perspective
_PIX = np.array([[100, 100], [540, 100], [580, 420], [60, 420]], np.float32)
_TAB = np.array([[0.27, 0.12], [0.27, -0.12], [0.13, -0.14], [0.13, 0.14]], np.float32)
H_TRUE = cv2.getPerspectiveTransform(_PIX, _TAB).astype(np.float64)
H_INV = np.linalg.inv(H_TRUE)


def table_to_px(x: float, y: float) -> tuple[float, float]:
    return P.pixel_to_table(H_INV, x, y)


class Scene:
    """Renders RGB frames. ``background`` has the table and the gripper; ``frame`` adds a cube."""

    def __init__(self, seed: int = 0, noise: float = 2.0) -> None:
        self.rng = np.random.default_rng(seed)
        self.noise = noise
        base = np.zeros((H, W, 3), np.float32)
        base[:] = TABLE_RGB
        gradient = np.linspace(-12, 12, W, dtype=np.float32)[None, :, None]
        base += gradient
        base[400:480, 250:390] = (35, 35, 40)  # the gripper jaws: static in every frame
        self.base = base

    def _finish(self, img: np.ndarray) -> np.ndarray:
        noisy = img + self.rng.normal(0.0, self.noise, img.shape)
        return np.clip(noisy, 0, 255).astype(np.uint8)

    def background(self) -> np.ndarray:
        return self._finish(self.base.copy())

    def frame(
        self,
        cubes: list[tuple[float, float, float]] | tuple[float, float, float] | None = None,
        *,
        colour: tuple[int, int, int] = RED,
        shadow: bool = False,
        size_m: float = CUBE_M,
        extra_light: float = 0.0,
    ) -> np.ndarray:
        img = self.base.copy() + extra_light
        if cubes is not None and isinstance(cubes, tuple):
            cubes = [cubes]
        for (x, y, yaw) in cubes or []:
            half = size_m / 2.0
            corners = []
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                a = math.radians(yaw)
                cx = x + sx * half * math.cos(a) - sy * half * math.sin(a)
                cy = y + sx * half * math.sin(a) + sy * half * math.cos(a)
                corners.append(table_to_px(cx, cy))
            poly = np.round(np.array(corners)).astype(np.int32)
            if shadow:  # a darker copy of the table colour, shifted to the lower right
                cv2.fillConvexPoly(img, poly + np.array([14, 10], np.int32), tuple(float(c) * 0.62 for c in TABLE_RGB))
            cv2.fillConvexPoly(img, poly, tuple(float(c) for c in colour))
        return self._finish(img)


def make_perception(tmp_path, scene: Scene, **cfg_extra) -> P.Perception:
    P.save_image(tmp_path / "bg.png", scene.background())
    cfg = {"homography": H_TRUE.tolist(), "background": "bg.png", "roi": [60, 60, 580, 400], **cfg_extra}
    return P.Perception(cfg, tmp_path)


# ------------------------------------------------------------------------------------------ detector
@pytest.mark.parametrize(
    "x,y,yaw",
    [(0.20, 0.00, 0.0), (0.17, 0.06, 20.0), (0.24, -0.07, -33.0), (0.15, -0.09, 44.0), (0.22, 0.09, 10.0)],
)
def test_detects_the_cube_position_and_yaw(tmp_path, x, y, yaw):
    scene = Scene(seed=1)
    perception = make_perception(tmp_path, scene)
    det = perception.detect(scene.frame((x, y, yaw)))
    assert det is not None
    assert math.hypot(det.x - x, det.y - y) < 0.003, (det.x, det.y)
    delta = (det.yaw_deg - yaw + 45.0) % 90.0 - 45.0
    assert abs(delta) < 3.0, (det.yaw_deg, yaw)
    assert 0.8 <= det.conf <= 1.0 and det.u is not None and det.v is not None
    assert -45.0 <= det.yaw_deg < 45.0


def test_a_cube_turned_by_90_degrees_is_the_same_cube(tmp_path):
    scene = Scene(seed=2)
    perception = make_perception(tmp_path, scene)
    a = perception.detect(scene.frame((0.2, 0.02, 15.0)))
    b = perception.detect(scene.frame((0.2, 0.02, 105.0)))
    assert abs(((a.yaw_deg - b.yaw_deg) + 45.0) % 90.0 - 45.0) < 3.0


def test_no_cube_means_none(tmp_path):
    scene = Scene(seed=3)
    perception = make_perception(tmp_path, scene)
    assert perception.detect(scene.frame(None)) is None


def test_the_largest_blob_wins_and_the_roi_limits_the_search(tmp_path):
    scene = Scene(seed=4)
    perception = make_perception(tmp_path, scene)
    big, small = (0.20, 0.03, 0.0), (0.16, -0.06, 0.0)
    frame = scene.frame([big])
    cv2.circle(frame, (int(table_to_px(*small[:2])[0]), int(table_to_px(*small[:2])[1])), 12, RED, -1)  # a distractor
    det = perception.detect(frame)
    assert math.hypot(det.x - big[0], det.y - big[1]) < 0.003
    # a cube outside the region of interest is not seen
    outside = scene.frame((0.20, 0.03, 0.0))
    narrow = P.Perception({**perception.cfg, "roi": [0, 0, 120, 120]}, tmp_path)
    assert narrow.detect(outside) is None
    # a large change at the gripper (it is in the background too) never counts when it is unchanged
    assert perception.detect(scene.frame(None)) is None


def test_a_grey_shadow_next_to_the_cube_does_not_pull_the_centroid(tmp_path):
    scene = Scene(seed=5)
    x, y, yaw = 0.20, 0.02, 0.0
    with_clean = make_perception(tmp_path, scene)
    without = P.Perception({**with_clean.cfg, "detector": {"colour_clean": False}}, tmp_path)
    frame = scene.frame((x, y, yaw), shadow=True)
    clean = with_clean.detect(frame)
    raw = without.detect(frame)
    assert math.hypot(clean.x - x, clean.y - y) < 0.004
    assert math.hypot(raw.x - x, raw.y - y) > math.hypot(clean.x - x, clean.y - y), "the colour step helps"


def test_global_brightness_drift_is_ignored(tmp_path):
    scene = Scene(seed=6)
    perception = make_perception(tmp_path, scene)
    assert perception.detect(scene.frame(None, extra_light=12.0)) is None
    det = perception.detect(scene.frame((0.2, 0.0, 0.0), extra_light=12.0))
    assert det is not None and math.hypot(det.x - 0.2, det.y) < 0.004


def test_hsv_fallback_finds_a_coloured_cube_without_a_background(tmp_path):
    scene = Scene(seed=7)
    perception = P.Perception({"homography": H_TRUE.tolist(), "roi": [60, 60, 580, 400]}, tmp_path)
    assert not perception.has_background
    blob = perception.find_blob(scene.frame((0.2, 0.04, 12.0)))
    u, v = table_to_px(0.2, 0.04)
    assert blob is not None and math.hypot(blob.u - u, blob.v - v) < 2.0
    assert perception.find_blob(scene.frame(None)) is None
    # and a grey gripper is not a cube: the HSV fallback ignores low saturation
    assert P.detect_blob_hsv(scene.frame(None), None) is None


def test_a_frame_of_another_size_than_the_background_is_refused(tmp_path):
    scene = Scene(seed=8)
    perception = make_perception(tmp_path, scene)
    with pytest.raises(ValueError, match="calib bg"):
        perception.detect(np.zeros((240, 320, 3), np.uint8))


def test_detector_params_come_from_camera_yaml(tmp_path):
    scene = Scene(seed=9)
    perception = make_perception(tmp_path, scene, detector={"threshold": 90, "bowl_min_fraction": 0.1})
    assert perception.params.threshold == 90.0 and perception.params.bowl_min_fraction == 0.1
    assert P.DetectorParams.from_mapping(None) == P.DetectorParams()


def test_the_detection_needs_a_homography(tmp_path):
    scene = Scene(seed=10)
    P.save_image(tmp_path / "bg.png", scene.background())
    perception = P.Perception({"background": "bg.png"}, tmp_path)
    assert perception.missing() == ["calib spots"]
    with pytest.raises(RuntimeError, match="calib spots"):
        perception.detect(scene.frame((0.2, 0.0, 0.0)))


# ---------------------------------------------------------------------------------------- the fit
PENTAGON = [(0.15, 0.0), (0.18, 0.09), (0.24, 0.06), (0.24, -0.06), (0.18, -0.09)]
CORNERS_AND_CENTRE = [(0.16, 0.08), (0.16, -0.08), (0.24, -0.07), (0.24, 0.07), (0.20, 0.0)]


def _spots(pts=PENTAGON, noise_mm: float = 1.0, seed: int = 0):
    rng = np.random.default_rng(seed)
    pixels = [table_to_px(x, y) for x, y in pts]
    pixels = [(u + rng.normal(0, 0.4), v + rng.normal(0, 0.4)) for u, v in pixels]
    measured = [(x + rng.normal(0, noise_mm / 1000.0), y + rng.normal(0, noise_mm / 1000.0)) for x, y in pts]
    return pixels, measured


def test_fit_map_recovers_the_map_and_reports_leave_one_out():
    pixels, measured = _spots()
    fit = P.fit_map(pixels, measured, image_size=(W, H))
    assert fit.model == "affine" and len(fit.loo_mm) == 5
    assert fit.loo_max_mm < P.MAX_LOO_MM and fit.loo_mean_mm < 5.0
    assert all(e < 3.0 for e in fit.in_sample_mm)
    assert fit.hull_frac > 0.05 and fit.min_triangle_mm2 > P.MIN_TRIANGLE_MM2
    assert fit.H.shape == (3, 3) and list(fit.H[2]) == [0.0, 0.0, 1.0], "an affine map is a homography too"
    x, y = P.pixel_to_table(fit.H, *table_to_px(0.2, 0.03))
    assert math.hypot(x - 0.2, y - 0.03) < 0.004
    u, v = P.table_to_pixel(fit.H, x, y)
    assert math.hypot(u - table_to_px(0.2, 0.03)[0], v - table_to_px(0.2, 0.03)[1]) < 1e-6
    d = fit.to_dict()
    assert d["spots"] == 5 and d["model"] == "affine" and d["loo_max_mm"] == round(fit.loo_max_mm, 2)


def test_noise_free_spots_give_a_zero_error_fit():
    pixels = [table_to_px(x, y) for x, y in PENTAGON]
    fit = P.fit_map(pixels, PENTAGON, image_size=(W, H))
    assert max(fit.loo_mm) < 3.0 and max(fit.in_sample_mm) < 3.0  # the synthetic map is nearly affine


def test_one_bad_spot_shows_up_in_the_leave_one_out_error():
    pixels, measured = _spots()
    measured[2] = (measured[2][0] + 0.025, measured[2][1] - 0.02)  # the operator's jaws were 3 cm off
    fit = P.fit_map(pixels, measured, image_size=(W, H))
    assert fit.loo_max_mm > P.MAX_LOO_MM, "refuse to save"
    assert fit.worst == 2


def test_spots_that_are_nearly_on_a_line_are_flagged():
    pixels, measured = _spots(CORNERS_AND_CENTRE)
    fit = P.fit_map(pixels, measured, image_size=(W, H))
    assert fit.min_triangle_mm2 < P.MIN_TRIANGLE_MM2
    assert set(fit.triangle) <= {0, 1, 2, 3, 4} and len(set(fit.triangle)) == 3


def test_a_full_homography_needs_six_spots_and_says_so():
    pixels, measured = _spots()
    with pytest.raises(ValueError, match="homography map needs at least 6"):
        P.fit_homography(pixels, measured)
    pts = PENTAGON + [(0.20, 0.0), (0.21, 0.04), (0.17, -0.03)]
    px, ms = _spots(pts, noise_mm=0.3)
    fit = P.fit_homography(px, ms, (W, H))
    assert fit.model == "homography" and len(fit.loo_mm) == 8 and fit.loo_max_mm < 8.0


def test_a_four_point_homography_would_amplify_one_millimetre_of_noise():
    """Why the default is affine: with 5 spots a leave-one-out homography has no spare point."""
    pixels, measured = _spots(CORNERS_AND_CENTRE, noise_mm=1.0, seed=3)
    affine = P.fit_map(pixels, measured, "affine", (W, H))
    four_point = []
    import cv2

    src, dst = np.asarray(pixels), np.asarray(measured)
    for i in range(5):
        keep = [j for j in range(5) if j != i]
        Hm, _ = cv2.findHomography(src[keep], dst[keep], 0)
        pred = cv2.perspectiveTransform(src[i : i + 1].reshape(1, 1, 2), Hm).reshape(2)
        four_point.append(float(np.linalg.norm(pred - dst[i]) * 1000))
    assert max(four_point) > 3 * affine.loo_max_mm


def test_fit_needs_enough_spots_and_a_real_spread():
    pixels, measured = _spots()
    with pytest.raises(ValueError, match="at least 5"):
        P.fit_map(pixels[:4], measured[:4])
    line = [(100 + 40 * i, 200) for i in range(5)]
    with pytest.raises(ValueError):
        P.fit_map(line, [(0.2 + 0.01 * i, 0.0) for i in range(5)])
    with pytest.raises(ValueError, match="pair up"):
        P.fit_map(pixels, measured[:4])
    with pytest.raises(ValueError, match="model must be"):
        P.fit_map(pixels, measured, "similarity")


def test_wrap90():
    assert P.wrap90(0) == 0 and P.wrap90(45) == -45 and P.wrap90(-45) == -45
    assert P.wrap90(50) == -40 and P.wrap90(135) == -45 and P.wrap90(-100) == -10


# ------------------------------------------------------------------------------------- the bowl
BOWL = [[200, 150], [440, 150], [440, 330], [200, 330]]


def test_bowl_check_sees_a_cube_in_the_bowl_and_nothing_else(tmp_path):
    scene = Scene(seed=11)
    empty = scene.background()
    params = P.DetectorParams()
    in_bowl = scene.frame(None)
    cv2.rectangle(in_bowl, (300, 220), (350, 270), RED, -1)  # 50x50 px of 240x180 polygon = 5.8%
    outside = scene.frame(None)
    cv2.rectangle(outside, (480, 220), (530, 270), RED, -1)  # a cube on the table, not in the bowl
    assert P.cube_in_bowl(in_bowl, empty, BOWL, params) is True
    assert P.cube_in_bowl(scene.frame(None), empty, BOWL, params) is False
    assert P.cube_in_bowl(outside, empty, BOWL, params) is False
    assert 0.04 < P.bowl_changed_fraction(in_bowl, empty, BOWL, params) < 0.09
    brighter = scene.frame(None, extra_light=15.0)
    assert P.cube_in_bowl(brighter, empty, BOWL, params) is False, "a lighting change is not a cube"


def test_bowl_check_through_the_perception_object(tmp_path):
    scene = Scene(seed=12)
    P.save_image(tmp_path / "bowl.png", scene.background())
    cfg = {"bowl_background": "bowl.png", "bowl_roi": BOWL}
    perception = P.Perception(cfg, tmp_path)
    assert perception.has_bowl
    frame = scene.frame(None)
    cv2.rectangle(frame, (300, 220), (350, 270), RED, -1)
    assert perception.cube_in_bowl(frame) is True
    assert perception.cube_in_bowl(scene.frame(None)) is False
    assert P.Perception({}, tmp_path).cube_in_bowl(frame) is None, "no empty-bowl reference stored"
    assert P.Perception({"bowl_background": "missing.png", "bowl_roi": BOWL}, tmp_path).cube_in_bowl(frame) is None


# ------------------------------------------------------------------------------------- regions
def test_regions():
    rect = P.region_mask((100, 200, 3), [10, 20, 60, 70])
    assert rect.shape == (100, 200) and rect[30, 30] == 255 and rect[5, 5] == 0 and rect[30, 100] == 0
    poly = P.region_mask((100, 200, 3), [[10, 10], [90, 10], [90, 80]])
    assert poly[20, 60] == 255 and poly[75, 15] == 0
    assert P.region_mask((10, 10, 3), None).min() == 255
    with pytest.raises(ValueError):
        P.region_mask((10, 10, 3), [1, 2, 3])
    assert P.default_roi(640, 480) == [32, 24, 608, 456]
    poly2 = P.default_bowl_polygon(640, 480)
    assert poly2[0] == [96, 72] and poly2[2] == [544, 408]


def test_median_frame_removes_a_flicker():
    a = np.full((4, 4, 3), 100, np.uint8)
    b = a.copy()
    b[0, 0] = 250
    assert P.median_frame([a, a, b])[0, 0, 0] == 100


def test_perception_reports_what_is_missing(tmp_path):
    scene = Scene(seed=13)
    assert P.Perception({}, tmp_path).missing() == ["calib bg", "calib spots"]
    P.save_image(tmp_path / "bg.png", scene.background())
    assert P.Perception({"background": "bg.png"}, tmp_path).missing() == ["calib spots"]
    assert P.Perception({"homography": H_TRUE.tolist()}, tmp_path).missing() == ["calib bg"]
    full = P.Perception({"homography": H_TRUE.tolist(), "background": "bg.png"}, tmp_path)
    assert full.missing() == []
    assert P.Perception({"homography": [[1, 2], [3, 4]], "background": "bg.png"}, tmp_path).missing() == ["calib spots"]
    cal = {"homography": H_TRUE.tolist(), "background": "bg.png", "calibration": {"loo_max_mm": 3.14, "spots": 5}}
    assert P.Perception(cal, tmp_path).residual_text() == "homography, leave-one-out max 3.1 mm over 5 spots"
