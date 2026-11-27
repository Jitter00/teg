"""The Claude Code plugin in plugin/: manifest, hook matchers and the hook script."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_mcp import EXPECTED_TOOLS

from teg.config import tomllib

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
HOOK = PLUGIN / "hooks" / "teg_hook.py"
PREFIX = "mcp__plugin_teg_teg__"  # plugin "teg", server "teg" (plugin/.mcp.json)


def hooks():
    return json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]


def matching(event):
    pattern = re.compile(hooks()[event][0]["matcher"])
    return {t for t in EXPECTED_TOOLS if pattern.search(PREFIX + t)}


def test_plugin_version_follows_the_package():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert manifest["name"] == "teg"
    assert manifest["version"] == project["version"]


def test_mcp_server_name_matches_the_hook_prefix():
    servers = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]
    assert servers == {"teg": {"command": "teg", "args": ["mcp"]}}


def test_confirm_hook_covers_exactly_the_destructive_tools():
    assert matching("PreToolUse") == {"remove_vm", "remove_lab_network"}


def test_audit_hook_covers_every_changing_tool():
    read_only = {"list_vms", "get_vm", "list_device_types", "list_lab_networks"}
    assert matching("PostToolUse") == EXPECTED_TOOLS - read_only


def run_hook(mode, event, env=None):
    result = subprocess.run(
        [sys.executable, "-I", str(HOOK), mode],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return result.stdout


@pytest.mark.parametrize(
    ("tool", "args", "expected"),
    [
        ("remove_vm", {"names": ["r1", "r2"]}, "VM(s) r1, r2"),
        ("remove_lab_network", {"name": "p2p_3"}, "lab network p2p_3"),
    ],
)
def test_confirm_asks_the_user(tool, args, expected):
    out = json.loads(run_hook("confirm", {"tool_name": PREFIX + tool, "tool_input": args}))
    decision = out["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "ask"
    assert expected in decision["permissionDecisionReason"]


def test_audit_appends_a_line(tmp_path):
    env = {"XDG_STATE_HOME": str(tmp_path), "HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    event = {"tool_name": PREFIX + "create_vm", "tool_input": {"name": "r1"}, "tool_response": {}}
    assert run_hook("audit", event, env) == ""
    run_hook("audit", {**event, "tool_response": {"isError": True}}, env)
    lines = (tmp_path / "teg" / "audit.log").read_text().splitlines()
    records = [json.loads(line) for line in lines]
    assert [(r["tool"], r["input"], r["error"]) for r in records] == [
        ("create_vm", {"name": "r1"}, False),
        ("create_vm", {"name": "r1"}, True),
    ]


def test_hook_never_breaks_on_bad_input():
    result = subprocess.run(
        [sys.executable, "-I", str(HOOK), "confirm"], input="not json", capture_output=True, text=True
    )
    assert result.returncode == 0
    assert result.stdout == ""
