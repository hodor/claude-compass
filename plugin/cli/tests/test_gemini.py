"""Gemini routing, dispatch arguments and unparsed usage reporting."""

import pytest

import dispatchlib
import hostlib
import modelslib
import pricelib
import routinglib
from commands import dispatch


def find_gemini(command):
    return "/fake/bin/gemini" if command == "gemini" else None


def test_recognizes_gemini_as_a_known_family():
    assert "gemini" in routinglib.FAMILIES
    assert routinglib.FAMILY_CLI["gemini"] == "gemini"
    assert routinglib.FAMILY_HOST["gemini"] == "gemini-cli"
    policy, warnings = routinglib.parse_routing(
        "routing:\n  order: [gemini]\n  enabled: [gemini]\n")
    assert policy["order"] == ["gemini"]
    assert policy["enabled"] == ["gemini"]
    assert warnings == []


def test_places_gemini_between_kimi_and_chatgpt_in_the_shipped_order():
    assert routinglib.SHIPPED_ORDER == (
        "deepseek", "kimi", "gemini", "chatgpt", "claude")


def test_ships_gemini_disabled():
    policy = routinglib.shipped_policy()
    assert "gemini" in policy["order"]
    assert "gemini" not in policy["enabled"]
    assert routinglib.SHIPPED_ENABLED == ("deepseek", "claude")


def test_keeps_gemini_uncleared_and_explains_the_missing_guard_evidence():
    assert not routinglib.cleared("gemini")
    reason = routinglib.clearance_reason("gemini")
    assert "Compass installs no automatic step for the gemini CLI" in reason
    assert "no probe has shown the guard denying a call there" in reason
    assert "no task that writes may be sent to it" in reason


def test_detects_gemini_on_path_through_the_injected_which():
    assert routinglib.launch_command("gemini", which=find_gemini) == ["gemini"]
    assert routinglib.cli_path("gemini", which=find_gemini) == "/fake/bin/gemini"


def test_reports_gemini_absent_when_the_injected_which_finds_nothing():
    policy, warnings = routinglib.parse_routing(
        "routing:\n  order: [gemini]\n  enabled: [gemini]\n")
    assert warnings == []
    assert routinglib.launch_command("gemini", which=lambda name: None) is None
    assert routinglib.cli_path("gemini", which=lambda name: None) is None
    assert routinglib.available_families(
        policy, which=lambda name: None, warnings=warnings) == []
    assert len(warnings) == 1
    assert "'gemini' is not on PATH" in warnings[0]


@pytest.mark.parametrize("model", ["inherit", None, "", "  "])
def test_builds_gemini_headless_stream_json_argv_without_a_model(model):
    prompt = "Read the task and report the findings."
    assert dispatchlib.build_argv(
        "gemini", model, prompt, which=find_gemini) == [
            "gemini", "-p", prompt, "--output-format", "stream-json"]


def test_builds_gemini_argv_with_the_requested_model_and_launch_prefix():
    prompt = "Read the task and report the findings."
    prefix = ["/fake/bin/gemini"]
    assert dispatchlib.build_argv(
        "gemini", "requested-model", prompt, launch=prefix) == [
            "/fake/bin/gemini", "-p", prompt,
            "--output-format", "stream-json", "-m", "requested-model"]
    assert prefix == ["/fake/bin/gemini"]


def test_assigns_no_credential_environment_variables_to_gemini():
    assert dispatchlib.FAMILY_CREDENTIAL_ENV["gemini"] == ()


@pytest.mark.parametrize("tier", modelslib.TIERS)
def test_resolves_each_gemini_tier_to_inherit(tier):
    config = modelslib.empty_config()
    config["agents"]["builder"] = {"tier": tier}
    assert routinglib.resolve_model(
        "builder", "gemini", config=config, environ={}) == (
            "inherit", "gemini-cli")


def test_reports_a_gemini_run_as_unpriced_because_usage_is_not_parsed():
    result = pricelib.price_row({"family": "gemini", "model": "inherit"})
    assert result["state"] == pricelib.STATE_UNPRICED
    assert result["usd"] is None
    assert result["tokens"] is None
    assert "usage output is not parsed" in result["reason"]


def test_keeps_gemini_unpriced_even_when_a_row_names_a_priced_model():
    result = pricelib.price(
        "gemini", next(iter(pricelib.PRICES)), {"input": 10, "cost_usd": 1})
    assert result["state"] == pricelib.STATE_UNPRICED
    assert result["usd"] is None
    assert "usage output is not parsed" in result["reason"]


def test_leaves_gemini_structured_output_unparsed():
    assert pricelib.usage_from_text(
        "gemini", '{"usage":{"input_tokens":10,"output_tokens":5}}') is None


def test_installs_no_gemini_automatic_step(tmp_path):
    assert "gemini" not in hostlib.FAMILY_HOOK_MATERIALIZERS
    assert hostlib.family_hook_families(which=find_gemini) == []
    assert hostlib.materialize_family_hooks(
        tmp_path, tmp_path / "manifest.json", families=["gemini"]) == {}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("present", [False, True])
def test_prints_a_gemini_probe_row_with_its_cli_path_or_absence(
        present, monkeypatch, capsys):
    monkeypatch.setattr(
        routinglib.shutil, "which", find_gemini if present else lambda name: None)
    monkeypatch.setattr(dispatchlib, "_version_line", lambda *args: None)
    assert dispatch.run(["--probe"]) == 0
    lines = capsys.readouterr().out.splitlines()
    path = "/fake/bin/gemini" if present else "absent"
    assert f"probe: family=gemini cli={path} version=none" in lines


def test_explains_gemini_with_its_host_and_inherited_model(
        monkeypatch, capsys):
    policy, warnings = routinglib.parse_routing(
        "routing:\n  order: [gemini]\n  enabled: [gemini]\n")
    monkeypatch.setattr(routinglib, "load_policy", lambda: (policy, warnings))
    monkeypatch.setattr(routinglib.shutil, "which", find_gemini)
    monkeypatch.setattr(modelslib, "load_project_config",
                        lambda: (modelslib.empty_config(), []))
    monkeypatch.delenv("COMPASS_MODEL_BUILDER", raising=False)
    assert dispatch.run([
        "--explain", "builder", "--task", "TASK-1", "--complexity", "S"]) == 0
    output = capsys.readouterr()
    assert "enabled=gemini start=gemini host=gemini-cli model=inherit" in output.out
    assert "walk=gemini" in output.out
    assert "starts on gemini" in output.out
    assert output.err == ""
