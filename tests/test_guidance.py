"""막힌 뒤 사람과 에이전트가 읽는 글: 다음에 할 일이 맞게 나오는지."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from kiwoom_order_guard import cli, hook

ROOT = Path(__file__).resolve().parent.parent
BUY = "kiwoomcli domestic orders buy --code 005930 --qty 1"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path))
    return tmp_path


def bash(command: str) -> str:
    return "\n".join(hook.decide({"tool_name": "Bash", "tool_input": {"command": command}}))


def test_a_wrapped_dry_run_is_not_told_to_send_the_order():
    reason = bash(f"uvx --from x kog check '{BUY} --order-type limit --price 70000 --confirm'")
    assert "kog check" in reason and "그대로 실행" not in reason


def test_a_limit_buy_without_a_price_is_not_called_a_market_order():
    reason = bash(f"{BUY} --order-type limit --confirm")
    assert "단가가 없어" in reason and "시장가류" not in reason


def test_a_stock_name_is_asked_for_as_a_code_first():
    reason = bash("python3 kw_runtime.py order-preview --side buy --symbol 삼성전자 --qty 1 --order-type limit --price 1")
    assert "종목은 코드로" in reason and "--market" not in reason


@pytest.mark.parametrize(("line", "hint"), [
    ('max_notional_krw = "2000000"', "정수로"),
    ("max_notional_krw = -1", "0 이상의"),
    ("max_notional_krw = 2,000,000", "쉼표 없이"),
    ("allow_fx = True", "소문자로"),
    ('allow_fx = "true"', "true 또는 false"),
    ('blocklist = "005930"', "목록으로"),
    ("max_notional_kwr = 1", "max_notional_krw 인가?"),
])
def test_config_errors_say_how_to_write_the_line(home, capsys, line, hint):
    (home / "config.toml").write_text(line + "\n", encoding="utf-8")
    assert cli.main(["config"]) == 2
    assert hint in capsys.readouterr().out


def test_status_says_that_a_broken_config_blocks_buys(home, capsys):
    assert cli.main(["status"]) == 0
    (home / "config.toml").write_text("max_qty = 'x'\n", encoding="utf-8")
    assert cli.main(["status"]) == 2
    assert "매수·정정이 막혀 있다" in capsys.readouterr().out


def test_a_vanished_config_is_not_reported_as_defaults(home, capsys):
    cli.main(["init"])
    (home / "config.toml").unlink()
    capsys.readouterr()
    assert cli.main(["config"]) == 2
    assert "기본값" not in capsys.readouterr().out


def test_kog_survives_a_cp949_pipe(home):
    env = {**os.environ, "PYTHONIOENCODING": "cp949"}
    done = subprocess.run([sys.executable, "-m", "kiwoom_order_guard.cli", "stop"], cwd=ROOT, env=env,
                          capture_output=True, check=False)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert (home / "STOP").exists()
