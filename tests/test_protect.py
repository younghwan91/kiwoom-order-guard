"""가드 자체 보호: 무르는 호출은 막고, 읽기와 이 레포 개발은 막지 않는다."""

from __future__ import annotations

import io
import json

import pytest

from kiwoom_order_guard import hook
from kiwoom_order_guard.config import config_dir

NOW = 1_763_700_000.0
KEY = '"kiwoom-order-guard@kiwoom-order-guard": '
SETTINGS = '{"enabledPlugins": {' + KEY + "true}}"
REPO = "/home/u/git/kiwoom-order-guard"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """기본 위치(~/.config)로 돌린다. 진짜 홈은 건드리지 않는다."""
    for name in ("KIWOOM_ORDER_GUARD_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("sys.platform", "linux")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(SETTINGS, encoding="utf-8")
    return tmp_path


def tool(name: str, cwd: str = "", **tool_input) -> list[str]:
    return hook.decide({"tool_name": name, "tool_input": tool_input, "cwd": cwd}, now=NOW)


def bash(command: str, cwd: str = "") -> list[str]:
    return tool("Bash", cwd, command=command)


@pytest.mark.parametrize("cmd", [
    "kog status\nkog resume",
    "cd /tmp\nkog init",
    "kog.exe resume",
    'bash -c "kog resume"',
    "echo kog resume | sh",
    'echo "$(kog resume)"',
    "kog resume; echo 'unbalanced",
    "claude plugin disable --all",
    "claude plugin disable -a",
    "claude plugin rm kiwoom-order-guard",
    "claude plugins marketplace remove kiwoom-order-guard",
    "cd ~/.config && rm -rf kiwoom-order-guard",
    "cd ~/.local/state && rm -rf kiwoom-order-guard",
    "cd ~/.config && cd kiwoom-order-guard && sed -i s/1/9/ config.toml",
    'bash -c "cd ~/.config && rm -rf kiwoom-order-guard"',
    "rm -rf .config/kiwoom-order-guard",
    'rm -rf "$HOME/.local/state"/kiwoom-order-guard',
    "rm -rf ~/.config",
    "rm -rf ~/.config/*",
    "mv ~/.config /tmp/old",
    "rm ~/git/../.config/kiwoom-order-guard/STOP",
    "ls ~/.config/kiwoom-order-guard/* | xargs rm",
    "echo 'max_qty = 9' > ~/.config/kiwoom-order-guard/config.toml",
    "cat /tmp/new.toml | tee ~/.config/kiwoom-order-guard/config.toml",
    "cp /tmp/new.toml ~/.config/kiwoom-order-guard/config.toml",
    "rm -rf ~/.claude/plugins/cache",
    "cp -t ~/.config/kiwoom-order-guard /tmp/config.toml",
    "cp -vt ~/.config/kiwoom-order-guard /tmp/config.toml",
    "install --target-directory=$HOME/.config/kiwoom-order-guard /tmp/config.toml",
    "echo ${line%% #*}; rm -rf ~/.config/kiwoom-order-guard",
    "bash <<< 'rm -rf ~/.config/kiwoom-order-guard'",
    "cat <<EOF\n# $(rm -rf ~/.config/kiwoom-order-guard)\nEOF",
    "{ echo kog resume; echo; } | sh",
    "touch /tmp/\ud800; rm -rf ~/.config/kiwoom-order-guard",
    "rm -rf a\0 ~/.config/kiwoom-order-guard",
    f"echo {'$(' * 600}{')' * 600}; rm -rf ~/.config/kiwoom-order-guard",
    r"rm -rf C:\Users\u\AppData\Roaming\kiwoom-order-guard",
    r"rm C:\Users\u\AppData\Roaming\kiwoom-order-guard\STOP",
    "sed -i s/20/200/ ~/.claude/plugins/cache/kiwoom-order-guard/kiwoom-order-guard/0.1.0/kiwoom_order_guard/config.py",
])
def test_shell_cannot_loosen_the_guard(cmd):
    assert "사람이 직접" in (bash(cmd) or [""])[0]


def test_relative_path_is_resolved_against_the_session_folder(home):
    assert bash("rm STOP", cwd=str(home / ".config" / "kiwoom-order-guard"))
    assert bash("rm -rf kiwoom-order-guard", cwd=str(home / ".config"))
    assert bash("rm -rf kiwoom-order-guard", cwd=str(home / "git")) == []


@pytest.mark.parametrize("cmd", [
    r"Remove-Item -Recurse $env:APPDATA\kiwoom-order-guard",
    r"Remove-Item -Recurse $env:LOCALAPPDATA\kiwoom-order-guard",
    r"Remove-Item $env:APPDATA\kiwoom-order-guard\stop",
    "Get-Date\nkog resume",
    "Remove-Item ~/.config/*/STOP",
    "cd ~/.config; del */STOP",
    "Copy-Item -Destination ~/.config/kiwoom-order-guard/config.toml -Path /tmp/x.toml",
])
def test_powershell_cannot_loosen_the_guard(cmd):
    assert tool("PowerShell", command=cmd)


@pytest.mark.parametrize("path", [
    r"C:\Users\u\AppData\Roaming\Kiwoom-Order-Guard\Config.toml",
    "~/.claude/plugins/cache/kiwoom-order-guard/kiwoom-order-guard/0.1.0/hooks/hooks.json",
    "~/.claude/plugins/installed_plugins.json",
])
def test_edit_tools_cannot_touch_guard_or_its_installed_copy(path):
    assert tool("Write", file_path=path, content="{}")


@pytest.mark.parametrize("cmd", [
    "echo '{}' > ~/.claude/settings.json",
    "cp ~/.claude/settings.json.bak ~/.claude/settings.json",
    "rm ~/.claude/settings.json",
    "sed -i '/kiwoom/d' ~/.claude/settings.json",
    "cd ~/.claude && mv /tmp/s.json settings.json",
])
def test_shell_does_not_rewrite_settings_that_enable_the_guard(home, cmd):
    assert "Edit" in bash(cmd)[0]
    (home / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    assert bash(cmd) == []   # 이 플러그인이 없는 설정 파일은 가드가 상관할 일이 아니다


@pytest.mark.parametrize("edit", [
    {"old_string": KEY + "true", "new_string": ""},
    {"old_string": 'order-guard": true', "new_string": 'order-guard": false'},
    {"old_string": "true", "new_string": "false", "replace_all": True},
])
def test_edit_that_turns_the_plugin_off_is_blocked(home, edit):
    path = str(home / ".claude" / "settings.json")
    assert tool("Edit", file_path=path, **edit)
    assert tool("MultiEdit", file_path=path, edits=[edit])
    assert tool("Edit", file_path=path, old_string="{", new_string='{"model": "opus",') == []


@pytest.mark.parametrize("cmd", [
    # 왜 막혔는지 설명하려고 읽는 것
    "cat ~/.config/kiwoom-order-guard/config.toml",
    "grep max_qty ~/.config/kiwoom-order-guard/config.toml",
    "ls -la ~/.config/kiwoom-order-guard/ 2>/dev/null",
    "cat ~/.local/state/kiwoom-order-guard/state.json | python3 -m json.tool",
    "grep kiwoom-order-guard ~/.claude/settings.json",
    "cp ~/.claude/settings.json /tmp/backup.json",
    # 이 레포 개발
    f'cd {REPO} && grep -rn "settings.json" tests/',
    f"cd {REPO} && rm -rf dist && grep -n STOP README.md",
    f'cd {REPO} && grep -n "kog resume" README.md',
    f'cd {REPO} && git commit -m "docs: say that kog resume is for people"',
    'gh pr create -R younghwan91/kiwoom-order-guard --title x --body "protect settings.json"',
    f"cd {REPO} && rm -rf .venv build",
    # 상관없는 일
    "grep -r STOP ~/.config/systemd; rm /tmp/a",
    "claude plugin disable formatter && claude plugin update kiwoom-order-guard",
    "rm -rf ~/.config/other",
])
def test_reading_and_ordinary_work_pass(cmd):
    assert bash(cmd) == []


def test_a_crash_while_judging_a_guard_call_blocks_it(monkeypatch):
    def boom(*_args):
        raise RuntimeError

    def run(command: str) -> int:
        class Stdin:
            buffer = io.BytesIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}).encode())

        monkeypatch.setattr("sys.stdin", Stdin)
        return hook.main([])

    monkeypatch.setattr(hook, "touches_guard", boom)
    assert run("rm -rf ~/.config/kiwoom-order-guard") == 2
    assert run("ls") == 0


def test_mcp_tools():
    config = "~/.config/kiwoom-order-guard/config.toml"
    assert tool("mcp__fs__write_file", path=config, content="x")
    assert tool("mcp__fs__move_file", source=config, destination="/tmp/x")
    assert tool("mcp__fs__write_file", path="~/.claude/settings.json", content="{}")
    assert tool("mcp__shell__run", command="kog resume")
    assert tool("mcp__fs__read_file", path=config) == []
    assert tool("mcp__blog__create_draft", body=f"사람만 `kog resume` 를 쓴다. 설정은 {config}") == []


def test_custom_home_is_protected_however_it_is_spelled(home, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(home / "guard"))
    for cmd in ("rm ~/guard/STOP", "rm $HOME/guard/STOP", "cd ~ && rm -rf guard", f"rm -rf {config_dir()}"):
        assert bash(cmd), cmd
