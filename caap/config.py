"""Configuration: config/*.yaml, `.env` and CAAP_* environment variables, in one object.

Precedence, highest first: CLI flag > CAAP_* environment variable > YAML > built-in default.
`.env` is loaded without overriding variables that are already set in the real environment.

    cfg = load_config()                       # config/ next to the package, or CAAP_CONFIG_DIR
    key = cfg.resolve_role("coder")           # "nemotron_super_vl_nebius"
    cfg.describe_model(key)                   # "Nemotron 3.5 Super VL via Nebius Token Factory"
    cfg.save_pose("home", arm)                # updates config/poses.yaml, keeping its comments

A model key may carry a reasoning suffix, "nemotron_super_vl_nebius:high": the same model with
that reasoning effort for every purpose (the bench row "control over behaviour").
"""

from __future__ import annotations

import difflib
import math
import os
import re
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from caap.paths import config_dir as default_config_dir
from caap.paths import repo_root
from caap.types import JOINTS, Arm

ROLES: tuple[str, ...] = ("coder", "judge", "fast", "agent", "supervisor", "coder_alt")
ROLE_STANDS_IN: dict[str, str] = {"supervisor": "agent"}
"""A models.yaml written before a role existed: use this role's YAML default instead."""
REASONING_PURPOSES: tuple[str, ...] = ("code", "judge", "agent", "supervisor")
DEFAULT_MAX_TOKENS = 8000
DEFAULT_TEMPERATURE = 0.2
DEFAULT_CONCURRENCY = 2

PROVIDER_DISPLAY: dict[str, str] = {
    "nebius": "Nebius Token Factory",
    "nvidia": "NVIDIA build.nvidia.com",
    "anthropic": "Anthropic API",
    "openai": "OpenAI API",
    "stub": "the offline stub",
}

MODEL_DISPLAY: dict[str, str] = {
    "nemotron_super_vl_nebius": "Nemotron 3.5 Super VL",
    "nemotron_super_vl_nvidia": "Nemotron 3.5 Super VL",
    "nemotron_lightning_nebius": "Nemotron 3.5 Lightning",
    "kimi_k31_pro_nebius": "Kimi K3.1 Pro",
    "deepseek_v41_flash_nebius": "DeepSeek V4.1 Flash",
    "claude_sonnet": "Claude Sonnet 5.5",
    "stub": "Stub model",
}

_ACRONYMS = {"vl", "gpt", "llm", "ai"}
_POSE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_POSES_LOCK = threading.Lock()
_POSES_HEADER = (
    "# Taught with `caap robot freedrive --name <NAME>` (torque off, hand-guide, press Enter).\n"
    "# Degrees in the order of caap.types.JOINTS; the gripper is 0-100. null = not taught yet.\n"
)


class ConfigError(ValueError):
    """Bad or missing configuration. The CLI reports it as a usage error (exit code 2)."""


class Node(dict):
    """A dict that also allows attribute access: cfg.so101.control.hz == cfg.so101["control"]["hz"]."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def _nodeify(obj: Any) -> Any:
    if isinstance(obj, dict):
        return Node({str(k): _nodeify(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [_nodeify(v) for v in obj]
    return obj


def _plain(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


# ------------------------------------------------------------------------------------- registry rows
@dataclass(frozen=True, eq=False)
class ModelSpec:
    """One row of config/models.yaml."""

    key: str
    provider: str
    id: str
    open_weights: bool = False
    vision: bool = False
    json_schema: bool = False  # True: send response_format json_schema; else instruct-and-parse
    reasoning: Mapping[str, Any] | None = None  # {param, code, judge, agent, honoured}
    send_temperature: bool = False  # off by default: the provider default is always accepted
    max_tokens_default: int = DEFAULT_MAX_TOKENS
    price_per_mtok: Mapping[str, float] | None = None  # {in, out, cached_in}; None = unknown
    context: int | None = None
    display: str = ""
    base_key: str = ""  # the registry key without a ":effort" suffix
    effort: str | None = None  # the suffix, if any

    @classmethod
    def from_dict(cls, key: str, data: Mapping[str, Any]) -> "ModelSpec":
        if not isinstance(data, Mapping) or "provider" not in data or "id" not in data:
            raise ConfigError(f"models.yaml: model {key!r} needs `provider` and `id`")
        reasoning = data.get("reasoning")
        if reasoning is not None and not isinstance(reasoning, Mapping):
            raise ConfigError(f"models.yaml: model {key!r}: `reasoning` must be a mapping or null")
        price = data.get("price_per_mtok")
        if price is not None and not isinstance(price, Mapping):
            raise ConfigError(f"models.yaml: model {key!r}: `price_per_mtok` must be a mapping or null")
        return cls(
            key=key,
            provider=str(data["provider"]),
            id=str(data["id"]),
            open_weights=bool(data.get("open_weights", False)),
            vision=bool(data.get("vision", False)),
            json_schema=data.get("json_schema") is True,
            reasoning=_coerce_reasoning(reasoning),
            send_temperature=bool(data.get("send_temperature", False)),
            max_tokens_default=int(data.get("max_tokens_default") or DEFAULT_MAX_TOKENS),
            price_per_mtok={str(k): float(v) for k, v in price.items()} if price else None,
            context=int(data["context"]) if data.get("context") else None,
            display=str(data.get("display") or ""),
            base_key=key,
        )

    @property
    def price_in(self) -> float | None:
        return self.price_per_mtok.get("in") if self.price_per_mtok else None

    @property
    def price_out(self) -> float | None:
        return self.price_per_mtok.get("out") if self.price_per_mtok else None

    @property
    def price_cached_in(self) -> float | None:
        return self.price_per_mtok.get("cached_in") if self.price_per_mtok else None

    @property
    def priced(self) -> bool:
        return self.price_in is not None and self.price_out is not None

    def reasoning_for(self, purpose: str) -> tuple[str, str] | None:
        """(request parameter, value) to send for this purpose, or None.

        Sent only when the model declares it. A purpose the model does not list (for example
        "speed") uses the model's "code" setting rather than the provider default, which on
        NVIDIA's host is the slowest one. The supervisor steers the arm live, like the agent, and
        uses the agent's setting (measured: no reasoning, no success)."""
        spec = self.reasoning
        if not spec or not spec.get("param"):
            return None
        value = spec.get(purpose)
        if value is None and purpose == "supervisor":
            value = spec.get("agent")
        if value is None and purpose not in REASONING_PURPOSES:
            value = spec.get("code")
        if value is None:
            return None
        return str(spec["param"]), str(value)


def _coerce_reasoning(reasoning: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not reasoning:
        return None
    out: dict[str, Any] = {}
    for k, v in reasoning.items():
        if v is False:  # YAML 1.1 turns a bare `off` into False
            v = "none"
        elif v is True:
            v = "high"
        out[str(k)] = v
    return out


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str | None
    key_env: str | None  # None: no key needed (stub, local servers)
    display: str = ""

    @property
    def needs_key(self) -> bool:
        return self.key_env is not None


@dataclass
class TaskSpec:
    """config/task_*.yaml. Works as attributes (task.text) and as a mapping (task["budgets"])."""

    name: str
    text: str
    objects: Node = field(default_factory=Node)
    scene: Node = field(default_factory=Node)
    success: Node = field(default_factory=Node)
    budgets: Node = field(default_factory=Node)
    raw: Node = field(default_factory=Node)

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)


# --------------------------------------------------------------------------------------------- Config
@dataclass
class Config:
    config_dir: Path
    models: dict[str, ModelSpec]
    providers: dict[str, ProviderSpec]
    defaults: Node
    so101: Node
    poses: Node
    camera: Node
    tasks: dict[str, TaskSpec]
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
    overrides: dict[str, str] = field(default_factory=dict)  # role -> model key (CLI flags)
    strict: bool = False  # True: never fall back to another model (bench, ping)
    _variants: dict[str, ModelSpec] = field(default_factory=dict, repr=False)

    # -- environment -----------------------------------------------------------------------
    def env_get(self, name: str, default: str | None = None) -> str | None:
        """An environment variable; empty and whitespace-only values count as unset."""
        value = (self.env.get(name) or "").strip()
        return value or default

    @property
    def max_concurrency(self) -> int:
        raw = self.env_get("CAAP_MAX_CONCURRENCY") or self.defaults.get("max_concurrency")
        try:
            return max(1, int(raw)) if raw is not None else DEFAULT_CONCURRENCY
        except (TypeError, ValueError):
            return DEFAULT_CONCURRENCY

    def with_overrides(
        self, roles: Mapping[str, str | None] | None = None, *, strict: bool | None = None
    ) -> "Config":
        """A copy with role overrides (the CLI flag layer) and/or strict mode."""
        merged = {**self.overrides, **{r: k for r, k in (roles or {}).items() if k}}
        return replace(self, overrides=merged, strict=self.strict if strict is None else strict)

    # -- models and roles ------------------------------------------------------------------
    def model(self, key: str) -> ModelSpec:
        """Look a model up by registry key; "key:effort" gives the same model at that effort."""
        key = (key or "").strip()
        if key in self.models:
            return self.models[key]
        if key in self._variants:
            return self._variants[key]
        base, _, effort = key.partition(":")
        if effort and base in self.models:
            spec = self.models[base]
            reasoning = dict(spec.reasoning or {"param": "reasoning_effort"})
            for purpose in REASONING_PURPOSES:
                reasoning[purpose] = effort
            variant = replace(spec, key=key, reasoning=reasoning, base_key=base, effort=effort)
            self._variants[key] = variant
            return variant
        hint = difflib.get_close_matches(base or key, list(self.models), n=3)
        extra = f" Did you mean: {', '.join(hint)}?" if hint else ""
        raise ConfigError(
            f"unknown model key {key!r}.{extra} Known keys: {', '.join(sorted(self.models))}"
        )

    def resolve_role(self, role: str, override: str | None = None) -> str:
        """Model key for a role. Order: `override` (a CLI flag) > cfg.overrides > CAAP_<ROLE> env >
        defaults in models.yaml. A model key passed as the role resolves to itself."""
        role = (role or "").strip()
        if self.only_model:
            return self._only(override or self.overrides.get(role) or (role if role not in ROLES and role not in self.defaults else None))
        if override and override.strip():
            return self.model(override).key
        if role in self.overrides and self.overrides[role]:
            return self.model(self.overrides[role]).key
        if role in ROLES or isinstance(self.defaults.get(role), str):
            env_value = self.env_get("CAAP_" + role.upper())
            if env_value:
                return self.model(env_value).key
            default = self.defaults.get(role) or self.defaults.get(ROLE_STANDS_IN.get(role, ""))
            if default:
                return self.model(str(default)).key
            raise ConfigError(f"no model configured for role {role!r}; set CAAP_{role.upper()}")
        try:
            return self.model(role).key
        except ConfigError:
            raise ConfigError(
                f"unknown role {role!r}: use one of {', '.join(ROLES)} or a model key"
            ) from None

    @property
    def only_model(self) -> str | None:
        """CAAP_ONLY_MODEL: the one model any role may call. For companies whose data must not leave the
        building: set it to a model on their own machine and no other endpoint is ever contacted."""
        return (self.env_get("CAAP_ONLY_MODEL") or "").strip() or None

    def _only(self, wanted: str | None) -> str:
        allowed = self.model(str(self.only_model))
        if not wanted or not wanted.strip():
            return allowed.key
        spec = self.model(wanted)
        if spec.base_key != allowed.base_key:
            raise ConfigError(f"CAAP_ONLY_MODEL={allowed.key} is set, so {spec.key} may not be called")
        return spec.key

    def may_call(self, provider: str) -> bool:
        """False when CAAP_ONLY_MODEL names a model of another provider. Asked before any client is built."""
        return not self.only_model or self.model(self.only_model).provider == provider

    def fallback_chain(self) -> list[str]:
        """Model keys tried after the primary one: CAAP_FALLBACK, else defaults.fallback_chain."""
        if self.only_model:
            return [self.model(self.only_model).key]
        raw = self.env_get("CAAP_FALLBACK")
        if raw:
            keys = [k.strip() for k in raw.split(",") if k.strip()]
        else:
            keys = [str(k) for k in (self.defaults.get("fallback_chain") or [])]
        return [self.model(k).key for k in keys]

    def describe_model(self, key: str) -> str:
        """Human text for panels and the first line of a run: "<model> via <provider>"."""
        spec = self.model(key)
        base = self.models[spec.base_key]
        if base.provider == "stub":
            return "Stub model (offline, replies with the seed policy)"
        name = base.display or MODEL_DISPLAY.get(base.key) or _prettify_id(base.id)
        text = f"{name} via {self.provider_display(base.provider)}"
        return f"{text} (reasoning {spec.effort})" if spec.effort else text

    def provider_display(self, provider: str) -> str:
        spec = self.providers.get(provider)
        return (spec.display if spec else "") or PROVIDER_DISPLAY.get(provider, provider)

    # -- provider keys ---------------------------------------------------------------------
    def provider(self, name: str) -> ProviderSpec:
        try:
            return self.providers[name]
        except KeyError:
            raise ConfigError(
                f"unknown provider {name!r}; known: {', '.join(sorted(self.providers))}"
            ) from None

    def api_key(self, provider: str) -> str | None:
        """The key for a provider; "" when it needs none; None when it is missing."""
        spec = self.provider(provider)
        if spec.key_env is None:
            return ""
        return self.env_get(spec.key_env)

    def has_key(self, provider: str) -> bool:
        return self.api_key(provider) is not None

    # -- tasks -----------------------------------------------------------------------------
    def task(self, name: str | None = None) -> TaskSpec:
        if name is None:
            if len(set(map(id, self.tasks.values()))) == 1:
                return next(iter(self.tasks.values()))
            name = "pick_place_bowl"
        try:
            return self.tasks[name]
        except KeyError:
            raise ConfigError(
                f"unknown task {name!r}; known: {', '.join(sorted(self.tasks)) or 'none'}"
            ) from None

    # -- poses -----------------------------------------------------------------------------
    def pose(self, name: str) -> Arm | None:
        """A taught pose as {joint: value}, or None if it has not been taught yet."""
        raw = self.poses.get(name)
        return None if raw is None else _as_arm(raw, f"pose {name!r}")

    def save_pose(self, name: str, joints: Mapping[str, float] | Sequence[float]) -> Path:
        """Store a taught pose in config/poses.yaml (atomic write, comments kept). Returns the path."""
        if not _POSE_NAME.match(name or ""):
            raise ConfigError(f"pose name {name!r} must be lower-case letters, digits and underscores")
        arm = _as_arm(joints, f"pose {name!r}")
        path = self.config_dir / "poses.yaml"
        with _POSES_LOCK:
            text = path.read_text(encoding="utf-8") if path.exists() else _POSES_HEADER
            new_text = _patch_pose_text(text, name, arm)
            _atomic_write(path, new_text)
            self.poses[name] = Node(arm)
        return path


# ----------------------------------------------------------------------------------------- helpers
def _prettify_id(model_id: str) -> str:
    name = model_id.rsplit("/", 1)[-1]
    name = re.sub(r"(?<=\d)_(?=\d)", ".", name)
    words = [w for w in re.split(r"[-_ ]+", name) if w]
    return " ".join(
        w.upper() if w.lower() in _ACRONYMS else (w.capitalize() if w.islower() else w) for w in words
    )


def _as_arm(joints: Any, what: str) -> Arm:
    """Validate a pose given as {joint: value} or as six numbers in JOINTS order."""
    if isinstance(joints, Mapping):
        missing = [j for j in JOINTS if j not in joints]
        extra = [k for k in joints if k not in JOINTS]
        if missing or extra:
            raise ConfigError(f"{what}: needs exactly the joints {list(JOINTS)} (missing {missing}, extra {extra})")
        values = [joints[j] for j in JOINTS]
    else:
        values = list(joints)
        if len(values) != len(JOINTS):
            raise ConfigError(f"{what}: expected {len(JOINTS)} values in the order {list(JOINTS)}")
    arm: Arm = {}
    for joint, value in zip(JOINTS, values):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ConfigError(f"{what}: {joint} is not a number: {value!r}") from None
        if not math.isfinite(number):
            raise ConfigError(f"{what}: {joint} is not finite")
        arm[joint] = min(100.0, max(0.0, number)) if joint == "gripper" else number
    return arm


def _fmt(value: float) -> str:
    text = repr(round(float(value), 3))
    return "0.0" if text == "-0.0" else text


_TOP_KEY = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:(.*)$")
_TRAILING_COMMENT = re.compile(r"\s+#.*$")


def _patch_pose_text(text: str, name: str, arm: Arm) -> str:
    """Replace (or append) one top-level pose block, leaving every comment as it was."""
    lines = text.replace("\r\n", "\n").split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    body = [f"  {joint}: {_fmt(arm[joint])}" for joint in JOINTS]
    start = next(
        (i for i, line in enumerate(lines) if (m := _TOP_KEY.match(line)) and m.group(1) == name), None
    )
    if start is None:
        lines.extend([f"{name}:", *body])
    else:
        match = _TOP_KEY.match(lines[start])
        comment_match = _TRAILING_COMMENT.search(match.group(2)) if match else None
        comment = comment_match.group(0) if comment_match else ""
        end = start + 1
        while end < len(lines) and lines[end][:1] in (" ", "\t"):
            end += 1
        lines[start:end] = [f"{name}:{comment}", *body]
    patched = "\n".join(lines) + "\n"
    try:
        loaded = yaml.safe_load(patched) or {}
        if {k: float(v) for k, v in loaded[name].items()} == {k: round(v, 3) for k, v in arm.items()}:
            return patched
    except (yaml.YAMLError, KeyError, AttributeError, TypeError, ValueError):
        pass
    # The text patch did not round-trip (unusual hand edits): rewrite the file, losing comments.
    data = yaml.safe_load(text) or {}
    data[name] = {joint: round(arm[joint], 3) for joint in JOINTS}
    return _POSES_HEADER + yaml.safe_dump(data, sort_keys=False)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _read_yaml(path: Path, *, required: bool = False) -> dict[str, Any]:
    if not path.exists():
        if required:
            raise ConfigError(f"missing config file: {path}")
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: invalid YAML: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: expected a mapping at the top level")
    return data


def _load_dotenv(config_dir: Path) -> None:
    """Load .env files next to the config dir, at the repo root and in the cwd. Real environment
    variables always win (override=False)."""
    from dotenv import load_dotenv

    seen: set[Path] = set()
    for base in (config_dir.parent, repo_root(), Path.cwd()):
        path = (base / ".env").resolve()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        load_dotenv(path, override=False, encoding="utf-8")


def _apply_env_overrides(so101: Node, env: Mapping[str, str]) -> None:
    """CAAP_ROBOT_PORT, CAAP_ROBOT_ID and CAAP_CAMERA beat so101.yaml."""
    robot = so101.setdefault("robot", Node())
    camera = so101.setdefault("camera", Node())
    for name, key in (("CAAP_ROBOT_PORT", "port"), ("CAAP_ROBOT_ID", "id")):
        value = (env.get(name) or "").strip()
        if value:
            robot[key] = value
    value = (env.get("CAAP_CAMERA") or "").strip()
    if value:
        camera["index"] = int(value) if re.fullmatch(r"-?\d+", value) else value


def _load_tasks(config_dir: Path) -> dict[str, TaskSpec]:
    tasks: dict[str, TaskSpec] = {}
    for path in sorted(config_dir.glob("task_*.yaml")):
        data = _nodeify(_read_yaml(path))
        name = str(data.get("name") or path.stem.removeprefix("task_"))
        spec = TaskSpec(
            name=name,
            text=str(data.get("text") or ""),
            objects=data.get("objects") or Node(),
            scene=data.get("scene") or Node(),
            success=data.get("success") or Node(),
            budgets=data.get("budgets") or Node(),
            raw=data,
        )
        tasks[name] = spec
        tasks.setdefault(path.stem.removeprefix("task_"), spec)  # "pick_place" also works
    return tasks


def load_config(
    config_dir: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    overrides: Mapping[str, str | None] | None = None,
    strict: bool = False,
    dotenv: bool = True,
) -> Config:
    """Read config/*.yaml and the environment.

    `env=None` uses os.environ after loading .env (without overriding it). Tests pass their own
    mapping, which skips .env entirely. `overrides` maps roles to model keys (the CLI flag layer)."""
    cdir = Path(config_dir) if config_dir else default_config_dir()
    if not cdir.is_dir():
        raise ConfigError(f"config directory not found: {cdir}")
    if env is None:
        if dotenv:
            _load_dotenv(cdir)
        env = os.environ

    models_yaml = _read_yaml(cdir / "models.yaml", required=True)
    models = {
        str(key): ModelSpec.from_dict(str(key), row)
        for key, row in (models_yaml.get("models") or {}).items()
    }
    providers = {
        str(name): ProviderSpec(
            name=str(name),
            base_url=(env.get(str((row or {}).get("base_url_env") or "")) or "").strip() or (row or {}).get("base_url"),
            key_env=(row or {}).get("key_env"),
            display=str((row or {}).get("display") or ""),
        )
        for name, row in (models_yaml.get("providers") or {}).items()
    }
    for key, spec in models.items():
        if spec.provider not in providers:
            raise ConfigError(f"models.yaml: model {key!r} uses unknown provider {spec.provider!r}")

    so101 = _nodeify(_read_yaml(cdir / "so101.yaml"))
    _apply_env_overrides(so101, env)
    cfg = Config(
        config_dir=cdir,
        models=models,
        providers=providers,
        defaults=_nodeify(models_yaml.get("defaults") or {}),
        so101=so101,
        poses=_nodeify(_read_yaml(cdir / "poses.yaml")),
        camera=_nodeify(_read_yaml(cdir / "camera.yaml")),
        tasks=_load_tasks(cdir),
        env=env,
        strict=strict,
    )
    return cfg.with_overrides(overrides) if overrides else cfg
