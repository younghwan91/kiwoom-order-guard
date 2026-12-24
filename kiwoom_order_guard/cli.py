"""``kog`` — 사람이 터미널에서 쓰는 명령.

    kog init              기본 설정 파일 만들기
    kog config            설정 위치와 내용
    kog status            오늘 주문 시도 횟수·비상정지 여부
    kog stop / resume     비상정지 켜기 / 풀기 (resume 은 에이전트가 못 한다)
    kog check '<명령>'     Bash 명령 하나를 판정만 해 본다(기록하지 않음)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict

from . import hook, parse
from .config import DEFAULT_TOML, INIT_MARKER, Config, config_dir, load_config, state_dir
from .state import STOP_FILE, State, StateError, is_stopped

__all__ = ["main"]


def _load_config() -> Config | None:
    """설정 오류는 traceback 대신 한 줄로 알린다. None 이면 호출한 쪽이 종료 코드 2 를 돌려준다."""
    try:
        return load_config()
    except (OSError, ValueError) as exc:
        print(f"설정 오류: {exc}")
        return None


def _check(command: str) -> int:
    event = {"tool_name": "Bash", "tool_input": {"command": command}}
    reasons = hook.decide(event)  # 훅과 같은 판정이어야 미리 보는 뜻이 있다
    try:
        orders = parse.orders_from_event(event)
    except parse.Unparseable:
        orders = []
    for order in orders:
        print(json.dumps(asdict(order), ensure_ascii=False))
    for r in reasons:
        print(f"차단: {r}")
    if not reasons:
        print("통과" if orders else "주문 아님 — 통과")
    return 2 if reasons else 0


def main(argv: list[str] | None = None) -> int:
    hook.use_utf8()
    p = argparse.ArgumentParser(prog="kog", description="키움 주문 가드")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="기본 설정 파일 만들기")
    sub.add_parser("config", help="설정 위치와 내용")
    sub.add_parser("status", help="오늘 매수 시도 횟수와 비상정지 여부")
    sub.add_parser("stop", help="비상정지 켜기 — 매수·정정을 막는다")
    sub.add_parser("resume", help="비상정지 풀기")
    c = sub.add_parser("check", help="Bash 명령 하나를 판정만 해 본다(기록하지 않음)")
    c.add_argument("command", help="명령 전체를 따옴표로 감싼다")
    a = p.parse_args(argv)

    home = config_dir()
    cfg_path = home / "config.toml"
    if a.cmd == "init":
        if cfg_path.exists():
            print(f"이미 있음: {cfg_path}")
            return 1
        home.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(DEFAULT_TOML, encoding="utf-8")
        state_dir().mkdir(parents=True, exist_ok=True)
        (state_dir() / INIT_MARKER).write_text(str(cfg_path), encoding="utf-8")
        print(f"만듦: {cfg_path}")
        print("이 파일을 편집기로 열어 한도를 고친다. 확인은 `kog config`")
        return 0
    if a.cmd == "config":
        print(cfg_path)
        exists = cfg_path.exists()
        print(cfg_path.read_text(encoding="utf-8-sig", errors="replace") if exists else "(파일 없음)")
        config = _load_config()
        if config is None:
            return 2
        if not exists:
            print("기본값을 쓴다 — 파일을 만들려면 `kog init`")
        print(config)
        return 0
    if a.cmd == "status":
        print("비상정지: " + ("켜짐" if is_stopped(home) else "꺼짐"))
        try:
            s = State.load(state_dir(), time.time())
        except StateError as exc:
            print(exc)
            return 2
        print(f"날짜 {s.date} · 오늘 매수 시도 {s.total}건 · 종목별 {s.by_code or '{}'}")
        if _load_config() is None:
            print("매수·정정이 막혀 있다 — 설정 파일을 고친다")
            return 2
        return 0
    if a.cmd == "stop":
        home.mkdir(parents=True, exist_ok=True)
        (home / STOP_FILE).write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
        print("비상정지 켜짐 — 매수·정정이 막힌다. 매도·취소는 된다. 풀 때는 `kog resume`")
        return 0
    if a.cmd == "resume":
        (home / STOP_FILE).unlink(missing_ok=True)
        print("비상정지 풀림")
        return 0
    if a.cmd == "check":
        return _check(a.command)
    return 1


if __name__ == "__main__":
    sys.exit(main())
