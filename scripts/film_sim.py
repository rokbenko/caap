"""Two short films from the simulator for the page and the slides. No model is called and no connection is opened.

    python scripts/film_sim.py policy    # site/media/sim_policy.mp4: the file Nemotron wrote, alone
    python scripts/film_sim.py rescue    # site/media/sim_rescue.mp4: the recorded takeover of placement 126

The second film replays the code Nemotron wrote in the measured run (results/simulation/supervisor/events.jsonl)
on the same placement. Its thinking time is cut and printed instead. Needs ffmpeg and Pillow."""

from __future__ import annotations

import ctypes
import json
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import mujoco
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from caap.backend_sim import SimBackend, sim_poses  # noqa: E402
from caap.llm import ScriptedLLM  # noqa: E402
from caap.sim_runner import SupervisorPlan, run_episode  # noqa: E402
from caap.skills import load_config  # noqa: E402
from caap.supervisor import LLMSupervisor  # noqa: E402

W, H, FPS = 1280, 720, 25
POLICY = ROOT / "results/simulation/nemotron-reasoning-off/20261202-120222-pick_place_bowl/policy_final.py"
EVENTS = ROOT / "results/simulation/supervisor/events.jsonl"
GREEN, AMBER, MAGENTA, CORAL, TEXT, MUTED = "#76B900", "#FACC15", "#E879F9", "#FF5A50", "#E6EDF3", "#A7B3C0"
TURNS = {  # what the recorded code of each turn does, in plain words
    1: "Opens the gripper and looks again",
    2: "Grasps at the new position. Now it holds the cube",
    3: "plan() refuses the next move: too fast. Nothing moves",
    4: "Gives that step more time, carries the cube to the bowl",
}


def font(name: str, size: int) -> Any:
    return ImageFont.truetype(f"C:/Windows/Fonts/{name}.ttf", size)


class Film:
    """Frames to ffmpeg, with a caption that stays until the next one."""

    def __init__(self, out: Path) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        command = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                   "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]  # fmt: skip
        self.pipe = subprocess.Popen(command, stdin=subprocess.PIPE)
        self.out, self.last, self.frames = out, None, 0
        self.title, self.detail, self.colour, self.code, self.clock = "", "", TEXT, "", 0.0
        self.corner = ""
        self.bold, self.text, self.small, self.mono = font("segoeuib", 34), font("segoeui", 25), font("segoeui", 20), font("consola", 17)

    def caption(self, title: str, detail: str = "", colour: str = TEXT, code: str = "") -> None:
        self.title, self.detail, self.colour, self.code = title, detail, colour, code

    def add(self, picture: np.ndarray, clock: float) -> None:
        self.last, self.clock = picture, clock
        self._write()

    def hold(self, seconds: float) -> None:
        for _ in range(round(seconds * FPS)):
            self._write()

    def _write(self) -> None:
        assert self.last is not None and self.pipe.stdin is not None
        image = Image.fromarray(self.last).convert("RGB")
        draw = ImageDraw.Draw(image, "RGBA")
        draw.rectangle((0, H - 118, W, H), fill=(11, 15, 20, 232))
        draw.rectangle((0, H - 118, 8, H), fill=self.colour)
        draw.text((36, H - 104), self.title, font=self.bold, fill=self.colour)
        draw.text((36, H - 55), self.detail, font=self.text, fill=TEXT)
        draw.text((36, 24), self.corner, font=self.small, fill=MUTED)
        clock = f"robot time {self.clock:4.1f} s"
        draw.text((W - 36 - draw.textlength(clock, font=self.text), H - 99), clock, font=self.text, fill=TEXT)
        if self.code:
            lines = [ln for ln in self.code.rstrip().splitlines()][:13]
            height, width = 24 + 23 * len(lines), 560
            draw.rectangle((W - width - 24, 24, W - 24, 24 + height), fill=(11, 15, 20, 225), outline=self.colour)
            for i, line in enumerate(lines):
                draw.text((W - width - 8, 35 + 23 * i), line[:58], font=self.mono, fill=TEXT)
        self.pipe.stdin.write(np.asarray(image, dtype=np.uint8).tobytes())
        self.frames += 1

    def close(self) -> None:
        assert self.pipe.stdin is not None
        self.pipe.stdin.close()
        self.pipe.wait()
        poster = self.out.with_suffix(".jpg")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "4", "-i", str(self.out), "-frames:v", "1", "-q:v", "3", str(poster)], check=True)
        print(self.out.relative_to(ROOT), f"{self.frames / FPS:.1f} s", self.out.stat().st_size // 1024, "KB")


class FilmedSim(SimBackend):
    """The simulator, with every second control tick (20 ms) as a frame."""

    film: Film
    ticks = 0

    def set_joints(self, target: Any) -> Any:
        out = super().set_joints(target)
        self.ticks += 1
        if self.ticks % 2 == 0:
            self.film.add(self.picture(), self.now())
        return out

    def picture(self) -> np.ndarray:
        if not hasattr(self, "_big"):
            self.model.vis.global_.offwidth, self.model.vis.global_.offheight = W, H
            self._big = mujoco.Renderer(self.model, H, W)
            self._eye = mujoco.MjvCamera()
            self._eye.type = mujoco.mjtCamera.mjCAMERA_FREE
            self._eye.lookat[:] = (0.17, -0.01, 0.075)
            self._eye.distance, self._eye.azimuth, self._eye.elevation = 0.72, 142, -24
        self._big.update_scene(self.data, camera=self._eye)
        return self._big.render().copy()


def refuse(self: Any, address: Any) -> None:
    raise OSError(f"no connection is allowed while filming: {address}")


def main(what: str) -> None:
    socket.socket.connect = refuse  # type: ignore[method-assign,assignment]
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00000040)  # idle: somebody may be at the arm
    cfg = load_config()
    backend = FilmedSim(cfg, sim_poses(cfg))
    source = POLICY.read_text(encoding="utf-8")
    if what == "policy":
        seed = 101
        film = backend.film = Film(ROOT / "site/media/sim_policy.mp4")
        film.corner = f"CaaP in the simulator, placement {seed}, recorded 2 December 2026, every outside connection blocked"
        film.caption("policy_final.py, written by Nemotron, runs alone", "0 model calls, no network", AMBER)
        _, record = run_episode(source, backend, seed, config=cfg, speed_scale=0.5)
        assert record.success, record.error
        film.caption("Done. The cube is in the bowl", f"{record.wall_s:.1f} s, 0 model calls, no network", GREEN)
        film.hold(2.0)
    else:
        seed = 126
        events = [json.loads(line) for line in EVENTS.read_text(encoding="utf-8").splitlines()]
        mine = [e for e in events if e.get("episode") == seed]
        turns = [e for e in mine if e["type"] == "AgentTurn"]
        end = next(e for e in mine if e["type"] == "SupervisorFinished")
        film = backend.film = Film(ROOT / "site/media/sim_rescue.mp4")
        film.corner = f"CaaP simulator, placement {seed}. Recorded code, thinking time cut"
        film.caption("policy_final.py runs alone", "0 model calls, no network", AMBER)

        class Recorded(ScriptedLLM):
            def chat(self, *args: Any, **kwargs: Any) -> Any:
                number = len(self.seen) + 1
                self.seen.append(number)
                turn = turns[number - 1]
                film.caption(f"Supervisor, turn {number} of {len(turns)}", f"{TURNS[number]} (it thought for {turn['llm_s']:.0f} s)", MAGENTA, turn["snippet"])
                film.hold(1.6 if number != 3 else 3.2)
                return super().chat(*args, **kwargs)

        replies = [("DIAGNOSIS: " + end["diagnosis"] + "\n" if i == 0 else "") + "```python\n" + t["snippet"] + "\n```" for i, t in enumerate(turns)]
        llm = Recorded(replies)
        llm.seen = []

        def policy_done(result: Any, record: Any) -> None:
            film.caption("The file stops and says why", str(result.returned), CORAL)
            film.hold(2.6)
            film.caption("Nemotron takes over where the arm stopped", end["diagnosis"].split(", then")[0] + ".", MAGENTA)
            film.hold(3.6)

        plan = SupervisorPlan(LLMSupervisor(llm, name="Nemotron 3.5 Super VL", model_key="nemotron_super_vl_nebius"))
        _, record = run_episode(source, backend, seed, config=cfg, speed_scale=0.5, supervisor=plan, on_policy_done=policy_done)
        assert not record.success and record.rescued, record.supervisor
        film.caption("Rescued. The cube is in the bowl", f"{end['turns']} turns, {end['wall_s']:.0f} s with its thinking, ${end['usd']:.3f}. It does not count as a success of the file", GREEN)
        film.hold(3.0)
    film.close()
    backend.close()


if __name__ == "__main__":
    main(sys.argv[1])
