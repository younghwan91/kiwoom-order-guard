"""판정이 훅 제한 시간을 넘기면 Claude Code 는 명령을 그대로 실행한다 — 가드가 그 전에 스스로 막아야 한다."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kiwoom_order_guard import hook

ROOT = Path(__file__).parents[1]
ORDERS = "kiwoomcli domestic orders"
BUY = f"{ORDERS} buy --code 005930 --qty 1000 --order-type limit --price 70000 --confirm"
SELL = f"{ORDERS} sell --code 005930 --qty 1 --order-type market --confirm"
CANCEL = f"{ORDERS} cancel --code 005930 --order-id 0001234 --qty 1 --confirm"
# 폴더 후보 128개 x 단어마다 경로를 풀어 본다: 예산이 없으면 몇 분이 걸린다
SLOW = ("cat ~/.config/kiwoom-order-guard/config.toml; " + "".join(f"cd d{i}; " for i in range(7))
        + "touch " + "a " * 60_000 + "; ")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path))


def _event(command: str) -> str:
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


def _run(command: str, monkeypatch) -> int:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(_event(command).encode()), encoding="utf-8"))
    return hook.main([])


def test_the_hook_process_refuses_an_order_hidden_behind_slow_text():
    code = "from kiwoom_order_guard import hook; hook._CPU_BUDGET = 0.5; hook.run([])"
    done = subprocess.run([sys.executable, "-c", code], input=_event(SLOW + BUY).encode(), cwd=ROOT,
                          capture_output=True, timeout=60, check=False)
    assert done.returncode == 2
    assert "오래 걸려" in done.stderr.decode("utf-8")


def test_a_stuck_judgement_is_refused_even_without_using_cpu(monkeypatch, capsys):
    monkeypatch.setattr(hook, "_WALL_BUDGET", 0.2)
    monkeypatch.setattr(hook, "decide", lambda event: time.sleep(3) or [])
    start = time.monotonic()
    assert _run(BUY, monkeypatch) == 2
    assert time.monotonic() - start < 2.5
    assert "오래 걸려" in capsys.readouterr().err


@pytest.mark.parametrize("order", [SELL, CANCEL])
@pytest.mark.parametrize("before", ["", "echo '" + "settings and plain words\n" * 5_000 + "'; "], ids=["short", "125KB"])
def test_a_sell_or_cancel_still_passes_within_the_budget(order, before, monkeypatch):
    assert _run(before + order, monkeypatch) == 0


def test_the_budget_ends_well_before_the_hook_timeout():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    for entry in (h for group in hooks for h in group["hooks"]):
        assert hook._CPU_BUDGET <= hook._WALL_BUDGET <= entry.get("timeout", 600) / 4   # 기본값 600초


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="리눅스에만 있는 장치")
def test_a_refusal_that_cannot_be_printed_is_still_a_refusal():
    with open("/dev/full", "wb") as full:
        done = subprocess.run([sys.executable, "-m", "kiwoom_order_guard.hook"], input=_event(BUY).encode(), cwd=ROOT,
                              stderr=full, timeout=60, check=False)
    assert done.returncode == 2


@pytest.mark.skipif(sys.platform != "linux", reason="스레드 스택 크기가 ulimit 을 따르는 곳")
def test_deep_nesting_does_not_crash_the_judging_thread():
    nested = "[" * 9_000 + json.dumps(BUY) + "]" * 9_000
    event = f'{{"tool_name": "Bash", "tool_input": {{"command": {nested}}}}}'
    done = subprocess.run(["sh", "-c", 'ulimit -s unlimited 2>/dev/null; exec "$0" -m kiwoom_order_guard.hook', sys.executable],
                          input=event.encode(), cwd=ROOT, capture_output=True, timeout=60, check=False)
    assert done.returncode == 2   # 죽으면(-11) Claude Code 가 명령을 실행한다
