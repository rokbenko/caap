"""One module per owner; each exposes register(app). Only the main session edits this list."""

from __future__ import annotations

import typer


def register_all(app: typer.Typer) -> None:
    from caap.commands import (
        agent_cmds,
        loop_cmds,
        report_cmds,
        robot_cmds,
        setup_cmds,
        sim_cmds,
        ui_cmds,
    )

    for module in (
        setup_cmds,  # S1: doctor, ping
        robot_cmds,  # S3: robot, calib, real
        sim_cmds,  # S2: sim
        loop_cmds,  # M:  run
        agent_cmds,  # S1: baseline, bench
        report_cmds,  # S5: report, site
        ui_cmds,  # S5: ui
    ):
        module.register(app)
