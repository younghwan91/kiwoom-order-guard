"""상태·설정 파일이 깨졌을 때: 매수는 막고, 매도·취소는 언제나 된다."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kiwoom_order_guard import cli, hook
from kiwoom_order_guard.config import config_dir, load_config, state_dir
from kiwoom_order_guard.state import kst_date

ROOT = Path(__file__).parents[1]
NOW = 1_763_700_000.0
TODAY = kst_date(NOW)


def bash(side: str, code: str = "005930") -> dict:
    tail = "--order-id 0001234" if side == "cancel" else "--order-type limit --price 1000"
    return {"tool_name": "Bash", "tool_input": {
        "command": f"kiwoomcli domestic orders {side} --code {code} --qty 1 {tail} --confirm"}}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path))
    (tmp_path / "state").mkdir()
    return tmp_path


@pytest.mark.parametrize("text", [
    "", "[]", "null", '{"date": "x", "total": 20', f'{{"date": "{TODAY}", "total": "x"}}',
    f'{{"date": "{TODAY}", "by_code": [1]}}', '{"recent": [1]}', '{"recent": [{"at": 1}]}', "\udcff",
])
def test_broken_state_blocks_buys_only_and_is_not_overwritten(home, capsys, monkeypatch, text):
    monkeypatch.setattr("time.time", lambda: NOW)
    path = home / "state" / "state.json"
    path.write_bytes(text.encode("utf-8", "surrogateescape"))
    before = path.read_bytes()
    [reason] = hook.decide(bash("buy"), now=NOW)
    assert "횟수를 알 수 없어" in reason and str(path) in reason
    assert hook.decide(bash("sell"), now=NOW) == hook.decide(bash("cancel"), now=NOW) == []
    assert cli.main(["status"]) == 2 and str(path) in capsys.readouterr().out
    with pytest.raises(ValueError):
        hook.record(bash("buy"), now=NOW)
    assert path.read_bytes() == before


def _post(event: dict, home) -> subprocess.CompletedProcess:
    env = {**os.environ, "KIWOOM_ORDER_GUARD_HOME": str(home)}
    return subprocess.run([sys.executable, "-m", "kiwoom_order_guard.hook", "post"], check=False, cwd=ROOT, env=env,
                          input=json.dumps(event).encode(), capture_output=True)


def test_failed_recording_is_reported(home):
    (home / "state" / "state.json").mkdir()
    run = _post(bash("buy"), home)
    assert run.returncode == 2 and "기록 실패" in run.stderr.decode("utf-8")   # 0 이면 에이전트가 보지 못한다


def test_failed_or_timed_out_call_counts_as_an_attempt(home):
    event = {**bash("buy"), "hook_event_name": "PostToolUseFailure", "error": "Command timed out after 2m 0s"}
    assert _post(event, home).returncode == 0
    assert any("반복" in r for r in hook.decide(bash("buy")))


def test_unlockable_state_blocks_buys(home):
    (home / "state" / ".lock").mkdir()   # 열 수 없는 잠금 파일
    assert "상태 폴더" in hook.decide(bash("buy"), now=NOW)[0]
    assert hook.decide(bash("sell"), now=NOW) == []


def test_duplicate_window_longer_than_an_hour_and_clock_going_back(home):
    (home / "config.toml").write_text("duplicate_window_sec = 86400\n", encoding="utf-8")
    hook.record(bash("buy"), now=NOW)
    assert any("반복" in r for r in hook.decide(bash("buy"), now=NOW + 80_000))
    assert any("0초 전" in r for r in hook.decide(bash("buy"), now=NOW - 30))
    assert hook.decide(bash("buy"), now=NOW - 2 * 86_400) == []


@pytest.mark.parametrize("text,needle", [
    ("blocklist = [5930]\n", "종목코드가 아닌"),
    ('blocklist = ["A005930"]\n', "종목코드가 아닌"),
    ('whitelist = ["삼성전자"]\n', "종목코드가 아닌"),
    ("blocklist = [true]\n", "값이 틀림"),
    ("max_notional_usd = nan\n", "값이 틀림"),
    ("max_notional_usd = inf\n", "값이 틀림"),
    ("duplicate_window_sec = 86401\n", "하루"),
])
def test_config_value_that_could_never_apply_is_an_error(home, text, needle):
    (home / "config.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=needle):
        load_config()


def test_valid_codes_and_bom_are_accepted(home):
    text = 'blocklist = ["005930", 373220, "brk.b", "M04020000", "0088M0"]\n'
    (home / "config.toml").write_text(text, encoding="utf-8-sig")
    assert load_config().blocklist == {"005930", "373220", "BRK.B", "M04020000", "0088M0"}


def test_config_in_cp949_is_reported_not_a_traceback(home, capsys):
    (home / "config.toml").write_bytes("# 한글 주석\nmax_qty = 1\n".encode("cp949"))
    assert cli.main(["config"]) == 2
    assert "UTF-8" in capsys.readouterr().out
    assert "UTF-8" in hook.decide(bash("buy"), now=NOW)[0]


def test_check_gives_the_same_verdict_as_the_hook(home, capsys):
    (home / "config.toml").write_text("typo = 1\n", encoding="utf-8")
    assert cli.main(["check", bash("sell")["tool_input"]["command"]]) == 0
    assert cli.main(["check", bash("buy")["tool_input"]["command"]]) == 2
    assert cli.main(["check", "ls"]) == 0
    assert "주문 아님" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="심볼릭 링크 권한")
def test_dangling_config_link_is_not_treated_as_no_config(home):
    (home / "config.toml").symlink_to(home / "gone.toml")
    assert "사라졌다" in hook.decide(bash("buy"), now=NOW)[0]


def test_guard_home_does_not_depend_on_the_working_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for value in ("~/kog", "kog"):
        monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", value)
        assert config_dir() == tmp_path / "kog" and state_dir() == tmp_path / "kog" / "state"
    monkeypatch.delenv("KIWOOM_ORDER_GUARD_HOME")
    monkeypatch.setattr(sys, "platform", "linux")
    for value in ("", "relative"):
        monkeypatch.setenv("XDG_CONFIG_HOME", value)
        monkeypatch.setenv("XDG_STATE_HOME", value)
        assert config_dir() == tmp_path / ".config" / "kiwoom-order-guard"
        assert state_dir() == tmp_path / ".local" / "state" / "kiwoom-order-guard"


def test_absolute_paths_work_without_a_home_folder(tmp_path, monkeypatch):
    def unknown():
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", unknown)   # Windows 에서 USERPROFILE 이 없을 때
    assert config_dir() == tmp_path
    monkeypatch.delenv("KIWOOM_ORDER_GUARD_HOME")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config_dir() == tmp_path / "kiwoom-order-guard"


def test_settings_file_in_another_encoding_still_protects_the_plugin(home):
    settings = home / "settings.json"
    settings.write_bytes('{"메모": 1, "enabledPlugins": {"kiwoom-order-guard@kiwoom-order-guard": true}}'.encode("cp949"))
    event = {"tool_name": "Write", "tool_input": {"file_path": str(settings), "content": "{}"}}
    assert hook.decide(event, now=NOW)
