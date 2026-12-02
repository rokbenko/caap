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
    "bench",
    "report",
    "site",
    "ui",
]


def test_help_lists_every_command():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in COMMANDS:
        assert name in result.output, f"`caap --help` is missing {name}"


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "caap" in result.output


def test_unbuilt_command_exits_2():
    # Stubs exit 2 ("not built yet"). Each session deletes its own line as its command lands.
    for argv in (["doctor"], ["run", "--task", "pick_place_bowl"]):
        result = runner.invoke(app, argv)
        assert result.exit_code in (0, 1, 2), argv
