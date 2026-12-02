"""caap/supervisor.py without a robot: the takeover loop, its prompts and limits, and load_supervisor()."""

import math
import threading
import time
from types import SimpleNamespace

import pytest
from test_agent_loop import TASK, Step, World, block, reply

from caap import paths
from caap.agent_loop import NO_CODE_RESULT
from caap.config import ConfigError, load_config
from caap.events import AgentTurn, EpisodeDone
from caap.llm import LLM, LLMError, ScriptedLLM
from caap.supervisor import (
    EnvironmentDecides,
    LLMSupervisor,
    SupervisorError,
    SupervisorKeyMissing,
    arm_now,
    continue_from,
    load_supervisor,
    parse_diagnosis,
    supervisor_system,
)
from caap.supervisor_types import Supervisor, SupervisorCase, SupervisorResult, supervise
from caap.types import JOINTS, HostResult, SafetyStop

POLICY = 'PARAMS = {"grasp_z": 0.02}\n\n\ndef run(s):\n    s.close_gripper()\n    return "failed: the gripper closed on nothing"\n'
WHY = "DIAGNOSIS: the cube was 9 mm away from the grasp point."
NEBIUS = {"NEBIUS_API_KEY": "not-a-real-key"}


def first(code: str, why: str = WHY) -> str:
    return block(code, prose=why)


def make_case(world, **kw):
    failed = HostResult(
        ok=True,
        returned="failed: the gripper closed on nothing",
        log=[f"[t={i}.00s] line {i}" for i in range(20)],
        marks={"detect": 0.0, "approach": 1.5, "grasp": 3.25},
        refusals=["too_fast@0"],
    )
    values = dict(
        task_text=TASK, policy_src=POLICY, trigger="failed", reason="failed: the gripper closed on nothing",
        result=failed, skills=world.skills, backend=world.backend, make_host=lambda: world.host,
        succeeded=lambda: world.backend.in_bowl, episode=3, bus=world.bus,
    )  # fmt: skip
    return SupervisorCase(**{**values, **kw})


def sensors(world, tcp=(0.2, 0.05, 0.02, -130.0), gripper=3.0, holding=False):
    world.skills.tcp = lambda: tcp
    world.skills.gripper = lambda: gripper
    world.skills.is_holding = lambda: holding


def rescue(world, replies, **kw):
    llm = replies if hasattr(replies, "chat") else ScriptedLLM([r if isinstance(r, Exception) else reply(r) for r in replies])
    outcome = supervise(LLMSupervisor(llm, name="Scripted", model_key="nemotron_super_vl_nebius"), make_case(world, **kw))
    return outcome, llm


# ---------------------------------------------------------------------------------------- the takeover
def test_a_rescue_continues_the_episode_without_resetting_anything():
    world = World([Step(motion_s=3.0), Step(motion_s=4.0, in_bowl=True)])
    out, llm = rescue(world, [first("s.look()"), block("s.open_gripper()")])
    assert isinstance(out, SupervisorResult) and out.ok and out.stopped_by == "task done" and not out.safety_stop
    assert out.diagnosis == "the cube was 9 mm away from the grasp point."
    assert (out.turns, out.llm_calls, out.tokens_in, out.tokens_out) == (2, 2, 2000, 200)
    assert out.usd == pytest.approx(0.02) and (out.llm_s, out.motion_s, out.wall_s) == (4.0, 7.0, 11.0)
    assert out.model_key == "scripted", "the model that really answered"
    assert world.backend.resets == [] and world.skills.homed == 0, "nothing is reset, the loop does not go home itself"
    assert world.host.started == world.host.stopped == 1
    assert [t["turn"] for t in out.turn_log] == [1, 2] and out.turn_log[0]["snippet"] == "s.look()\n"
    assert [e.kind for e in world.events] == ["SupervisorStarted", "AgentTurn", "AgentTurn", "SupervisorFinished"]
    assert world.of(EpisodeDone) == [], "the episode belongs to the policy"
    assert [t.episode for t in world.of(AgentTurn)] == [3, 3]
    assert {(c["role"], c["purpose"]) for c in llm.calls} == {("supervisor", "supervisor")}


def test_the_first_message_holds_the_whole_case_and_the_arm_as_it_is():
    world = World([Step(), Step(in_bowl=True)])
    sensors(world)
    crashed = HostResult(
        ok=False, error="ZeroDivisionError: division by zero", traceback_tail="line 4, in run: x = 1 / 0\nZeroDivisionError: division by zero",
        marks={"detect": 0.0, "lift": 5.0}, log=[f"[t={i}.00s] line {i}" for i in range(20)],
    )  # fmt: skip
    _, llm = rescue(world, [first("s.look()"), block("s.look()")], trigger="error", reason="ZeroDivisionError: division by zero", result=crashed)
    system, user = (m["content"] for m in llm.calls[0]["messages"])
    assert system == supervisor_system(TASK, 8, 180.0)
    for text in ("the policy crashed: ZeroDivisionError", "it returned nothing", "line 4, in run: x = 1 / 0", "segment `lift`", "detect at 0.0 s"):
        assert text in user, text
    assert POLICY.strip() in user and "refused plans (reason@step): none" in user
    assert "line 19" in user and "line 8" in user and "line 7\n" not in user, "the last 12 log lines"
    assert "gripper tip at x 0.200, y 0.050, z 0.020 m, yaw -40 deg; gripper opening 3" in user and "s.is_holding() is False" in user
    assert "Turn 1 of 8. Time used: 0 s of 180 s." in user and "DIAGNOSIS: <one sentence" in user
    later = llm.calls[1]["messages"][1]["content"]
    assert "Your diagnosis: the cube was 9 mm away" in later and POLICY.strip() in later, "the conversation is rebuilt every turn"
    assert "[turn 1] you ran:\n```python\ns.look()\n```" in later and "the environment checked: the task is not done yet" in later
    assert "DIAGNOSIS: <one sentence" not in later


def test_the_system_prompt_gives_the_role_the_api_and_the_rules():
    text = supervisor_system(TASK, 5, 90.0)
    for part in ("SUPERVISOR", "nothing was reset", "s.recover(", "s.is_holding()", "You have 5 turns and 90 seconds.", "no while loops", "DIAGNOSIS:", "FAIL: <reason>", "go_home"):
        assert part in text, part
    assert "{" not in text.replace('{"ok"', "").split("HOW TO TAKE OVER")[1], "every placeholder is filled"


def test_the_environment_is_asked_only_after_a_turn_that_moved():
    asked = []
    world = World([Step(motion_s=0.0), Step(motion_s=2.0), Step(motion_s=0.0)])
    out, _ = rescue(world, [first("s.tcp()"), block("s.look()"), block("s.tcp()")], succeeded=lambda: bool(asked.append(1)), max_turns=3)
    assert len(asked) == 1 and not out.ok and out.stopped_by == "turn limit" and out.turns == 3


def test_robot_time_spent_by_the_success_check_is_part_of_the_takeover():
    world = World([Step(motion_s=2.0)])

    def look_again():
        world.skills.motion_s += 1.5  # the real arm moves to the camera pose to look
        return True

    out, _ = rescue(world, [first("s.open_gripper()")], succeeded=look_again)
    assert out.ok and out.motion_s == 3.5 and out.wall_s == 2.0 + 3.5


def test_a_model_that_claims_success_gets_nothing():
    world = World([Step()] * 2)
    out, _ = rescue(world, [first("s.look()", WHY + "\nThe cube is in the bowl now, task done!")] * 2, max_turns=2)
    assert not out.ok and out.stopped_by == "turn limit"


# ------------------------------------------------------------------------------------------ the limits
def test_time_limit_between_turns():
    world = World([Step(motion_s=50.0)] * 5)
    out, llm = rescue(world, [first("s.look()")] * 5, max_s=100.0)
    assert not out.ok and out.stopped_by == "time limit" and len(llm.calls) == 2, "104 s are gone after two turns"


def test_no_snippet_starts_after_the_time_limit():
    world = World([Step(motion_s=5.0)] * 5)
    llm = ScriptedLLM([reply(first("s.look()"), latency=60.0), reply(block("s.go_home()"), latency=60.0)])
    out, _ = rescue(world, llm, max_s=100.0)
    assert not out.ok and out.stopped_by == "time limit" and out.turns == 2 and out.llm_calls == 2
    assert world.host.snippets == ["s.look()\n"], "the second answer came at 125 s: the arm must not start moving"
    assert "time limit" in out.turn_log[1]["result"]


def test_a_model_that_never_answers_does_not_hold_the_arm_for_ever():
    stuck = threading.Event()

    class Hanging(ScriptedLLM):
        def chat(self, *a, **k):
            stuck.wait(20)
            raise LLMError("too late")

    world = World([])
    started = time.monotonic()
    out, _ = rescue(world, Hanging([]), max_s=0.4)
    stuck.set()
    assert time.monotonic() - started < 5 and not out.ok and out.stopped_by == "time limit"
    assert 0.3 < out.llm_s < 5 and out.wall_s == out.llm_s and world.host.stopped == 1


def test_the_model_gives_up():
    world = World([Step()])
    out, _ = rescue(world, [first("s.look()"), "I cannot reach it.\nFAIL: the cube fell off the table"])
    assert not out.ok and out.stopped_by == "gave up" and out.turns == 2
    assert out.turn_log[-1]["snippet"] == "FAIL: the cube fell off the table" and out.diagnosis


def test_garbage_replies_cost_turns_and_end_at_the_turn_limit():
    world = World([Step()])
    out, llm = rescue(world, ["I am thinking about it.", "", "<invoke name='x'>"], max_turns=3)
    assert not out.ok and out.stopped_by == "turn limit" and world.host.snippets == [] and out.diagnosis == ""
    assert NO_CODE_RESULT in llm.calls[1]["messages"][1]["content"]


def test_an_llm_failure_is_a_failed_rescue_with_its_reason():
    world = World([Step()])
    out, _ = rescue(world, [first("s.look()"), LLMError("no model answered: HTTP 529")])
    assert not out.ok and out.stopped_by == "llm error" and out.turns == 1 and out.usd == pytest.approx(0.01)
    assert "HTTP 529" in out.turn_log[-1]["error"] and world.host.stopped == 1


def test_a_broken_success_check_keeps_the_numbers():
    def broken():
        raise OSError("camera unplugged")

    out, _ = rescue(World([Step()]), [first("s.look()")], succeeded=broken)
    assert not out.ok and out.stopped_by == "crash" and out.llm_calls == 1 and "camera unplugged" in out.turn_log[-1]["error"]


# --------------------------------------------------------------------------------------- safety stops
def test_a_safety_stop_ends_the_takeover_at_once():
    world = World([Step(ok=False, safety_stop=True, error="SafetyStop: e-stop"), Step()])
    out, llm = rescue(world, [first("s.look()")] * 3)
    assert out.safety_stop and not out.ok and out.stopped_by == "safety stop" and len(llm.calls) == 1


def test_a_stop_that_execute_reported_as_false_is_still_a_safety_stop():
    world = World([Step(), Step()])  # Skills.execute() catches the stop and returns False: the snippet itself is fine
    plain = world.skills.telemetry
    world.skills.telemetry = lambda: {**plain(), "safety_stop": True}
    asked = []
    out, llm = rescue(world, [first("s.execute(p)")] * 3, succeeded=lambda: bool(asked.append(1)))
    assert out.safety_stop and out.stopped_by == "safety stop" and len(llm.calls) == 1
    assert asked == [], "the check may move the arm: it must not run after a stop"


def test_a_stop_during_the_success_check_and_while_reading_the_sensors():
    def stopped():
        raise SafetyStop("E-STOP pressed")

    out, _ = rescue(World([Step()]), [first("s.look()")], succeeded=stopped)
    assert out.safety_stop and not out.ok and out.llm_calls == 1
    world = World([Step()])
    world.skills.tcp = stopped
    out, llm = rescue(world, [first("s.look()")])
    assert out.safety_stop and not out.ok and out.stopped_by == "safety stop" and llm.calls == [] and world.host.stopped == 1


def test_an_e_stop_while_the_model_thinks_does_not_wait_for_the_answer():
    pressed = threading.Event()

    class Slow(ScriptedLLM):
        def chat(self, *a, **k):
            threading.Timer(0.3, pressed.set).start()
            time.sleep(8)
            return reply(first("s.look()"))

    world = World([Step()])
    world.backend.safety = SimpleNamespace(stop_requested=pressed.is_set)
    started = time.monotonic()
    out, _ = rescue(world, Slow([]))
    assert time.monotonic() - started < 4 and out.safety_stop and not out.ok and out.stopped_by == "safety stop"
    assert world.host.snippets == [] and world.host.stopped == 1 and out.llm_s > 0
    out, llm = rescue(world, [first("s.look()")])
    assert out.safety_stop and llm.calls == [], "already stopped: the model is not even asked"


def test_the_model_is_told_when_the_check_moved_the_arm():
    world = World([Step(), Step()])

    def look_again():
        world.skills.motion_s += 1.5
        return False

    _, llm = rescue(world, [first("s.look()"), block("s.look()")], succeeded=look_again, max_turns=2)
    assert "the environment moved the arm to look: the task is not done yet" in llm.calls[1]["messages"][1]["content"]


def test_ctrl_c_is_passed_on_and_the_sandbox_is_stopped():
    class Interrupted(ScriptedLLM):
        def chat(self, *a, **k):
            raise KeyboardInterrupt

    world = World([])
    with pytest.raises(KeyboardInterrupt):
        rescue(world, Interrupted([]))
    assert world.host.stopped == 1


# ------------------------------------------------------------------------------------------ diagnosis
@pytest.mark.parametrize(
    "text, expected",
    [
        ("DIAGNOSIS: the grasp missed by 9 mm.\n```python\ns.look()\n```", "the grasp missed by 9 mm."),
        ("**DIAGNOSIS:** the grasp *missed*.\n\n```python\nx=1\n```", "the grasp *missed*."),
        ("**DIAGNOSIS**: the lift was too high\nI will look.\n\n```python\nx=1\n```", "the lift was too high"),
        ("## Diagnosis\nThe lift was too high.\n\nNow I look.\n```python\nx=1\n```", "The lift was too high."),
        ("Diagnosis - `lift_z` was unreachable.\n```python\nx=1\n```", "lift_z was unreachable."),
        ("DIAGNOSIS:\n\nThe policy divided by zero.\n\nNow I look.\n```python\nx=1\n```", "The policy divided by zero."),
        ("> DIAGNOSIS: \"it ran out of time\"\n```python\nx=1\n```", "it ran out of time"),
        ("The gripper missed the cube.\n\nI will look again.\n```python\nx=1\n```", "The gripper missed the cube."),
        ("```python\nx=1\n```\nDIAGNOSIS: too late but still useful.", "too late but still useful."),
        ("DIAGNOSIS: cannot be repaired.\nFAIL: the cube is gone", "cannot be repaired."),
        ("FAIL: the cube is gone", ""),
        ("no marker and no code", ""),
        ("```python\nx=1\n```", ""),
        ("", ""),
    ],
)
def test_parse_diagnosis(text, expected):
    assert parse_diagnosis(text) == expected


def test_the_diagnosis_is_short_and_may_come_late_but_only_with_its_marker():
    assert len(parse_diagnosis("DIAGNOSIS: " + "word " * 200)) <= 300
    assert parse_diagnosis("DIAGNOSIS: " + "The first sentence is long enough to keep. " + "More words. " * 60).endswith(".")
    assert parse_diagnosis("I look again.\n```python\nx=1\n```", marker_only=True) == ""
    world = World([Step(), Step()])
    out, _ = rescue(world, [block("s.look()", prose=""), block("s.look()", prose="DIAGNOSIS: found it.")], max_turns=2)
    assert out.diagnosis == "found it."


# --------------------------------------------------------------------------------- helpers for callers
def test_arm_now_survives_a_broken_sensor_but_not_a_safety_stop():
    def broken():
        raise OSError("no reply from servo 3")

    skills = SimpleNamespace(tcp=broken, gripper=lambda: 41.6, is_holding=lambda: True)
    assert arm_now(skills) == "tcp: unknown; gripper opening 42 (0 closed, 100 open); s.is_holding() is True: something is in the gripper"
    skills.gripper = lambda: (_ for _ in ()).throw(SafetyStop("stop"))
    with pytest.raises(SafetyStop):
        arm_now(skills)


def test_fresh_skills_keep_squeezing_what_the_policy_was_holding():
    here = dict(zip(JOINTS, (10.0, -50.0, 20.0, 80.0, -70.0, 18.9)))
    backend = SimpleNamespace(get_joints=lambda: here)
    fresh = SimpleNamespace(backend=backend, _last_cmd=None)
    assert continue_from(fresh, SimpleNamespace(_last_cmd=[12.0, -48.0, 20.0, 80.0, -70.0, 0.0])) is fresh
    assert fresh._last_cmd == [10.0, -50.0, 20.0, 80.0, -70.0, 0.0], "the arm as it is, the gripper still closing"
    fresh = SimpleNamespace(backend=backend, _last_cmd=None)
    continue_from(fresh, SimpleNamespace(_last_cmd=[0.0] * 5 + [100.0]))
    assert fresh._last_cmd[5] == 18.9, "it was opening: do not open any further on our own"
    fresh = SimpleNamespace(backend=backend, _last_cmd=None)
    assert continue_from(fresh, SimpleNamespace(_last_cmd=None))._last_cmd is None, "the policy never moved"
    assert continue_from("anything", object()) == "anything"


@pytest.mark.parametrize(
    "claim, truth, ok, stopped_by",
    [(True, True, True, "task done"), (True, False, False, "not done"), (False, True, True, "task done"), (False, False, False, "gave up")],
)
def test_the_environment_overrules_what_a_supervisor_claims(claim, truth, ok, stopped_by):
    class Claims:
        name = "a VLA"

        def take_over(self, case):
            return SupervisorResult(ok=claim, stopped_by="" if claim else "gave up")

    out = supervise(EnvironmentDecides(Claims()), make_case(World([]), succeeded=lambda: truth))
    assert (out.ok, out.stopped_by) == (ok, stopped_by)


def test_after_a_safety_stop_nobody_asks_the_environment():
    class Stopped:
        name = "a VLA"

        def take_over(self, case):
            return SupervisorResult(ok=True, safety_stop=True, stopped_by="safety stop")

    out = supervise(EnvironmentDecides(Stopped()), make_case(World([]), succeeded=lambda: pytest.fail("the arm would move")))
    assert out.safety_stop and not out.ok


# --------------------------------------------------------------------------------------- load_supervisor
@pytest.fixture
def cfg():
    return load_config(paths.config_dir(), env=dict(NEBIUS))


def never(_cfg):
    pytest.fail("the LLM must not be built before a takeover starts")


@pytest.mark.parametrize("spec", [None, "", "none", " NONE ", "off"])
def test_no_supervisor(spec, cfg):
    assert load_supervisor(spec, cfg, never) is None


def test_auto_is_nemotron_with_its_default_reasoning_and_is_built_lazily(cfg):
    sup = load_supervisor("auto", cfg, never)
    assert isinstance(sup, LLMSupervisor) and isinstance(sup, Supervisor)
    assert sup.name == "Nemotron 3.5 Super VL via Nebius Token Factory" and sup.model_key == "nemotron_super_vl_nebius"
    assert sup.max_tokens is None, "a reasoning model keeps its large default"
    assert cfg.model(sup.model_key).reasoning_for("supervisor") == cfg.model(sup.model_key).reasoning_for("agent") == ("reasoning_effort", "low")
    assert cfg.model("nemotron_super_vl_nebius:none").reasoning_for("supervisor") == ("reasoning_effort", "none")


def test_the_llm_is_built_once_with_the_right_role_when_a_takeover_starts(cfg):
    built = []
    llm = ScriptedLLM([reply(first("s.look()"))], repeat_last=True)

    def make_llm(own):
        built.append(own)
        return llm

    sup = load_supervisor("claude_sonnet", load_config(paths.config_dir(), env={"ANTHROPIC_API_KEY": "x"}), make_llm)
    assert built == [] and sup.max_tokens == 2000
    for _ in range(2):
        assert supervise(sup, make_case(World([Step(in_bowl=True)]))).ok
    assert len(built) == 1 and built[0].resolve_role("supervisor") == "claude_sonnet" and built[0].strict
    assert built[0].resolve_role("coder") == "nemotron_super_vl_nebius"


def test_a_named_model_is_strict_and_auto_may_fall_back(cfg):
    only_nvidia = load_config(paths.config_dir(), env={"NVIDIA_API_KEY": "x"})
    sup = load_supervisor("auto", only_nvidia, never)
    assert sup.model_key == "nemotron_super_vl_nvidia" and "NVIDIA" in sup.name, "the operator sees who really helps"
    with pytest.raises(SupervisorKeyMissing) as missing:
        load_supervisor("nemotron_super_vl_nebius", only_nvidia, never)
    assert missing.value.key_env == "NEBIUS_API_KEY" and isinstance(missing.value, ConfigError)
    with pytest.raises(SupervisorKeyMissing, match="NEBIUS_API_KEY is not set"):
        load_supervisor("auto", load_config(paths.config_dir(), env={}), never)


def test_a_reasoning_suffix_and_the_environment_variable(cfg):
    assert load_supervisor("nemotron_super_vl_nebius:none", cfg, never).name.endswith("(reasoning none)")
    by_env = load_config(paths.config_dir(), env={**NEBIUS, "CAAP_SUPERVISOR": "kimi_k31_pro_nebius"})
    assert load_supervisor("auto", by_env, never).model_key == "kimi_k31_pro_nebius"
    assert by_env.resolve_role("agent") == "nemotron_super_vl_nebius"


def test_a_models_yaml_without_the_role_uses_the_agents_model(tmp_path):
    text = (paths.config_dir() / "models.yaml").read_text(encoding="utf-8")
    (tmp_path / "models.yaml").write_text("\n".join(ln for ln in text.splitlines() if not ln.startswith("  supervisor:")), encoding="utf-8")
    old = load_config(tmp_path, env={**NEBIUS, "CAAP_AGENT": "kimi_k31_pro_nebius"})
    assert "supervisor" not in old.defaults
    assert old.resolve_role("supervisor") == "nemotron_super_vl_nebius", "the YAML default, not somebody's CAAP_AGENT"


@pytest.mark.parametrize("spec", ["nemotron", "gpt5", "no_such_module:make", "nemotron_super_vl_nebus:none"])
def test_unknown_supervisors_are_clear_errors(spec, cfg):
    with pytest.raises(SupervisorError) as bad:
        load_supervisor(spec, cfg, never)
    assert spec in str(bad.value) and isinstance(bad.value, ConfigError) and not isinstance(bad.value, SupervisorKeyMissing)


PLUGIN = """
from caap.supervisor_types import SupervisorResult

class Vla:
    name = "my VLA"
    def __init__(self, cfg): self.cfg = cfg
    def take_over(self, case):
        case.backend.in_bowl = True
        return SupervisorResult(ok=False, turns=1, diagnosis="it needed a better grasp")

class Nested:
    make = Vla

def broken(cfg): raise RuntimeError("no weights")
def nothing(cfg): return None
value = 3
"""


def test_a_plug_in_from_the_working_directory(tmp_path, monkeypatch, cfg):
    (tmp_path / "my_vla_plugin.py").write_text(PLUGIN, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.path", [p for p in __import__("sys").path if p])
    sup = load_supervisor("my_vla_plugin:Vla", cfg, never)
    assert sup.name == "my VLA" and sup.inner.cfg is cfg
    world = World([])
    out = supervise(sup, make_case(world))
    assert out.ok and out.stopped_by == "task done" and out.diagnosis == "it needed a better grasp", "the environment says so"
    assert load_supervisor("my_vla_plugin:Nested.make", cfg, never).name == "my VLA"
    for spec, text in (("broken", "no weights"), ("nothing", "no `name` and `take_over"), ("value", "no function"), ("gone", "no function"), ("", "no function")):
        with pytest.raises(SupervisorError, match=text):
            load_supervisor(f"my_vla_plugin:{spec}", cfg, never)


def test_the_stub_model_gives_up_instead_of_sending_a_policy(cfg):
    sup = load_supervisor("stub", cfg, lambda own: LLM(own, sleep=lambda s: None))
    out = supervise(sup, make_case(World([])))
    assert not out.ok and out.stopped_by == "gave up" and out.turns == 1 and out.usd == 0.0
    assert math.isfinite(out.llm_s)
