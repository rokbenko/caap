"""`caap run` (real branch) and `caap real run` end to end over the in-memory arm: the real session
(connect, hold, rest), the real trial runner, the real Skills and kinematics, the real sandbox child.
Only the LLM, the simulator and the operator's keys are scripted. No hardware, no network."""

from __future__ import annotations

import json
import shutil

import pytest
from quackd_lerobot.arms import ARMS, ROBOT_TYPE
from quackd_lerobot.mock import MOCK_RANGES
from quackd_lerobot.sim.follower import SimFollowerConfig
from robot_fakes import START, FakeWristCamera, Keys, LoggedFollower, make_backend
from test_orchestrator import FakeSim, reply

from caap import gate, paths
from caap.backend_real import save_pose, save_yaml_keys
from caap.commands.common import GlobalOptions
from caap.config import load_config
from caap.run_session import Factories, RunArgs, execute_real_run, execute_run
from caap.safety import VK_SPACE
from caap.skills import DEFAULT_POSES
from caap.types import JOINTS, LLMResult

SEED = (paths.policies_dir() / "seed_policy.py").read_text(encoding="utf-8")
CRASHES = 'PARAMS = {"hover_z": 0.07}\n\ndef run(s):\n    s.mark("detect")\n    s.look(1.2)\n    return 1 / 0\n'
LOOK_ROLL = DEFAULT_POSES["look"][4]  # the wrist roll of LOOK: far from where the arm rests


class HookedFollower(LoggedFollower):
    """The in-memory arm; `hook` runs after every send (to press a key in the middle of a move)."""

    hook = None

    def send_action(self, action):
        out = super().send_action(action)
        if self.hook is not None:
            self.hook()
        return out


class Llm:
    """Coder replies from a list (the last one repeats); the judge always says the cube is in."""

    def __init__(self, policies):
        self.policies = list(policies)
        self.calls = []

    def chat(self, role, messages, images=(), purpose="code", json_schema=None, max_tokens=None):
        self.calls.append({"role": role, "purpose": purpose, "messages": messages, "images": list(images)})
        if purpose == "judge":
            text = '{"success": true, "reason": "the cube is in the bowl"}'
        else:
            text = reply(self.policies.pop(0) if len(self.policies) > 1 else self.policies[0])
        return LLMResult(text=text, tokens_in=0, tokens_out=0, usd=0.0, latency_s=0.0, model_key="scripted")

    def purposes(self):
        return [call["purpose"] for call in self.calls]


class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.cfg = tmp_path / "config"
        shutil.copytree(paths.config_dir(), self.cfg)
        for name, values in DEFAULT_POSES.items():  # "taught" poses the kinematics can reach
            save_pose(name, dict(zip(JOINTS, values)), self.cfg)
        save_yaml_keys(self.cfg / "camera.yaml", {"fixed_cube_xy": [0.20, 0.06], "fixed_cube_yaw_deg": 0.0})
        self.follower = HookedFollower(
            SimFollowerConfig(disable_torque_on_disconnect=False, max_relative_target=10.0, port="COM9", id="arm-01"),
            travel=MOCK_RANGES,
            pose=dict(START),
            object_at=dict(START),
            near_deg=1e6,  # the jaws always stop on "the cube": every grasp holds
            grip_deg=30.0,
            temperature_c=30.0,
            motor_ids=ARMS[ROBOT_TYPE].motor_ids,
        )
        self.keys = Keys()
        self.camera = FakeWristCamera()
        self.backends = []
        self.answers = []
        self.asked = []
        self.llm = Llm([SEED])
        self.sim = FakeSim([(10, 12.0)])
        self._countdown = None
        self._trigger = None
        self.follower.hook = self._on_send
        self.judge(True)

    # ---- seams -----------------------------------------------------------------------------
    def judge(self, on: bool) -> None:
        cfg = load_config(self.cfg, env={})
        name = cfg.provider(cfg.model(cfg.resolve_role("judge")).provider).key_env
        if name:  # "" counts as unset and stops .env from supplying a real key
            self.monkeypatch.setenv(name, "test-key" if on else "")

    def _make_backend(self, opts, out, speed_scale):
        backend, _, _, _ = make_backend(
            self.follower,
            config_dir=self.cfg,
            keys=self.keys,
            publish=out.event,
            speed_scale=speed_scale,
            camera_objects={"wrist": self.camera},
        )
        self.backends.append(backend)
        return backend

    def _ask(self, bus):
        def ask(keys, message):
            self.asked.append(list(keys))
            key = self.answers.pop(0) if self.answers else None
            if callable(key):  # the operator does something else than press a key (Ctrl-C ...)
                key = key()
            if key == "r" and self._trigger is not None:
                self._countdown = self._trigger[0]
            return key

        return ask

    def _on_send(self):
        if self._countdown is None:
            return
        self._countdown -= 1
        if self._countdown <= 0:
            self._countdown = None
            fn, self._trigger = self._trigger[1], None
            fn()

    def after_sends(self, n, fn):
        """Call fn once, n sends to the arm after the next r key."""
        self._trigger = (n, fn)

    def factories(self):
        return Factories(
            make_llm=lambda cfg, run_dir, bus: self.llm,
            make_sim=lambda cfg, run_dir, bus, speed: self.sim,
            make_backend=self._make_backend,
            ask=self._ask,
            notes_path=self.tmp / "notes.md",
        )

    def opts(self):
        return GlobalOptions(ui="plain", no_color=True, config_dir=self.cfg)

    # ---- running ---------------------------------------------------------------------------
    def run(self, answers, **args):
        self.answers = list(answers)
        args = {"phases": "correctness,real", "yes": True, "speed_scale": 0.5, **args}
        return execute_run(self.opts(), RunArgs(**args), self.factories())

    def real_run(self, policy_path, answers, trials=2, **kw):
        self.answers = list(answers)
        return execute_real_run(self.opts(), policy_path, trials, 0.5, True, self.factories(), **kw)

    # ---- what happened ---------------------------------------------------------------------
    @property
    def run_dir(self):
        (found,) = [p for p in (self.tmp / "runs").iterdir() if p.is_dir()]
        return found

    def events(self):
        lines = (self.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def kinds(self):
        return [e["type"] for e in self.events()]

    def episodes(self):
        path = self.run_dir / "episodes.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def held(self):
        return all(self.follower.torque.values())

    def released(self):
        return not any(self.follower.torque.values())

    def reached_look(self):
        return any(abs(s.get("wrist_roll", 0.0) - LOOK_ROLL) < 2.0 for s in self.follower.sends())


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    made = Rig(tmp_path, monkeypatch)
    yield made
    for backend in made.backends:
        backend.close(rest=False)


# ------------------------------------------------------------------------------------ `caap run`
def test_two_good_trials_then_rest_with_everything_written(rig):
    code = rig.run(["r", "y", "r", "y"])
    assert code == 0
    assert rig.asked == [["r", "q"], ["y", "n", "enter"]] * 2
    kinds = rig.kinds()
    assert kinds[0] == "RunStarted" and kinds[-1] == "RunFinished" and kinds.count("RunFinished") == 1
    trials = [e for e in rig.events() if e["type"] == "RealTrial"]
    assert [t["success"] for t in trials] == [True, True] and all(t["vision_ok"] for t in trials)
    episodes = rig.episodes()
    assert [(e["mode"], e["backend"], e["success"], e["version"]) for e in episodes] == [("policy", "real", True, "v1")] * 2
    assert all(5.0 < e["wall_s"] < 40.0 and e["motion_s"] <= e["wall_s"] for e in episodes), "robot seconds"
    assert (rig.run_dir / "policy_final.py").read_text(encoding="utf-8") == SEED
    assert (rig.run_dir / "run_summary.json").exists()
    assert rig.released(), "the arm went back to rest and was let go there"
    assert rig.llm.purposes() == ["code", "judge", "judge"]
    assert all(len(call["images"]) == 2 for call in rig.llm.calls if call["purpose"] == "judge")


def test_the_arm_notices_of_a_run_go_through_the_event_stream(rig):
    rig.run(["r", "y", "r", "y"])
    notices = [e["message"] for e in rig.events() if e["type"] == "Notice"]
    assert any("cube_in_bowl is inferred" in m for m in notices), "printed above the Live view and kept in events.jsonl"


@pytest.mark.parametrize("sends", [100, 260], ids=["on-the-way-to-look", "inside-the-policy"])
def test_estop_mid_trial_exits_3_holds_the_arm_and_calls_no_model_again(rig, capsys, sends):
    rig.after_sends(sends, lambda: rig.keys.down.add(VK_SPACE))
    code = rig.run(["r", "y", "r", "y"])
    assert code == 3
    assert rig.asked == [["r", "q"]], "no verdict prompt and no second trial after the stop"
    assert rig.llm.purposes() == ["code"], "no LLM call after the stop"
    assert rig.held(), "the arm is held where it stopped: torque stays on"
    assert rig.kinds().count("RunFinished") == 1 and rig.kinds().count("RealTrial") == 0
    assert (rig.run_dir / "policy_final.py").read_text(encoding="utf-8") == SEED
    notices = " ".join(e["message"] for e in rig.events() if e["type"] == "Notice")
    assert "E-STOP pressed" in notices
    assert "held where it stopped" in capsys.readouterr().out


def test_ctrl_c_mid_trial_exits_130_and_takes_the_arm_to_rest(rig, capsys):
    rig.after_sends(260, lambda: rig.backends[-1].safety.interrupt())
    code = rig.run(["r", "y", "r", "y"])
    assert code == 130, "Ctrl-C is not an e-stop: hold, return to rest, exit 130 (as every arm command)"
    assert rig.released(), "the arm was driven to rest and let go there"
    assert rig.llm.purposes() == ["code"] and rig.kinds().count("RunFinished") == 1
    assert (rig.run_dir / "policy_final.py").exists()
    assert "returning to the rest pose" in capsys.readouterr().out


def test_q_at_the_second_prompt_is_a_clean_stop(rig):
    code = rig.run(["r", "y", "q"])
    assert code == 0
    assert rig.kinds().count("RealTrial") == 1 and rig.kinds().count("RunFinished") == 1
    assert (rig.run_dir / "policy_final.py").read_text(encoding="utf-8") == SEED
    assert rig.released()


def test_without_a_console_the_arm_never_leaves_its_pose(rig):
    code = rig.run([])  # every prompt answers None: there is nobody to press r
    assert code == 0 and rig.asked == [["r", "q"]]
    assert not rig.reached_look(), "no trial started"
    assert rig.kinds().count("RealTrial") == 0 and (rig.run_dir / "policy_final.py").exists()
    assert rig.released()


def test_a_dead_camera_skips_the_judge_and_the_operator_decides(rig):
    rig.camera.stale = True
    code = rig.run(["r", "y", "r", "y"])
    assert code == 0
    assert rig.llm.purposes() == ["code"], "no picture, no judge call"
    assert [e["success"] for e in rig.events() if e["type"] == "RealTrial"] == [True, True]


def test_a_policy_that_raises_on_the_arm_is_a_failed_trial_and_the_loop_goes_on(rig):
    rig.llm = Llm([CRASHES, SEED])
    code = rig.run(["r", "n", "r", "y", "r", "y"])
    assert code == 0
    trials = [(e["version"], e["success"]) for e in rig.events() if e["type"] == "RealTrial"]
    assert trials == [(1, False), (2, True), (2, True)]
    feedback = [c for c in rig.llm.calls if c["purpose"] == "code"][1]["messages"][-1]["content"]
    assert "[REAL FEEDBACK v1]" in feedback and "ZeroDivisionError" in feedback and "line 6" in feedback
    assert len(rig.sim.calls) == 2, "the revision re-passed sim before its first trial"
    assert (rig.run_dir / "policy_final.py").read_text(encoding="utf-8") == SEED
    assert rig.released()


def test_a_bad_deadline_is_refused_before_the_arm_is_connected(rig, capsys):
    code = rig.run(["r", "y"], deadline="2pm")
    assert code == 2 and rig.backends == [], "a typo must not leave a connected, stiff arm behind"
    assert "Cannot start the run" in capsys.readouterr().out


# ------------------------------------------------------------------------------- `caap real run`
def policy_file(rig, text=SEED, name="policy_v7.py", **write):
    path = rig.tmp / name
    path.write_text(text, encoding=write.get("encoding", "utf-8"), newline=write.get("newline", "\n"))
    return path


def test_real_run_refuses_a_policy_the_simulator_never_passed(rig, capsys):
    code = rig.real_run(policy_file(rig), ["r", "y"])
    assert code == 3 and rig.backends == [], "refused before anything connects"
    assert "sim gate" in capsys.readouterr().out


def test_real_run_runs_a_validated_policy_with_no_coder_call_and_records_the_episodes(rig):
    gate.mark_validated(SEED, success=10, total=10)
    code = rig.real_run(policy_file(rig), ["r", "y", "r", "n"])
    assert code == 0
    assert "code" not in rig.llm.purposes(), "a frozen policy: nothing is written at run time"
    assert [(e["version"], e["success"]) for e in rig.events() if e["type"] == "RealTrial"] == [(7, True), (7, False)]
    episodes = rig.episodes()
    assert [(e["mode"], e["backend"], e["success"], e["version"]) for e in episodes] == [
        ("policy", "real", True, "v7"),
        ("policy", "real", False, "v7"),
    ], "caap report reads the real episodes from episodes.jsonl"
    assert rig.kinds().count("RunFinished") == 1 and rig.released()


def test_real_run_calls_no_model_at_all_unless_the_judge_is_asked_for(rig):
    """The final policy's claim is zero LLM calls: even with a judge key configured, nothing is called."""
    gate.mark_validated(SEED, success=10, total=10)
    assert rig.real_run(policy_file(rig), ["r", "y", "r", "y"]) == 0
    assert rig.llm.calls == []
    started = [e for e in rig.events() if e["type"] == "RunStarted"][0]
    assert started["coder"] == "a frozen policy: no LLM calls at run time"


def test_real_run_judge_is_opt_in_and_advisory(rig):
    gate.mark_validated(SEED, success=10, total=10)
    assert rig.real_run(policy_file(rig), ["r", "y", "r", "n"], judge=True) == 0
    assert rig.llm.purposes() == ["judge", "judge"]
    assert [e["success"] for e in rig.events() if e["type"] == "RealTrial"] == [True, False], "the operator decides"
    started = [e for e in rig.events() if e["type"] == "RunStarted"][0]
    assert "advisory vision verdict" in started["coder"]


@pytest.mark.parametrize("encoding, newline", [("utf-8-sig", "\n"), ("utf-8", "\r\n")], ids=["bom", "crlf"])
def test_real_run_accepts_the_validated_text_whatever_the_editor_did_to_the_file(rig, encoding, newline):
    gate.mark_validated(SEED, success=9, total=10)
    code = rig.real_run(policy_file(rig, encoding=encoding, newline=newline), ["r", "y"], trials=1)
    assert code == 0, "a byte-order mark or CRLF line endings do not change the policy"
    (trial,) = [e for e in rig.events() if e["type"] == "RealTrial"]
    assert trial["success"] and trial["vision_ok"], "and the sandbox ran it (no stray BOM in the source)"


def test_real_run_says_so_when_the_file_is_not_text(rig, capsys):
    path = rig.tmp / "policy_v1.py"
    path.write_bytes(b"\xff\xfe" + SEED.encode("utf-16-le"))  # PowerShell 5 `>` writes UTF-16
    assert rig.real_run(path, ["r", "y"]) == 2 and rig.backends == []
    assert "Cannot read the policy" in capsys.readouterr().out


def test_real_run_estop_exits_3_and_ctrl_c_exits_130(rig):
    gate.mark_validated(SEED, success=10, total=10)
    rig.after_sends(260, lambda: rig.keys.down.add(VK_SPACE))
    assert rig.real_run(policy_file(rig), ["r", "y", "r", "y"]) == 3
    assert rig.held() and rig.asked == [["r", "q"]]


def test_real_run_ctrl_c_mid_trial_exits_130_and_rests(rig):
    gate.mark_validated(SEED, success=10, total=10)
    rig.after_sends(260, lambda: rig.backends[-1].safety.interrupt())
    assert rig.real_run(policy_file(rig), ["r", "y", "r", "y"]) == 130
    assert rig.released() and rig.asked == [["r", "q"]]


# ------------------------------------------------------------------- nobody at the terminal
def no_operator(rig, monkeypatch):
    """The production key path (no injected ask) with stdin that is not a terminal."""
    from caap import run_session

    monkeypatch.setattr(run_session, "_interactive", lambda: False)
    factories = rig.factories()
    factories.ask = None
    return factories


@pytest.mark.parametrize("yes", [True, False])
def test_run_refuses_the_real_arm_without_a_terminal_whatever_yes_says(rig, monkeypatch, capsys, yes):
    factories = no_operator(rig, monkeypatch)
    code = execute_run(rig.opts(), RunArgs(phases="correctness,real", yes=yes, speed_scale=0.5), factories)
    out = " ".join(capsys.readouterr().out.split())
    assert code == 3 and rig.backends == [], "refused before the arm stack is even built"
    assert "Refusing to drive the real arm" in out and "stdin is not a terminal" in out
    assert rig.llm.calls == [] and not (rig.tmp / "runs").exists(), "and before any model call or run directory"


def test_a_sim_only_run_needs_no_terminal(rig, monkeypatch):
    factories = no_operator(rig, monkeypatch)
    code = execute_run(rig.opts(), RunArgs(phases="correctness", sim_only=True, speed_scale=0.5), factories)
    assert code == 0 and rig.backends == []


@pytest.mark.parametrize("yes", [True, False])
def test_real_run_refuses_the_real_arm_without_a_terminal_whatever_yes_says(rig, monkeypatch, capsys, yes):
    gate.mark_validated(SEED, success=10, total=10)
    factories = no_operator(rig, monkeypatch)
    code = execute_real_run(rig.opts(), policy_file(rig), 2, 0.5, yes, factories)
    out = " ".join(capsys.readouterr().out.split())
    assert code == 3 and rig.backends == []
    assert "Refusing to drive the real arm" in out and "stdin is not a terminal" in out


def test_no_key_at_the_run_prompt_says_why_the_run_ended(rig):
    code = rig.run([])
    assert code == 0 and not rig.reached_look()
    notices = [e["message"] for e in rig.events() if e["type"] == "Notice"]
    assert any("a person must press r for every real trial" in m for m in notices)


# ------------------------------------------------------------------------ Ctrl-C at a prompt
def test_ctrl_c_at_the_second_run_prompt_rests_the_arm_and_keeps_the_policy(rig, capsys):
    def ctrl_c():
        rig.backends[-1].safety.interrupt()  # what the SIGINT handler does before it raises
        raise KeyboardInterrupt

    code = rig.run(["r", "y", ctrl_c])
    assert code == 130
    assert rig.released(), "held, then driven to rest and let go there"
    assert (rig.run_dir / "policy_final.py").read_text(encoding="utf-8") == SEED
    assert (rig.run_dir / "run_summary.json").exists()
    assert rig.kinds().count("RunFinished") == 1 and rig.kinds().count("RealTrial") == 1
    assert "returning to the rest pose" in capsys.readouterr().out


# ------------------------------------------------- the Live view and the operator's keys together
def test_the_live_view_is_paused_while_the_operator_is_asked(rig, monkeypatch):
    """The production prompt path (prompt_operator) with the production Rich renderer and its Live
    view: paused for every key, running again during the trial, stopped at the end."""
    import io

    from rich.console import Console

    from caap.ui import renderers
    from caap.ui.keys import prompt_operator

    screen = io.StringIO()
    made = []

    def make_renderer(opts=None, console=None, *, run_dir=None):
        made.append(
            renderers.RichRenderer(
                Console(file=screen, force_terminal=True, width=110, color_system=None), live=True, run_dir=run_dir
            )
        )
        return made[-1]

    monkeypatch.setattr(renderers, "make_renderer", make_renderer)
    answers = ["r", "y", "r", "y"]
    live_at_read, live_in_trial = [], []

    def read(keys, timeout=None):
        live_at_read.append(made[-1]._live is not None)
        key = answers.pop(0)
        if key == "r" and rig._trigger is not None:
            rig._countdown = rig._trigger[0]
        return key

    factories = rig.factories()
    factories.ask = lambda bus: (lambda keys, message: prompt_operator(list(keys), message, bus=bus, read=read))
    rig.after_sends(200, lambda: live_in_trial.append(made[-1]._live is not None))
    code = execute_run(rig.opts(), RunArgs(phases="correctness,real", yes=True, speed_scale=0.5), factories)
    assert code == 0
    assert live_at_read == [False] * 4, "the Live view never repaints while a key is read"
    assert live_in_trial == [True], "and it is back while the arm moves"
    assert made[-1]._live is None and made[-1]._closed, "stopped and closed at the end"
    text = screen.getvalue()
    assert "press r to run" in text and "Did the cube end up in the bowl" in text
    assert "cube_in_bowl is inferred" in text, "the arm's notice was printed by the renderer, not over it"
    assert (rig.run_dir / "terminal.svg").exists()
    assert rig.kinds()[-1] == "RunFinished" and rig.released()


# ------------------------------------------------------------------------- where the pictures are taken
def test_the_before_picture_is_taken_at_look_and_the_after_picture_at_check(rig):
    """The judge and the coder get a view of the spawn area before and of the BOWL after: Skills'
    cube_in_bowl() returns to HOME when it started there, so the runner must not take the AFTER
    picture once that call is over (from HOME the camera sees neither the bowl nor the cube)."""
    where = []
    read_latest = rig.camera.read_latest

    def spy(max_age_ms=500):
        sends = rig.follower.sends()
        where.append(sends[-1] if sends else {})
        return read_latest(max_age_ms)

    rig.camera.read_latest = spy
    assert rig.run(["r", "y", "q"]) == 0
    judge = [c for c in rig.llm.calls if c["purpose"] == "judge"]
    assert len(judge) == 1 and len(judge[0]["images"]) == 2

    def at(pose_name, joints):
        pose = dict(zip(JOINTS, DEFAULT_POSES[pose_name]))
        return all(abs(joints.get(j, 1e9) - pose[j]) < 2.0 for j in JOINTS[:5])

    assert at("look", where[0]), "BEFORE: the spawn area"
    assert at("check", where[-1]), "AFTER: looking into the bowl"
    assert not at("home", where[-1])


# ---------------------------------------------------------------------------- the episode time limit
def test_raising_the_episode_watchdog_also_raises_the_sandbox_kill(rig):
    """The runbook says: on a slow bus raise watchdogs.episode_timeout_s to 60. The sandbox must
    then not kill an honest 45 s episode at the old 40 s."""
    from caap.policy_host import PolicyHost

    save_yaml_keys(
        rig.cfg / "so101.yaml", {"watchdogs": {"episode_timeout_s": 60, "track_err_deg": 25.0, "track_err_s": 0.5}}
    )
    seen = []

    class Host:
        def run_policy(self, src, skills, *, timeout_s=None):
            seen.append(timeout_s)
            return PolicyHost(timeout_s=20).run_policy(src, skills, timeout_s=timeout_s)

    factories = rig.factories()
    factories.make_host = lambda cfg: Host
    rig.answers = ["r", "y", "q"]
    code = execute_run(rig.opts(), RunArgs(phases="correctness,real", yes=True, speed_scale=0.5), factories)
    assert code == 0 and seen == [60.0]
    assert rig.backends[-1].safety.config.episode_timeout_s == 60.0, "the same number as the watchdog"


# ------------------------------------------------------------------ the e-stop between two moves
def test_a_short_estop_press_while_the_arm_waits_between_moves_is_not_lost(rig, capsys):
    """The safety layer looks at the e-stop keys once per control tick. While the sandbox child
    starts, a plan is computed or the camera settles there are no ticks: a short press then must
    still stop the arm before its next move."""
    import time

    from caap.policy_host import PolicyHost

    class Host:
        def run_policy(self, src, skills, *, timeout_s=None):
            rig.keys.down.add(VK_SPACE)  # pressed and released before the policy's first move
            time.sleep(0.08)
            rig.keys.down.discard(VK_SPACE)
            return PolicyHost(timeout_s=20).run_policy(src, skills, timeout_s=timeout_s)

    factories = rig.factories()
    factories.make_host = lambda cfg: Host
    rig.answers = ["r", "y", "r", "y"]
    code = execute_run(rig.opts(), RunArgs(phases="correctness,real", yes=True, speed_scale=0.5), factories)
    assert code == 3, "the press counts although no control tick saw the key down"
    assert rig.asked == [["r", "q"]] and rig.kinds().count("RealTrial") == 0
    assert rig.held() and rig.llm.purposes() == ["code"]
    assert "held where it stopped" in capsys.readouterr().out
