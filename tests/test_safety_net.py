"""규칙 하나가 조용히 빠지면 깨지는 테스트. 전부 변이(규칙 삭제·부등호 뒤집기)가 살아남은 자리다."""

from __future__ import annotations

import io
import json
import sys
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

from kiwoom_order_guard import __version__, cli, hook, protect, state
from kiwoom_order_guard.config import Config

ROOT = Path(__file__).parents[1]
NOW = 1_763_700_000.0
O = "kiwoomcli domestic orders"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path))
    return tmp_path


def limit(side="buy", q=1, p=1000) -> str:
    return f"{O} {side} --code 005930 --qty {q} --order-type limit --price {p} --confirm"


def tool(name: str, **tool_input) -> list[str]:
    return hook.decide({"tool_name": name, "tool_input": tool_input}, now=NOW)


def bash(command: str) -> list[str]:
    return tool("Bash", command=command)


# ------------------------------------------------------------------ 훅 연결

def test_hooks_json_runs_the_right_command_for_every_event():
    hooks = json.loads((ROOT / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
    for event, tail in (("PreToolUse", ".hook"), ("PostToolUse", ".hook post"), ("PostToolUseFailure", ".hook post")):
        [group] = hooks[event]
        assert "mcp__.*" in group["matcher"].split("|"), event
        assert group["hooks"][0]["command"].endswith(tail), event
    assert protect.EDIT_TOOLS <= set(hooks["PreToolUse"][0]["matcher"].split("|"))


def test_every_file_names_the_same_version():
    """plugin.json 의 버전이 그대로면 설치한 사람은 새 코드를 받지 못한다."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert project["version"] == plugin["version"] == __version__


def test_a_crash_inside_the_guard_blocks_the_order(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError

    class Stdin:
        buffer = io.BytesIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": limit()}}).encode())

    monkeypatch.setattr(hook, "evaluate", boom)
    monkeypatch.setattr(sys, "stdin", Stdin)
    assert hook.main([]) == 2


# ------------------------------------------------------------------ 비상정지

def test_stop_command_blocks_buys_and_modifies_until_resume():
    modify = f"{O} modify --code 005930 --order-id 0000001 --qty 1 --price 1000 --confirm"
    assert bash(modify) == []
    assert cli.main(["stop"]) == 0
    assert "비상정지" in bash(limit())[0] and "비상정지" in bash(modify)[0]
    assert cli.main(["resume"]) == 0
    assert bash(limit()) == bash(modify) == []


def test_unreadable_stop_file_counts_as_stopped(tmp_path, monkeypatch):
    def deny(*_args, **_kwargs):
        raise PermissionError

    monkeypatch.setattr(Path, "stat", deny)
    assert state.is_stopped(tmp_path)


# ------------------------------------------------------------------ 기본값·경계·선택 설정

def test_documented_defaults():
    c = Config()
    assert (c.max_notional_krw, c.max_notional_usd, c.max_qty) == (1_000_000, 1000, 1000)
    assert (c.duplicate_window_sec, c.max_orders_per_day, c.max_orders_per_code) == (120, 20, 5)


def test_caps_allow_exactly_the_limit():
    assert bash(limit(q=1000, p=1000)) == []
    assert "수량" in bash(limit(q=1001, p=1))[0]
    assert "금액" in bash(limit(q=1, p=1_000_001))[0]


def test_opt_in_settings_take_effect(home):
    def configure(text: str) -> None:
        (home / "config.toml").write_text(text, encoding="utf-8")

    configure("apply_caps_to_sell = true\n")
    assert "수량" in bash(limit("sell", 1001, 1))[0] and "금액" in bash(limit("sell", 1, 1_000_001))[0]
    configure("allow_market_sell = false\n")
    assert "시장가류" in bash(f"{O} sell --code 005930 --qty 1 --order-type market --confirm")[0]
    configure("max_notional_usd = 0\n")
    assert "해외 상한" in bash("kiwoomcli overseas orders buy --code AAPL --qty 1 --order-type limit --price 1 --confirm")[0]
    configure('whitelist = ["000660"]\n')
    assert bash(limit("sell")) == []   # 허용 목록은 매수만


# ------------------------------------------------------------------ 해석

@pytest.mark.parametrize("cmd", [
    f"watch -n1 {limit()}",
    f"while true; do {limit()}; done",
    f"until false; do {limit()}; done",
    f"echo '{limit()}' | python3",
    limit(q=-5), limit(q=0), limit(p=0), limit(p=-1),
])
def test_repeats_and_impossible_numbers_are_unreadable(cmd):
    assert "해석하지 못해" in bash(cmd)[0]


def test_every_write_command_is_seen():
    assert "시장가류" in bash(f"{O} gold-buy --code M04020000 --qty 1 --order-type market --confirm")[0]
    assert "시장가류" in bash(f"{O} credit-buy --code 005930 --qty 1 --order-type market --confirm")[0]
    assert "수량" in bash(f"{O} modify --code 005930 --order-id 1 --qty 50000 --price 1 --confirm")[0]
    assert "해외 정정" in bash("kiwoomcli overseas orders modify --code AAPL --order-id 1 --price 9 --confirm")[0]
    assert tool("mcp__kiwoom-exec__kiwoom_order_submit", command_path="domestic order buy", options={}, confirm=True)


# ------------------------------------------------------------------ 가드 자체 보호

@pytest.mark.parametrize("path", [
    r"C:\U\kiwoom-order-guard\config.toml", r"C:\U\kiwoom-order-guard\STOP",
    r"C:\U\kiwoom-order-guard\state\state.json", "/home/u/.local/state/kiwoom-order-guard/state.json",
    "kiwoom-order-guard/config.toml", "kiwoom-order-guard/STOP", "kiwoom-order-guard/state.json",
])
def test_guard_files_cannot_be_written(path):
    assert "사람이 직접" in tool("Write", file_path=path, content="x")[0]


@pytest.mark.parametrize("cmd", [
    "kog init",
    "claude plugin uninstall kiwoom-order-guard",
    "claude plugin remove kiwoom-order-guard",
    "rm -rf ~/.local/state/kiwoom-order-guard",
    "jq 'del(.enabledPlugins)' ~/.claude/settings.json",
])
def test_guard_cannot_be_switched_off_from_the_shell(cmd):
    assert "사람이 직접" in bash(cmd)[0]


def test_disabling_all_hooks_in_settings_is_blocked():
    assert tool("Edit", file_path="/h/.claude/settings.json", old_string="{", new_string='{"disableAllHooks": true,')


@pytest.mark.parametrize("ext", [".bash", ".zsh", ".ps1", ".bat", ".cmd"])
def test_order_script_of_any_kind_is_blocked(ext):
    assert "스크립트" in tool("Write", file_path=f"/t/o{ext}", content=limit())[0]
    assert "스크립트" in tool("MultiEdit", file_path=f"/t/o{ext}", edits=[{"old_string": "a", "new_string": limit()}])[0]


# ------------------------------------------------------------------ 상태

def test_day_changes_at_midnight_in_korea():
    def day(text: str) -> str:
        return state.kst_date(datetime.fromisoformat(text).timestamp())

    assert day("2025-11-21T23:59:59+09:00") == "2025-11-21"
    assert day("2025-11-22T00:00:00+09:00") == "2025-11-22"


def test_state_lock_excludes_other_processes(tmp_path):
    fcntl = pytest.importorskip("fcntl")
    with state.locked(tmp_path), open(tmp_path / ".lock", "a+b") as fh, pytest.raises(BlockingIOError):
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_failed_save_leaves_no_temp_file(tmp_path, monkeypatch):
    def fail(*_args):
        raise OSError

    monkeypatch.setattr(state.os, "replace", fail)
    with pytest.raises(OSError):
        state.State.load(tmp_path, NOW).save()
    assert not list(tmp_path.glob(".state-*"))
