import shutil
from pathlib import Path

import pytest
import yaml

from caap.config import Config, ConfigError, Node, load_config
from caap.paths import config_dir
from caap.types import JOINTS

REPO_CONFIG = config_dir()  # a copy with nothing taught, see conftest.py

ARM = {
    "shoulder_pan": 1.5,
    "shoulder_lift": -42.25,
    "elbow_flex": 88.0,
    "wrist_flex": 12.125,
    "wrist_roll": -0.0,
    "gripper": 100.0,
}


@pytest.fixture()
def cfg() -> Config:
    """The real config/ with an empty environment, so nothing outside the repo leaks in."""
    return load_config(REPO_CONFIG, env={})


@pytest.fixture()
def tmp_config(tmp_path) -> Path:
    target = tmp_path / "config"
    shutil.copytree(REPO_CONFIG, target)
    return target


def test_registry_rows_are_typed(cfg):
    spec = cfg.models["nemotron_super_vl_nebius"]
    assert spec.provider == "nebius" and spec.id == "nvidia/Nemotron-3.5-Super-VL"
    assert spec.open_weights and spec.vision and spec.json_schema and spec.send_temperature
    assert spec.max_tokens_default == 16000
    assert (spec.price_in, spec.price_out, spec.price_cached_in) == (0.30, 0.90, 0.06)
    assert spec.reasoning_for("code") == ("reasoning_effort", "low")
    assert spec.reasoning_for("judge") == ("reasoning_effort", "none")
    assert spec.reasoning_for("speed") == ("reasoning_effort", "low"), "unlisted purpose uses code"


def test_missing_fields_get_safe_defaults(cfg):
    kimi = cfg.models["kimi_k31_pro_nebius"]
    assert not kimi.json_schema and not kimi.send_temperature
    assert kimi.max_tokens_default == 8000 and kimi.reasoning is None
    assert kimi.reasoning_for("code") is None
    assert not cfg.models["gpt"].priced, "a null price is unknown, not zero"
    assert cfg.models["claude_sonnet"].open_weights is False


def test_sections_support_attribute_and_item_access(cfg):
    assert cfg.so101.control.hz == cfg.so101["control"]["hz"] == 50
    assert isinstance(cfg.so101, Node)
    assert cfg.so101.limits["gripper"] == [0.0, 100.0]
    assert cfg.defaults.coder == "nemotron_super_vl_nebius"
    assert set(cfg.poses) >= {"home", "look", "bowl", "check"}
    assert "homography" in cfg.camera
    with pytest.raises(AttributeError):
        cfg.so101.nope


def test_task_lookup_by_name_and_alias(cfg):
    task = cfg.task("pick_place_bowl")
    assert task.text.startswith("Pick up the cube")
    assert task["budgets"]["seeds"] == task.budgets.seeds == 10
    assert task.scene.bowl_xy == [0.22, -0.08]
    assert cfg.task("pick_place") is task and cfg.task() is task
    with pytest.raises(ConfigError, match="unknown task"):
        cfg.task("juggle")


def test_roles_resolve_from_yaml_defaults(cfg):
    assert cfg.resolve_role("coder") == "nemotron_super_vl_nebius"
    assert cfg.resolve_role("judge") == "nemotron_super_vl_nebius"
    assert cfg.resolve_role("fast") == "nemotron_lightning_nebius"
    assert cfg.resolve_role("agent") == "nemotron_super_vl_nebius"
    assert cfg.resolve_role("coder_alt") == "kimi_k31_pro_nebius"


def test_precedence_flag_over_env_over_yaml():
    env = {"CAAP_CODER": "claude_sonnet", "CAAP_JUDGE": "  ", "CAAP_FAST": ""}
    cfg = load_config(REPO_CONFIG, env=env)
    assert cfg.resolve_role("coder") == "claude_sonnet", "env beats yaml"
    assert cfg.resolve_role("coder", override="gpt") == "gpt", "flag beats env"
    assert cfg.resolve_role("judge") == "nemotron_super_vl_nebius", "blank env values are unset"
    assert cfg.resolve_role("fast") == "nemotron_lightning_nebius"
    flagged = cfg.with_overrides({"coder": "kimi_k31_pro_nebius"})
    assert flagged.resolve_role("coder") == "kimi_k31_pro_nebius", "config-level flag beats env"
    assert cfg.resolve_role("coder") == "claude_sonnet", "with_overrides copies"


def test_unknown_role_and_model_keys_are_usage_errors(cfg):
    with pytest.raises(ConfigError, match="unknown role"):
        cfg.resolve_role("wizard")
    with pytest.raises(ConfigError, match="Did you mean: claude_sonnet"):
        cfg.resolve_role("coder", override="claude_sonet")
    assert cfg.resolve_role("gpt") == "gpt", "a model key works as a role"


def test_effort_suffix_gives_the_same_model_at_another_effort(cfg):
    high = cfg.model("nemotron_super_vl_nebius:high")
    assert high.id == "nvidia/Nemotron-3.5-Super-VL" and high.base_key == "nemotron_super_vl_nebius"
    assert high.reasoning_for("code") == ("reasoning_effort", "high")
    assert cfg.models["nemotron_super_vl_nebius"].reasoning_for("code") == ("reasoning_effort", "low")
    assert cfg.resolve_role("coder", override="nemotron_super_vl_nebius:high").endswith(":high")
    plain = cfg.model("kimi_k31_pro_nebius:low")
    assert plain.reasoning_for("agent") == ("reasoning_effort", "low")
    with pytest.raises(ConfigError):
        cfg.model("nope:high")


def test_describe_model(cfg):
    assert cfg.describe_model("nemotron_super_vl_nebius") == "Nemotron 3.5 Super VL via Nebius Token Factory"
    assert cfg.describe_model("nemotron_lightning_nebius") == "Nemotron 3.5 Lightning via Nebius Token Factory"
    assert cfg.describe_model("claude_sonnet") == "Claude Sonnet 5.5 via Anthropic API"
    assert cfg.describe_model("nemotron_super_vl_nvidia").endswith("via NVIDIA build.nvidia.com")
    assert cfg.describe_model("gpt") == "GPT 6 Astra via OpenAI API"
    assert cfg.describe_model("nemotron_super_vl_nebius:high").endswith("(reasoning high)")
    assert "offline" in cfg.describe_model("stub")


def test_fallback_chain_from_yaml_and_env():
    cfg = load_config(REPO_CONFIG, env={})
    assert cfg.fallback_chain() == [
        "nemotron_super_vl_nebius",
        "kimi_k31_pro_nebius",
        "nemotron_super_vl_nvidia",
    ]
    custom = load_config(REPO_CONFIG, env={"CAAP_FALLBACK": " claude_sonnet , gpt ,"})
    assert custom.fallback_chain() == ["claude_sonnet", "gpt"]
    with pytest.raises(ConfigError):
        load_config(REPO_CONFIG, env={"CAAP_FALLBACK": "nope"}).fallback_chain()


def test_provider_keys_come_from_the_environment():
    cfg = load_config(REPO_CONFIG, env={"NEBIUS_API_KEY": " abc ", "NVIDIA_API_KEY": ""})
    assert cfg.api_key("nebius") == "abc" and cfg.has_key("nebius")
    assert cfg.api_key("nvidia") is None and not cfg.has_key("nvidia")
    assert cfg.api_key("stub") == "" and cfg.has_key("stub"), "the stub needs no key"
    with pytest.raises(ConfigError):
        cfg.api_key("mars")


def test_hardware_env_overrides_so101_yaml():
    env = {"CAAP_ROBOT_PORT": "COM7", "CAAP_ROBOT_ID": "arm-02", "CAAP_CAMERA": "2"}
    cfg = load_config(REPO_CONFIG, env=env)
    assert cfg.so101.robot.port == "COM7" and cfg.so101.robot.id == "arm-02"
    assert cfg.so101.camera.index == 2
    assert load_config(REPO_CONFIG, env={"CAAP_CAMERA": "/dev/video1"}).so101.camera.index == "/dev/video1"
    assert load_config(REPO_CONFIG, env={}).so101.robot.port is None


def test_max_concurrency():
    assert load_config(REPO_CONFIG, env={}).max_concurrency == 2
    assert load_config(REPO_CONFIG, env={"CAAP_MAX_CONCURRENCY": "5"}).max_concurrency == 5
    assert load_config(REPO_CONFIG, env={"CAAP_MAX_CONCURRENCY": "zero"}).max_concurrency == 2
    assert load_config(REPO_CONFIG, env={"CAAP_MAX_CONCURRENCY": "0"}).max_concurrency == 1


def test_dotenv_fills_gaps_but_never_overrides_the_real_environment(tmp_path, tmp_config, monkeypatch):
    for name in ("NEBIUS_API_KEY", "OPENAI_API_KEY", "CAAP_JUDGE"):
        monkeypatch.setenv(name, "x")  # registers the cleanup, then really unset it
        monkeypatch.delenv(name)
    monkeypatch.setenv("NVIDIA_API_KEY", "from-real-env")
    (tmp_path / ".env").write_text(
        "NEBIUS_API_KEY=from-dotenv\nNVIDIA_API_KEY=from-dotenv\nCAAP_JUDGE=gpt  # comment\nOPENAI_API_KEY=\n",
        encoding="utf-8",
    )
    cfg = load_config(tmp_config)
    assert cfg.api_key("nebius") == "from-dotenv"
    assert cfg.api_key("nvidia") == "from-real-env"
    assert cfg.api_key("openai") is None, "an empty .env value is unset"
    assert cfg.resolve_role("judge") == "gpt"


def test_explicit_env_mapping_skips_dotenv(tmp_path, tmp_config, monkeypatch):
    monkeypatch.setenv("SOMETHING_ELSE", "1")
    (tmp_path / ".env").write_text("NEBIUS_API_KEY=leak\n", encoding="utf-8")
    cfg = load_config(tmp_config, env={})
    assert cfg.api_key("nebius") is None


def test_config_dir_comes_from_caap_config_dir(tmp_config, monkeypatch):
    monkeypatch.setenv("CAAP_CONFIG_DIR", str(tmp_config))
    assert load_config(env={}).config_dir == tmp_config


def test_bad_config_is_a_config_error(tmp_path, tmp_config):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nowhere", env={})
    (tmp_config / "models.yaml").write_text("models: [", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(tmp_config, env={})
    (tmp_config / "models.yaml").write_text(
        "models: {a: {provider: ghost, id: x}}\nproviders: {}\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="unknown provider"):
        load_config(tmp_config, env={})


# --------------------------------------------------------------------------------------- save_pose
def test_save_pose_updates_the_file_and_keeps_comments(tmp_config):
    cfg = load_config(tmp_config, env={})
    path = cfg.save_pose("look", ARM)
    text = path.read_text(encoding="utf-8")
    assert path == tmp_config / "poses.yaml"
    assert "# Taught with `caap robot freedrive" in text, "header comment kept"
    assert "look:    # camera looks down at the spawn box" in text, "trailing comment kept"
    assert "home: null" in text and "bowl: null" in text, "other poses untouched"
    assert "\r" not in text

    fresh = load_config(tmp_config, env={})
    assert fresh.pose("look") == {**ARM, "wrist_roll": 0.0}
    assert list(fresh.pose("look")) == list(JOINTS)
    assert fresh.pose("home") is None
    assert cfg.pose("look") == fresh.pose("look"), "the live object is updated too"


def test_save_pose_twice_replaces_the_block(tmp_config):
    cfg = load_config(tmp_config, env={})
    cfg.save_pose("home", ARM)
    cfg.save_pose("home", [0, 1, 2, 3, 4, 5])
    cfg.save_pose("look", ARM)
    data = yaml.safe_load((tmp_config / "poses.yaml").read_text(encoding="utf-8"))
    assert data["home"] == {j: float(i) for i, j in enumerate(JOINTS)}
    assert data["look"]["elbow_flex"] == 88.0
    assert data["bowl"] is None and data["check"] is None
    assert (tmp_config / "poses.yaml").read_text(encoding="utf-8").count("home:") == 1


def test_save_pose_adds_new_names_and_clamps_the_gripper(tmp_config):
    cfg = load_config(tmp_config, env={})
    cfg.save_pose("handover", {**ARM, "gripper": 100.4})
    data = yaml.safe_load((tmp_config / "poses.yaml").read_text(encoding="utf-8"))
    assert data["handover"]["gripper"] == 100.0
    assert set(data) == {"home", "look", "bowl", "check", "handover"}


def test_save_pose_rejects_bad_input(tmp_config):
    cfg = load_config(tmp_config, env={})
    before = (tmp_config / "poses.yaml").read_text(encoding="utf-8")
    with pytest.raises(ConfigError, match="pose name"):
        cfg.save_pose("Bad Name", ARM)
    with pytest.raises(ConfigError, match="missing"):
        cfg.save_pose("home", {"shoulder_pan": 1.0})
    with pytest.raises(ConfigError, match="expected 6"):
        cfg.save_pose("home", [1, 2, 3])
    with pytest.raises(ConfigError, match="not finite"):
        cfg.save_pose("home", {**ARM, "elbow_flex": float("nan")})
    with pytest.raises(ConfigError, match="not a number"):
        cfg.save_pose("home", {**ARM, "elbow_flex": "x"})
    assert (tmp_config / "poses.yaml").read_text(encoding="utf-8") == before
    assert not list(tmp_config.glob("*.tmp"))


def test_save_pose_survives_a_hand_edited_file(tmp_config):
    (tmp_config / "poses.yaml").write_text("home: {shoulder_pan: 1}\nlook: null\n", encoding="utf-8")
    cfg = load_config(tmp_config, env={})
    cfg.save_pose("home", ARM)
    assert load_config(tmp_config, env={}).pose("home")["elbow_flex"] == 88.0
