"""Real jaws arrive later than their command. Found on the physical arm on 2 December 2026: after a grasp on
nothing is_holding() said yes, because the jaws were still closing, and the policy lifted and carried nothing."""

from __future__ import annotations

import pytest
from robot_fakes import START, make_backend, make_follower

from caap import kinematics as K
from caap.backend_sim import SimBackend
from caap.skills import JAWS_SETTLE_S, Skills, load_config


def arm(*, cube: bool, speed: float = 90.0):
    """The in-memory arm with a gripper that needs about a second to close (`speed` is 0 to 100 per second)."""
    follower = make_follower(dict(START, gripper=96.0))
    send = follower.send_action

    def slow_jaws(action):
        before = float(follower.positions["gripper"])
        sent = send(action)
        step = float(follower.positions["gripper"]) - before
        limit = speed * 0.02
        arrived = before + max(-limit, min(limit, step))
        follower.positions["gripper"] = max(30.0, arrived) if cube else arrived  # the cube keeps the jaws at 30
        return sent

    follower.send_action = slow_jaws
    backend, *_ = make_backend(follower)
    backend.connect()
    skills = Skills(backend, K.default(), load_config(), {name: list(START.values()) for name in ("home", "look", "bowl", "check")})
    return backend, skills


@pytest.fixture
def closing():
    made = []

    def build(**kw):
        backend, skills = arm(**kw)
        made.append(backend)
        return backend, skills

    yield build
    for backend in made:
        backend.close(rest=False)


def test_the_bug_closing_on_nothing_looked_like_holding(closing):
    _, skills = closing(cube=False)
    skills._settle_jaws = lambda: None  # what the skill did before
    assert skills.close_gripper() > 8.0, "the jaws are still on their way"
    assert skills.is_holding() is True, "and that looked like a cube"


def test_closing_on_nothing_is_not_holding(closing):
    _, skills = closing(cube=False)
    assert skills.close_gripper() < 5.0
    assert skills.is_holding() is False


def test_a_cube_is_squeezed_before_the_skill_returns(closing):
    _, skills = closing(cube=True)
    assert skills.close_gripper() == pytest.approx(30.0, abs=1.5)
    assert skills.is_holding() is True


def test_opening_waits_too(closing):
    backend, skills = closing(cube=False)
    skills.close_gripper()
    skills.open_gripper()
    assert float(backend.get_joints()["gripper"]) > 93.0, "the cube is free before the arm moves on"


def test_jaws_that_never_stand_still_do_not_hold_the_arm_for_ever(closing):
    backend, skills = closing(cube=False)
    backend.jaws_moving = lambda: True
    before = skills.telemetry()["wall_s"] or 0.0
    skills.close_gripper()
    assert (skills.telemetry()["wall_s"] or 0.0) - before <= JAWS_SETTLE_S + 1.2


def test_jaws_moving_needs_a_moment_of_watching(closing):
    backend, skills = closing(cube=False)
    backend._jaws.clear()
    assert backend.jaws_moving() is False, "nothing was commanded yet"
    skills._hold(0.04)
    assert backend.jaws_moving() is True, "two ticks are too few to say that they stand still"
    skills._hold(0.2)
    assert backend.jaws_moving() is False


def test_the_simulator_keeps_its_timing():
    assert not hasattr(SimBackend, "jaws_moving")


def test_a_squashed_paper_ball_counts_as_held_and_the_rest_opening_does_not():
    """Measured on the physical arm on 2 December 2026: firm paper between the jaws leaves them about 6 percent
    open, and the recorded rest pose reads 2.5 with nothing in them. The limit was 8 and missed the ball."""
    from caap.backend_real import gripper_holding

    assert gripper_holding(6.5, 0.0) is True
    assert gripper_holding(30.0, 0.0) is True, "a 3 cm cube"
    assert gripper_holding(2.5, 0.0) is False, "nothing in the jaws"
    assert gripper_holding(30.0, 60.0) is False, "not commanded shut"
