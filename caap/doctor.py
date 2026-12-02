"""`caap doctor`: environment checks, grouped like the four panels the UI renders.

    results = run_checks(offline=False)       # -> list[caap.types.CheckResult]

Library code: nothing is printed here (see render_doctor in commands/setup_cmds.py). Hardware and
network are touched only when the caller allows it: `offline=True` skips the network, and
CAAP_NO_HARDWARE / CAAP_OFFLINE or a running pytest skip both unless a test injects its own."""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any, Callable, Iterable

from caap.config import Config, ConfigError, load_config
from caap.paths import assets_dir, policies_dir
from caap.types import CheckResult

CATALOG_URL = "https://tokenfactory.nebius.com/api/public/models_info"
NETWORK_TIMEOUT_S = 5.0

SYSTEM = "System"
ROBOT = "Robot and camera"
MODELS = "Models and keys"
SIMULATION = "Simulation"
GROUPS: tuple[str, ...] = (SYSTEM, ROBOT, MODELS, SIMULATION)

ROLES_CHECKED: tuple[str, ...] = ("coder", "judge", "fast", "agent", "supervisor", "coder_alt")
PACKAGES: tuple[tuple[str, str], ...] = (  # (import name, distribution name)
    ("mujoco", "mujoco"),
    ("numpy", "numpy"),
    ("openai", "openai"),
    ("yaml", "PyYAML"),
    ("dotenv", "python-dotenv"),
    ("rich", "rich"),
    ("typer", "typer"),
)

_find_spec = importlib.util.find_spec  # tests replace this; it never imports the package

Fetch = Callable[[str, dict[str, str], float], "tuple[int, str]"]
"""fetch(url, headers, timeout_s) -> (http status, body text); raises OSError when unreachable."""


def _ok(group: str, name: str, detail: str = "") -> CheckResult:
    return CheckResult(group, name, "pass", detail)


def _warn(group: str, name: str, detail: str, hint: str = "") -> CheckResult:
    return CheckResult(group, name, "warn", detail, hint)


def _fail(group: str, name: str, detail: str, hint: str = "") -> CheckResult:
    return CheckResult(group, name, "fail", detail, hint)


def summarize(results: Iterable[CheckResult]) -> dict[str, int]:
    counts = {"pass": 0, "warn": 0, "fail": 0}
    for r in results:
        counts[r.status] += 1
    return counts


def _env_flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def _under_pytest() -> bool:
    return "PYTEST_CURRENT_TEST" in os.environ


# --------------------------------------------------------------------------------------------- entry
def run_checks(
    offline: bool = False,
    *,
    cfg: Config | None = None,
    config_dir: str | os.PathLike[str] | None = None,
    hardware: Callable[[], list[CheckResult]] | bool | None = None,
    fetch: Fetch | None = None,
) -> list[CheckResult]:
    """Run every check and return the rows, grouped in the order of GROUPS.

    `hardware`: None = call caap.hwcheck.check_hardware() when it exists (skipped by
    CAAP_NO_HARDWARE and under pytest), False = skip, a callable = use it instead.
    `fetch`: replaces the HTTP client (tests); when given, network checks run even under pytest."""
    results: list[CheckResult] = []
    results += _check_system()
    results += _check_robot(hardware)
    try:
        cfg = cfg or load_config(config_dir)
    except ConfigError as exc:
        results.append(_fail(MODELS, "Configuration", str(exc), "Fix config/models.yaml or pass --config-dir"))
    else:
        results += _check_models(cfg, offline, fetch)
    results += _check_simulation()
    return results


# -------------------------------------------------------------------------------------------- System
def _version_of(dist: str) -> str:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return "unknown version"


def _check_system() -> list[CheckResult]:
    rows: list[CheckResult] = []
    v = sys.version_info
    version = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) >= (3, 12):
        rows.append(_ok(SYSTEM, "Python", f"{version} at {sys.executable}"))
    else:
        rows.append(_fail(SYSTEM, "Python", f"{version}; CaaP needs 3.12 or newer", "Create the venv with: uv venv -p 3.12"))
    for module, dist in PACKAGES:
        try:
            importlib.import_module(module)
        except Exception as exc:  # noqa: BLE001 - a broken install can raise anything (DLL errors)
            rows.append(
                _fail(SYSTEM, dist, f"cannot import {module}: {type(exc).__name__}: {exc}", "Install the project: uv pip install -e .")
            )
        else:
            rows.append(_ok(SYSTEM, dist, _version_of(dist)))
    if _find_spec("lerobot") is None:
        rows.append(_warn(SYSTEM, "lerobot", "not installed (optional: only the real arm needs it)", "uv pip install -e .[real]"))
    else:
        rows.append(_ok(SYSTEM, "lerobot", _version_of("lerobot") + " (optional, real arm)"))
    return rows


# ----------------------------------------------------------------------------------- Robot and camera
def _hardware_checks() -> list[CheckResult]:
    """S3's caap.hwcheck.check_hardware(): serial port, motors, camera, calibration."""
    try:
        module = importlib.import_module("caap.hwcheck")
    except ImportError:
        return [_warn(ROBOT, "Hardware checks", "hardware checks not installed", "Merge the robot session's caap/hwcheck.py")]
    return list(module.check_hardware())


def _check_robot(hardware: Callable[[], list[CheckResult]] | bool | None) -> list[CheckResult]:
    if hardware is False or (hardware is None and (_env_flag("CAAP_NO_HARDWARE") or _under_pytest())):
        return [_warn(ROBOT, "Hardware checks", "skipped (CAAP_NO_HARDWARE is set or this is a test run)", "Run `caap doctor` from a terminal to check the arm")]
    producer = hardware if callable(hardware) else _hardware_checks
    try:
        rows = list(producer())
    except Exception as exc:  # noqa: BLE001 - a crashing probe must not hide the other checks
        return [_fail(ROBOT, "Hardware checks", f"crashed: {type(exc).__name__}: {exc}", "Run `caap robot status` for details")]
    fixed: list[CheckResult] = []
    for row in rows:
        if isinstance(row, CheckResult):
            fixed.append(row)
        elif isinstance(row, dict):
            known = {k: v for k, v in row.items() if k in ("group", "name", "status", "detail", "hint")}
            fixed.append(CheckResult(**{"group": ROBOT, "name": "Hardware", "status": "warn", **known}))
    return fixed or [_warn(ROBOT, "Hardware checks", "the hardware probe returned no rows")]


# ------------------------------------------------------------------------------------ Models and keys
def _http_get(url: str, headers: dict[str, str], timeout_s: float) -> tuple[int, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "caap-doctor", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310 - fixed https URLs
            return response.status, response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:  # an HTTP status is an answer, not an outage
        return exc.code, exc.read().decode("utf-8", errors="replace")[:2000]


def _models_in_use(cfg: Config) -> dict[str, list[str]]:
    """model key -> the roles (and "fallback") that use it, in a stable order."""
    used: dict[str, list[str]] = {}
    for role in ROLES_CHECKED:
        try:
            used.setdefault(cfg.resolve_role(role), []).append(role)
        except ConfigError:
            pass
    try:
        for key in cfg.fallback_chain():
            used.setdefault(key, []).append("fallback")
    except ConfigError:
        pass
    return used


def _check_models(cfg: Config, offline: bool, fetch: Fetch | None) -> list[CheckResult]:
    rows: list[CheckResult] = []
    for role in ROLES_CHECKED:
        try:
            key = cfg.resolve_role(role)
            rows.append(_ok(MODELS, f"Role {role}", f"{cfg.describe_model(key)} [{key}]"))
        except ConfigError as exc:
            rows.append(_fail(MODELS, f"Role {role}", str(exc), f"Fix CAAP_{role.upper()} or defaults.{role} in config/models.yaml"))

    used = _models_in_use(cfg)
    providers: list[str] = []
    for key in used:
        provider = cfg.model(key).provider
        if provider not in providers:
            providers.append(provider)
    for provider in providers:
        spec = cfg.provider(provider)
        label = cfg.provider_display(provider)
        if not spec.needs_key:
            rows.append(_ok(MODELS, f"{label} key", "no key needed"))
        elif cfg.has_key(provider):
            rows.append(_ok(MODELS, f"{label} key", f"{spec.key_env} is set"))
        else:
            rows.append(_warn(MODELS, f"{label} key", f"{spec.key_env} is not set", f"Add {spec.key_env}=... to .env (see .env.example)"))

    try:
        chain = cfg.fallback_chain()
    except ConfigError as exc:
        rows.append(_fail(MODELS, "Fallback chain", str(exc), "Fix CAAP_FALLBACK or defaults.fallback_chain"))
    else:
        usable = [k for k in chain if cfg.has_key(cfg.model(k).provider)]
        text = " -> ".join(chain) or "empty"
        if len(usable) >= 2:
            rows.append(_ok(MODELS, "Fallback chain", f"{text} ({len(usable)} of {len(chain)} have a key)"))
        else:
            rows.append(_warn(MODELS, "Fallback chain", f"{text}: only {len(usable)} model(s) have a key, so there is no fallback", "Add a second provider key, for example NVIDIA_API_KEY"))

    rows += _check_network(cfg, used, providers, offline, fetch)
    return rows


def _check_network(
    cfg: Config, used: dict[str, list[str]], providers: list[str], offline: bool, fetch: Fetch | None
) -> list[CheckResult]:
    if offline:
        return [_ok(MODELS, "Network checks", "skipped (--offline)")]
    if fetch is None and (_env_flag("CAAP_OFFLINE") or _under_pytest()):
        return [_ok(MODELS, "Network checks", "skipped (CAAP_OFFLINE is set or this is a test run)")]
    get = fetch or _http_get
    rows: list[CheckResult] = []

    for provider in providers:  # does each key work? one cheap authenticated call per provider
        spec = cfg.provider(provider)
        key = cfg.api_key(provider)
        if not spec.base_url or not spec.needs_key or not key:
            continue
        label = cfg.provider_display(provider)
        try:
            status, _ = get(spec.base_url.rstrip("/") + "/models", {"Authorization": f"Bearer {key}"}, NETWORK_TIMEOUT_S)
        except (OSError, ValueError) as exc:
            rows.append(_warn(MODELS, f"{label} API", f"unreachable: {type(exc).__name__}: {exc}", "Check the network (hotspot?) and retry"))
            continue
        if 200 <= status < 300:
            rows.append(_ok(MODELS, f"{label} API", f"key accepted (HTTP {status})"))
        elif status in (401, 403):
            rows.append(_fail(MODELS, f"{label} API", f"key rejected (HTTP {status})", f"Create a new key and set {spec.key_env} in .env"))
        else:
            rows.append(_warn(MODELS, f"{label} API", f"could not verify the key (HTTP {status})", "Run `caap ping` to test a real call"))

    nebius_models = [cfg.model(k) for k in used if cfg.model(k).provider == "nebius"]
    if nebius_models:
        rows += _check_catalog(cfg, nebius_models, get)
    return rows


def _catalog_entries(body: str) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """model id (lower case) -> (catalog entry, flavor). Tolerates a list or a wrapped list."""
    data = json.loads(body)
    if isinstance(data, dict):
        data = next((v for v in data.values() if isinstance(v, list)), [])
    found: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict):
            continue
        for flavor in entry.get("flavors") or [{}]:
            model_id = flavor.get("model_id") or entry.get("model_id") or entry.get("id")
            if model_id:
                found[str(model_id).lower()] = (entry, flavor)
    return found


def _check_catalog(cfg: Config, models: list[Any], get: Fetch) -> list[CheckResult]:
    label = "Nebius catalog"
    try:
        status, body = get(CATALOG_URL, {}, NETWORK_TIMEOUT_S)
        if status != 200:
            return [_warn(MODELS, label, f"HTTP {status} from {CATALOG_URL}", "The catalog is a convenience check; `caap ping` tests a real call")]
        catalog = _catalog_entries(body)
    except (OSError, ValueError) as exc:
        return [_warn(MODELS, label, f"could not read the catalog: {type(exc).__name__}: {exc}", "Check the network (hotspot?) and retry")]

    rows: list[CheckResult] = []
    seen: set[str] = set()
    for spec in models:
        if spec.id in seen:
            continue
        seen.add(spec.id)
        name = f"{label}: {spec.id}"
        hit = catalog.get(spec.id.lower())
        if hit is None:
            rows.append(_warn(MODELS, name, "not listed in the Token Factory catalog", "Check the id in config/models.yaml"))
            continue
        entry, flavor = hit
        state = str(entry.get("status") or flavor.get("status") or "unknown")
        price_in = flavor.get("input_price_per_million_tokens")
        price_out = flavor.get("output_price_per_million_tokens")
        price = (
            f"${price_in:.2f} in / ${price_out:.2f} out per 1M tokens"
            if price_in is not None and price_out is not None
            else "price not listed"
        )
        if state != "active" or flavor.get("deprecated"):
            reason = "deprecated" if flavor.get("deprecated") else f"status {state}"
            rows.append(_warn(MODELS, name, f"{reason}; {price}", "Use CAAP_CODER=<another model> or rely on the fallback chain"))
        elif spec.priced and price_in is not None and price_out is not None and (
            abs(spec.price_in - price_in) > 1e-6 or abs(spec.price_out - price_out) > 1e-6
        ):
            rows.append(_warn(MODELS, name, f"active, but models.yaml says ${spec.price_in:.2f}/${spec.price_out:.2f} and the catalog says ${price_in:.2f}/${price_out:.2f}", "Update price_per_mtok in config/models.yaml: reported costs use it"))
        else:
            rows.append(_ok(MODELS, name, f"active; {price}"))
    return rows


# --------------------------------------------------------------------------------------- Simulation
def _check_simulation() -> list[CheckResult]:
    rows: list[CheckResult] = []
    try:
        import mujoco

        model = mujoco.MjModel.from_xml_string("<mujoco><worldbody><geom size='.1'/></worldbody></mujoco>")
        data = mujoco.MjData(model)
        mujoco.mj_step(model, data)
        rows.append(_ok(SIMULATION, "MuJoCo", f"{mujoco.__version__}: compiled and stepped a test model"))
    except Exception as exc:  # noqa: BLE001
        rows.append(_fail(SIMULATION, "MuJoCo", f"{type(exc).__name__}: {exc}", "Reinstall: uv pip install mujoco"))

    so101 = assets_dir() / "so101"
    xml = sorted(so101.glob("*.xml")) if so101.is_dir() else []
    if xml:
        rows.append(_ok(SIMULATION, "SO-101 model", f"assets/so101 ({len(xml)} xml files)"))
    else:
        rows.append(_fail(SIMULATION, "SO-101 model", "assets/so101 is missing or has no xml files", "Copy MuJoCo Menagerie robotstudio_so101 into assets/so101"))
    scene = assets_dir() / "scene_pick_place.xml"
    if scene.is_file():
        rows.append(_ok(SIMULATION, "Pick-and-place scene", "assets/scene_pick_place.xml"))
    else:
        rows.append(_warn(SIMULATION, "Pick-and-place scene", "assets/scene_pick_place.xml not found", "It comes with the simulation session; merge it"))
    seed = policies_dir() / "seed_policy.py"
    if seed.is_file():
        rows.append(_ok(SIMULATION, "Seed policy", "policies/seed_policy.py"))
    else:
        rows.append(_warn(SIMULATION, "Seed policy", "policies/seed_policy.py not found (the stub model uses it)", "It comes with the simulation session; merge it"))
    return rows
