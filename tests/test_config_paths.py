"""설정·상태 폴더 위치 우선순위: KIWOOM_ORDER_GUARD_HOME → (Windows) APPDATA/LOCALAPPDATA → XDG → 기본값.

가드는 "설정이 사라지면 막는다"에 기대므로 위치가 틀리면 곤란하다. 다른 테스트는 전부
KIWOOM_ORDER_GUARD_HOME 을 잡고 돌기 때문에, 나머지 갈래는 여기서만 확인한다.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kiwoom_order_guard.config import config_dir, state_dir

VARS = ("KIWOOM_ORDER_GUARD_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "APPDATA", "LOCALAPPDATA")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """위치 변수를 모두 지우고 홈을 tmp_path/home 으로. 변수를 켜는 건 각 테스트가 한다."""
    for name in VARS:
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))         # POSIX 의 Path.home()
    monkeypatch.setenv("USERPROFILE", str(home))  # Windows 의 Path.home()
    monkeypatch.setattr(sys, "platform", "linux")
    return tmp_path


def _set_all(env, monkeypatch) -> None:
    for name in VARS[1:]:
        monkeypatch.setenv(name, str(env / name.lower()))


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_guard_home_wins_over_everything(env, monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    _set_all(env, monkeypatch)
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(env / "kog"))
    assert config_dir() == env / "kog"
    assert state_dir() == env / "kog" / "state"


def test_xdg_dirs(env, monkeypatch):
    _set_all(env, monkeypatch)   # APPDATA 가 있어도 Windows 가 아니면 XDG
    assert config_dir() == env / "xdg_config_home" / "kiwoom-order-guard"
    assert state_dir() == env / "xdg_state_home" / "kiwoom-order-guard"


def test_posix_defaults_under_home(env):
    home = env / "home"
    assert config_dir() == home / ".config" / "kiwoom-order-guard"
    assert state_dir() == home / ".local" / "state" / "kiwoom-order-guard"


def test_windows_appdata(env, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    _set_all(env, monkeypatch)   # XDG 가 있어도 Windows 면 APPDATA/LOCALAPPDATA
    assert config_dir() == env / "appdata" / "kiwoom-order-guard"
    assert state_dir() == env / "localappdata" / "kiwoom-order-guard" / "state"


def test_windows_falls_back_to_home(env, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    home = env / "home"
    assert config_dir() == home / "kiwoom-order-guard"
    assert state_dir() == home / "kiwoom-order-guard" / "state"
    assert Path.home() == home
