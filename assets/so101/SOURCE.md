# Source of the vendored SO-101 model

- Upstream: https://github.com/google-deepmind/mujoco_menagerie, directory `robotstudio_so101/`
- Pinned commit: `79a68d43c43bf2a2b281495be4c0fe7759506db2` (committed 2026-11-27T18:19:28Z)
- Fetched: 2026-12-02 from raw.githubusercontent.com at that SHA
- Licence: Apache-2.0 (see `LICENSE` in this directory). Files are unmodified copies.
- Included: `so101.xml`, `scene.xml`, `scene_box.xml`, `LICENSE`, `README.md`, `CHANGELOG.md`, `assets/*.stl`.
  Left out: `so101.png` (documentation picture, 1 MB).
- Needs MuJoCo >= 3.1.3. Units: radians. Six position actuators (class `sts3215`, kp 998.22),
  site `gripperframe`, camera `wrist_cam` (fovy 61) in body `camera_mount`, no keyframes.

CaaP never edits these files. `caap/backend_sim.py` builds its scene at run time from
`so101.xml` with `mujoco.MjSpec` (table, cube, bowl, home keyframe, 2 ms timestep).
