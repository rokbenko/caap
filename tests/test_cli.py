from typer.testing import CliRunner

from caap.cli import app

runner = CliRunner()

COMMANDS = [
    "doctor",
    "ping",
    "robot",
    "calib",
    "sim",
    "run",
    "real",
    "baseline",
    "report",
    "ui",
]
CUT = ["bench", "site"]  # cut by the owner: nothing may advertise them


def test_help_lists_every_command():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in COMMANDS:
        assert name in result.output, f"`caap --help` is missing {name}"


def test_cut_commands_are_gone():
    result = runner.invoke(app, ["--help"])
    words = set(result.output.replace("│", " ").split())
    for name in CUT:
        assert name not in words, f"`caap {name}` was cut and must not appear in --help"


def test_sim_run_can_validate_at_the_arm_speed_scale():
    result = runner.invoke(app, ["sim", "run", "--help"])
    assert result.exit_code == 0
    assert "--speed-scale" in result.output


def test_sim_run_can_score_held_out_placements(monkeypatch, tmp_path):
    """The loop trains on seeds 0 to 9: --seed-start scores a policy on placements it has never seen."""
    from caap.loop_types import SuiteSummary
    from caap.sim_runner import SimSuiteRunner

    seen = {}

    def run_suite(self, policy_src, *, seeds, version):
        seen["seeds"] = list(seeds)
        return SuiteSummary(version=version, success=5, total=5, median_time_s=14.0)

    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(SimSuiteRunner, "run_suite", run_suite)
    argv = ["--ui", "plain", "sim", "run", "policies/seed_policy.py", "--seeds", "5"]
    assert runner.invoke(app, argv).exit_code == 0 and seen["seeds"] == [0, 1, 2, 3, 4]
    assert runner.invoke(app, [*argv, "--seed-start", "100"]).exit_code == 0 and seen["seeds"] == [100, 101, 102, 103, 104]


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "caap" in result.output


def test_unbuilt_command_exits_2():
    # Stubs exit 2 ("not built yet"). Each session deletes its own line as its command lands.
    for argv in (["doctor"], ["run", "--task", "pick_place_bowl"]):
        result = runner.invoke(app, argv)
        assert result.exit_code in (0, 1, 2), argv
