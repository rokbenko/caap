import io
import json
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from caap import doctor
from caap.cli import app
from caap.commands import setup_cmds
from caap.commands.setup_cmds import render_doctor
from caap.config import load_config
from caap.doctor import GROUPS, ROBOT, run_checks, summarize
from caap.llm import LLM
from caap.paths import config_dir
from caap.types import CheckResult

REPO_CONFIG = config_dir()  # a copy with nothing taught, see conftest.py
KEYS = {"NEBIUS_API_KEY": "k-nebius", "NVIDIA_API_KEY": "k-nvidia"}
NO_KEYS = {k: "" for k in ("NEBIUS_API_KEY", "NVIDIA_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")}
ENV_CLEAN = {
    **NO_KEYS,
    **{f"CAAP_{r}": "" for r in ("CODER", "JUDGE", "FAST", "AGENT", "CODER_ALT", "FALLBACK")},
}


class HTTPError(Exception):
    def __init__(self, status):
        super().__init__(f"Error code: {status}")
        self.status_code = status


def reply(text, tin=100, tout=50, reasoning=0):
    message = SimpleNamespace(content=text)
    usage = SimpleNamespace(
        prompt_tokens=tin,
        completion_tokens=tout,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=reasoning),
        prompt_tokens_details=None,
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=usage)


class FakeClient:
    """A stand-in for openai.OpenAI that replays a script and records the requests."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def cfg(env=None):
    return load_config(REPO_CONFIG, env={**(env or {})})


def by_name(results, name):
    (row,) = [r for r in results if r.name == name]
    return row


@pytest.fixture()
def assets(tmp_path, monkeypatch):
    """A fake assets/ and policies/ so the Simulation group passes."""
    (tmp_path / "assets" / "so101").mkdir(parents=True)
    (tmp_path / "assets" / "so101" / "so101.xml").write_text("<mujoco/>", encoding="utf-8")
    (tmp_path / "assets" / "scene_pick_place.xml").write_text("<mujoco/>", encoding="utf-8")
    (tmp_path / "policies").mkdir()
    (tmp_path / "policies" / "seed_policy.py").write_text("PARAMS = {}\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "assets_dir", lambda: tmp_path / "assets")
    monkeypatch.setattr(doctor, "policies_dir", lambda: tmp_path / "policies")
    return tmp_path


def catalog(**overrides):
    def entry(model_id, price_in, price_out, status="active", deprecated=False):
        return {
            "name": model_id.split("/")[-1],
            "status": status,
            "flavors": [
                {
                    "model_id": model_id,
                    "input_price_per_million_tokens": price_in,
                    "output_price_per_million_tokens": price_out,
                    "deprecated": deprecated,
                }
            ],
        }

    entries = {
        "nvidia/Nemotron-3.5-Super-VL": entry("nvidia/Nemotron-3.5-Super-VL", 0.3, 0.9),
        "nvidia/Nemotron-3_5-Lightning": entry("nvidia/Nemotron-3_5-Lightning", 0.06, 0.24),
        "moonshotai/Kimi-K3.1-Pro": entry("moonshotai/Kimi-K3.1-Pro", 2, 10),
    }
    entries.update(overrides)
    return json.dumps([e for e in entries.values() if e is not None])


def make_fetch(catalog_body=None, key_status=200, calls=None, catalog_status=200):
    def fetch(url, headers, timeout):
        if calls is not None:
            calls.append((url, dict(headers), timeout))
        if "models_info" in url:
            if catalog_body is None:
                raise urllib.error.URLError("no route to host")
            return catalog_status, catalog_body
        if isinstance(key_status, Exception):
            raise key_status
        return key_status, "{}"

    return fetch


# ---------------------------------------------------------------------------------------- System
def test_groups_and_statuses_are_well_formed():
    results = run_checks(True, cfg=cfg(KEYS), hardware=False)
    assert all(isinstance(r, CheckResult) for r in results)
    assert {r.status for r in results} <= {"pass", "warn", "fail"}
    seen = list(dict.fromkeys(r.group for r in results))
    assert seen == list(GROUPS)
    assert sum(summarize(results).values()) == len(results)


def test_system_checks_python_and_packages():
    results = run_checks(True, cfg=cfg(KEYS), hardware=False)
    assert by_name(results, "Python").status == "pass"
    for dist in ("mujoco", "numpy", "openai", "PyYAML", "python-dotenv", "rich", "typer"):
        row = by_name(results, dist)
        assert row.status == "pass" and row.detail, dist


def test_missing_package_fails_with_the_install_hint(monkeypatch):
    monkeypatch.setattr(doctor, "PACKAGES", (("no_such_package_xyz", "no-such-package"),))
    row = by_name(run_checks(True, cfg=cfg(KEYS), hardware=False), "no-such-package")
    assert row.status == "fail" and "no_such_package_xyz" in row.detail and "uv pip install -e ." in row.hint


def test_old_python_fails(monkeypatch):
    old = SimpleNamespace(major=3, minor=11, micro=8)
    monkeypatch.setattr(doctor, "sys", SimpleNamespace(version_info=old, executable="python"))
    row = by_name(doctor._check_system(), "Python")
    assert row.status == "fail" and "3.12" in row.detail and "uv venv -p 3.12" in row.hint


def test_lerobot_is_optional(monkeypatch):
    monkeypatch.setattr(doctor, "_find_spec", lambda name: None)
    row = by_name(doctor._check_system(), "lerobot")
    assert row.status == "warn" and "optional" in row.detail and ".[real]" in row.hint
    monkeypatch.setattr(doctor, "_find_spec", lambda name: object())
    assert by_name(doctor._check_system(), "lerobot").status == "pass"


# ------------------------------------------------------------------------------- Robot and camera
def test_hardware_rows_come_from_the_injected_probe():
    rows = [CheckResult(ROBOT, "Serial port", "pass", "COM3"), CheckResult(ROBOT, "Camera", "fail", "no frame", "replug it")]
    results = run_checks(True, cfg=cfg(KEYS), hardware=lambda: rows)
    assert [r for r in results if r.group == ROBOT] == rows


def test_hardware_is_skipped_by_default_in_tests_and_by_flag(monkeypatch):
    called = []
    monkeypatch.setattr(doctor, "_hardware_checks", lambda: called.append(1) or [])
    (row,) = [r for r in run_checks(True, cfg=cfg(KEYS)) if r.group == ROBOT]
    assert row.status == "warn" and "skipped" in row.detail and not called, "never touch hardware under pytest"
    (row,) = [r for r in run_checks(True, cfg=cfg(KEYS), hardware=False) if r.group == ROBOT]
    assert "skipped" in row.detail


def test_missing_hwcheck_module_is_a_warning(monkeypatch):
    monkeypatch.setitem(sys.modules, "caap.hwcheck", None)  # makes the import fail
    (row,) = doctor._hardware_checks()
    assert row.status == "warn" and row.detail == "hardware checks not installed"


def test_hwcheck_module_is_called_when_present(monkeypatch):
    fake = SimpleNamespace(check_hardware=lambda: [CheckResult(ROBOT, "Motors", "pass", "6 of 6")])
    monkeypatch.setitem(sys.modules, "caap.hwcheck", fake)
    assert doctor._hardware_checks() == [CheckResult(ROBOT, "Motors", "pass", "6 of 6")]


def test_crashing_or_odd_probes_do_not_hide_the_other_checks():
    def crash():
        raise RuntimeError("port is busy")

    results = run_checks(True, cfg=cfg(KEYS), hardware=crash)
    row = [r for r in results if r.group == ROBOT][0]
    assert row.status == "fail" and "RuntimeError: port is busy" in row.detail
    assert by_name(results, "Python").status == "pass"
    odd = run_checks(True, cfg=cfg(KEYS), hardware=lambda: [{"name": "Camera", "status": "pass", "extra": 1}])
    assert [r for r in odd if r.group == ROBOT] == [CheckResult(ROBOT, "Camera", "pass")]


# ----------------------------------------------------------------------------------- Models and keys
def test_roles_resolve_and_are_described():
    results = run_checks(True, cfg=cfg(KEYS), hardware=False)
    coder = by_name(results, "Role coder")
    assert coder.status == "pass"
    assert coder.detail == "Nemotron 3.5 Super VL via Nebius Token Factory [nemotron_super_vl_nebius]"
    assert "Kimi K3.1 Pro" in by_name(results, "Role coder_alt").detail
    assert "Lightning" in by_name(results, "Role fast").detail


def test_a_bad_role_override_is_a_failure_with_a_hint():
    results = run_checks(True, cfg=cfg({**KEYS, "CAAP_CODER": "nemotron_nope"}), hardware=False)
    row = by_name(results, "Role coder")
    assert row.status == "fail" and "unknown model key" in row.detail and "CAAP_CODER" in row.hint


def test_provider_keys_are_warnings_never_failures():
    results = run_checks(True, cfg=cfg(), hardware=False)
    nebius = by_name(results, "Nebius Token Factory key")
    assert nebius.status == "warn" and nebius.detail == "NEBIUS_API_KEY is not set"
    assert nebius.hint == "Add NEBIUS_API_KEY=... to .env (see .env.example)"
    assert by_name(results, "Fallback chain").status == "warn"
    with_keys = run_checks(True, cfg=cfg(KEYS), hardware=False)
    assert by_name(with_keys, "Nebius Token Factory key").status == "pass"
    chain = by_name(with_keys, "Fallback chain")
    assert chain.status == "pass" and "(3 of 3 have a key)" in chain.detail
    assert "k-nebius" not in str([r.detail for r in with_keys]), "keys are never printed"


def test_the_stub_needs_no_key():
    results = run_checks(True, cfg=cfg({"CAAP_CODER": "stub", "CAAP_JUDGE": "stub"}), hardware=False)
    assert by_name(results, "the offline stub key").status == "pass"


def test_offline_skips_the_network():
    calls = []
    results = run_checks(True, cfg=cfg(KEYS), hardware=False, fetch=make_fetch(catalog(), calls=calls))
    assert not calls
    assert by_name(results, "Network checks").detail == "skipped (--offline)"


def test_tests_never_reach_the_network_by_themselves():
    results = run_checks(False, cfg=cfg(KEYS), hardware=False)  # no fetch injected, running under pytest
    assert "skipped" in by_name(results, "Network checks").detail


def test_network_checks_with_a_healthy_catalog():
    calls = []
    results = run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch(catalog(), calls=calls))
    assert by_name(results, "Nebius Token Factory API").detail == "key accepted (HTTP 200)"
    assert by_name(results, "NVIDIA build.nvidia.com API").status == "pass"
    sup = by_name(results, "Nebius catalog: nvidia/Nemotron-3.5-Super-VL")
    assert sup.status == "pass" and sup.detail == "active; $0.30 in / $0.90 out per 1M tokens"
    assert by_name(results, "Nebius catalog: nvidia/Nemotron-3_5-Lightning").status == "pass"
    assert by_name(results, "Nebius catalog: moonshotai/Kimi-K3.1-Pro").status == "pass"
    urls = [c[0] for c in calls]
    assert "https://api.tokenfactory.nebius.com/v1/models" in urls and doctor.CATALOG_URL in urls
    auth = [c[1].get("Authorization") for c in calls if c[0].endswith("/v1/models")]
    assert "Bearer k-nebius" in auth and all(c[2] <= 5 for c in calls), "short timeouts"
    assert not any(c[1] for c in calls if "models_info" in c[0]), "the public catalog is fetched without a key"


def test_catalog_problems_are_warnings():
    body = catalog(
        **{
            "nvidia/Nemotron-3.5-Super-VL": {"name": "x", "status": "error", "flavors": [{"model_id": "nvidia/Nemotron-3.5-Super-VL", "input_price_per_million_tokens": 0.3, "output_price_per_million_tokens": 0.9}]},
            "moonshotai/Kimi-K3.1-Pro": {"name": "k", "status": "active", "flavors": [{"model_id": "moonshotai/Kimi-K3.1-Pro", "input_price_per_million_tokens": 3, "output_price_per_million_tokens": 10}]},
            "nvidia/Nemotron-3_5-Lightning": None,
        }
    )
    results = run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch(body))
    down = by_name(results, "Nebius catalog: nvidia/Nemotron-3.5-Super-VL")
    assert down.status == "warn" and "status error" in down.detail and "fallback chain" in down.hint
    price = by_name(results, "Nebius catalog: moonshotai/Kimi-K3.1-Pro")
    assert price.status == "warn" and "models.yaml says $2.00/$10.00" in price.detail and "catalog says $3.00/$10.00" in price.detail
    gone = by_name(results, "Nebius catalog: nvidia/Nemotron-3_5-Lightning")
    assert gone.status == "warn" and "not listed" in gone.detail


def test_deprecated_models_are_flagged():
    body = catalog(**{"nvidia/Nemotron-3.5-Super-VL": {"name": "x", "status": "active", "flavors": [{"model_id": "nvidia/Nemotron-3.5-Super-VL", "deprecated": True}]}})
    row = by_name(run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch(body)), "Nebius catalog: nvidia/Nemotron-3.5-Super-VL")
    assert row.status == "warn" and row.detail.startswith("deprecated")


def test_unreachable_network_is_a_warning_not_a_failure():
    results = run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch(None, key_status=OSError("timed out")))
    assert by_name(results, "Nebius Token Factory API").status == "warn"
    assert by_name(results, "Nebius catalog").status == "warn"
    assert summarize(results)["fail"] == 0 or all(r.group == "Simulation" for r in results if r.status == "fail")


def test_a_rejected_key_is_a_failure():
    results = run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch(catalog(), key_status=401))
    row = by_name(results, "Nebius Token Factory API")
    assert row.status == "fail" and "HTTP 401" in row.detail and "NEBIUS_API_KEY" in row.hint
    assert by_name(run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch(catalog(), key_status=404)), "Nebius Token Factory API").status == "warn"


def test_no_key_means_no_authenticated_call():
    calls = []
    run_checks(False, cfg=cfg(), hardware=False, fetch=make_fetch(catalog(), calls=calls))
    assert [c[0] for c in calls] == [doctor.CATALOG_URL]


def test_catalog_with_other_shapes_and_garbage():
    assert doctor._catalog_entries(json.dumps({"models": [{"status": "active", "flavors": [{"model_id": "A/B"}]}]})).keys() == {"a/b"}
    assert doctor._catalog_entries("[]") == {}
    with pytest.raises(ValueError):
        doctor._catalog_entries("<html>")
    row = by_name(run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch("<html>oops")), "Nebius catalog")
    assert row.status == "warn" and "could not read" in row.detail
    row = by_name(run_checks(False, cfg=cfg(KEYS), hardware=False, fetch=make_fetch("{}", catalog_status=503)), "Nebius catalog")
    assert row.status == "warn" and "HTTP 503" in row.detail


def test_a_broken_config_is_reported_not_raised(tmp_path):
    results = run_checks(True, config_dir=tmp_path / "nowhere", hardware=False)
    row = by_name(results, "Configuration")
    assert row.status == "fail" and "not found" in row.detail
    assert by_name(results, "Python").status == "pass", "the other groups still run"


# --------------------------------------------------------------------------------------- Simulation
def test_simulation_group(assets):
    results = [r for r in run_checks(True, cfg=cfg(KEYS), hardware=False) if r.group == "Simulation"]
    names = {r.name: r for r in results}
    assert names["MuJoCo"].status == "pass" and "compiled and stepped" in names["MuJoCo"].detail
    assert names["SO-101 model"].status == "pass" and names["Pick-and-place scene"].status == "pass"
    assert names["Seed policy"].status == "pass"


def test_missing_assets_fail_and_missing_extras_warn(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "assets_dir", lambda: tmp_path / "assets")
    monkeypatch.setattr(doctor, "policies_dir", lambda: tmp_path / "policies")
    names = {r.name: r for r in doctor._check_simulation()}
    assert names["SO-101 model"].status == "fail" and "Menagerie" in names["SO-101 model"].hint
    assert names["Pick-and-place scene"].status == "warn" and names["Seed policy"].status == "warn"


# ---------------------------------------------------------------------------------------- rendering
def render(results, **kw) -> str:
    buffer = io.StringIO()
    console = Console(file=buffer, width=110, force_terminal=False, highlight=False)
    render_doctor(results, console=console, **kw)
    return buffer.getvalue()


def test_render_doctor_table():
    results = [
        CheckResult("System", "Python", "pass", "3.12.12"),
        CheckResult("Models and keys", "Role coder", "pass", "Nemotron [nemotron_super_vl_nebius]"),
        CheckResult("Models and keys", "Nebius key", "warn", "NEBIUS_API_KEY is not set", "Add it to .env"),
        CheckResult("Simulation", "SO-101 model", "fail", "missing", "Copy the assets"),
        CheckResult("Extra group", "Thing", "pass", "ok"),
    ]
    text = render(results)
    for must in ("System", "Models and keys", "Simulation", "Extra group", "OK", "WARN", "FAIL", "Python"):
        assert must in text
    assert "[nemotron_super_vl_nebius]" in text, "square brackets are not Rich markup here"
    assert "Next steps" in text and "Nebius key: Add it to .env" in text and "SO-101 model: Copy the assets" in text
    assert text.rstrip().endswith("3 passed, 1 warnings, 1 failed")


def test_render_doctor_plain(capsys):
    render_doctor([CheckResult("System", "Python", "pass", "3.12"), CheckResult("System", "lerobot", "warn", "", "install it")], plain=True)
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "System" and out[1] == "  [OK  ] Python: 3.12" and out[2] == "  [WARN] lerobot"
    assert "  lerobot: install it" in out and out[-1] == "1 passed, 1 warnings, 0 failed"


# ---------------------------------------------------------------------------------------------- CLI
runner = CliRunner()


def test_doctor_json_lines_and_exit_code_with_missing_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "assets_dir", lambda: tmp_path / "assets")
    result = runner.invoke(app, ["doctor", "--offline", "--json"], env=ENV_CLEAN)
    lines = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    checks = [d for d in lines if d["type"] == "check"]
    assert {"group", "name", "status", "detail", "hint"} <= set(checks[0])
    assert lines[-1]["type"] == "summary" and lines[-1]["fail"] >= 1
    assert result.exit_code == 1, "any FAIL makes the exit code 1"


def test_doctor_exit_zero_when_only_warnings(assets):
    result = runner.invoke(app, ["doctor", "--offline"], env=ENV_CLEAN)
    assert result.exit_code == 0, result.output
    assert "Models and keys" in result.output and "WARN" in result.output and "Next steps" in result.output


def test_doctor_global_json_and_plain_flags(assets):
    result = runner.invoke(app, ["--json", "doctor", "--offline"], env=ENV_CLEAN)
    assert result.exit_code == 0 and json.loads(result.stdout.splitlines()[0])["type"] == "check"
    plain = runner.invoke(app, ["--ui", "plain", "doctor", "--offline"], env=ENV_CLEAN)
    assert plain.exit_code == 0 and "[OK  ] Python" in plain.output


def test_doctor_online_under_pytest_still_makes_no_calls(assets):
    result = runner.invoke(app, ["doctor"], env={**ENV_CLEAN, **KEYS})
    assert result.exit_code == 0 and "skipped" in result.output


def test_ping_with_the_stub_needs_no_key_or_network():
    result = runner.invoke(app, ["ping", "--model", "stub"], env=ENV_CLEAN)
    assert result.exit_code == 0, result.output
    for must in ("Model", "Stub model", "Latency", "Tokens", "Cost", "$0.000000", "Reply"):
        assert must in result.output
    data = json.loads(runner.invoke(app, ["ping", "--model", "stub", "--json"], env=ENV_CLEAN).stdout)
    assert data["model_key"] == "stub" and data["usd"] == 0.0 and data["text"].startswith("CHANGES:")
    assert data["tokens_in"] == 0 and data["role"] == "coder"


def test_ping_without_a_key_exits_4_with_a_hint():
    result = runner.invoke(app, ["ping", "--role", "coder"], env=ENV_CLEAN)
    assert result.exit_code == 4
    assert "NEBIUS_API_KEY is not set" in result.output and "caap doctor" in result.output


def test_ping_usage_errors_exit_2(tmp_path):
    assert runner.invoke(app, ["ping", "--model", "nope"], env=ENV_CLEAN).exit_code == 2
    assert runner.invoke(app, ["ping", "--role", "wizard"], env=ENV_CLEAN).exit_code == 2
    missing = runner.invoke(app, ["ping", "--model", "stub", "--image", str(tmp_path / "x.png")], env=ENV_CLEAN)
    assert missing.exit_code == 2 and "image not found" in missing.output


def test_ping_prints_model_latency_tokens_and_cost(monkeypatch):
    client = FakeClient([reply("pong", tin=41, tout=12, reasoning=8)])
    monkeypatch.setattr(
        setup_cmds, "_make_llm", lambda c: LLM(c, client_factory=lambda provider, key: client, sleep=lambda s: None)
    )
    result = runner.invoke(app, ["ping", "--role", "judge"], env={**ENV_CLEAN, **KEYS})
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())  # Rich folds long lines at the terminal width
    assert "Nemotron 3.5 Super VL via Nebius Token Factory (nvidia/Nemotron-3.5-Super-VL)" in flat
    assert "in 41, out 12 (of which reasoning 8)" in flat
    assert f"${(41 * 0.30 + 12 * 0.90) / 1e6:.6f}" in flat and "pong" in flat
    sent = client.requests[0]
    assert sent["extra_body"] == {"reasoning_effort": "none"}, "ping --role judge makes a judge-purpose call"
    assert sent["messages"][0]["content"] == "Reply with the single word: pong"


def test_ping_sends_an_image_to_vision_models_only(tmp_path, monkeypatch):
    import numpy as np

    from caap.llm import encode_png

    png = tmp_path / "frame.png"
    png.write_bytes(encode_png(np.zeros((4, 4, 3), dtype=np.uint8)))
    client = FakeClient([reply("a black square"), reply("no idea")])
    monkeypatch.setattr(
        setup_cmds, "_make_llm", lambda c: LLM(c, client_factory=lambda provider, key: client, sleep=lambda s: None)
    )
    env = {**ENV_CLEAN, **KEYS}
    ok = runner.invoke(app, ["ping", "--image", str(png), "--json"], env=env)
    assert json.loads(ok.stdout)["image_sent"] is True
    assert client.requests[0]["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    blind = runner.invoke(app, ["ping", "--model", "nemotron_lightning_nebius", "--image", str(png)], env=env)
    assert "cannot read images: the image was dropped" in blind.output
    assert "data:image" not in str(client.requests[1])


def test_ping_is_strict_and_reports_the_requested_model(monkeypatch):
    client = FakeClient([HTTPError(500)] * 3)
    monkeypatch.setattr(
        setup_cmds, "_make_llm", lambda c: LLM(c, client_factory=lambda provider, key: client, sleep=lambda s: None)
    )
    result = runner.invoke(app, ["ping", "--model", "nemotron_super_vl_nebius"], env={**ENV_CLEAN, **KEYS})
    assert result.exit_code == 4 and len(client.requests) == 3, "no silent fallback to another model"
