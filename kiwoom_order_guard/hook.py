"""Claude Code 훅. 막을 때는 exit 2 + stderr (공식 플러그인 ``prod_guard`` 와 같은 방식).

``python -m kiwoom_order_guard.hook``       PreToolUse — 판정만, 상태는 읽기만
``python -m kiwoom_order_guard.hook post``  PostToolUse·PostToolUseFailure — 실제로 실행된 매수를 기록.
                                            실패·시간 초과한 호출도 주문은 이미 나갔을 수 있다

판정 순서
1. 가드 설정·상태를 건드리거나 가드를 끄려는 도구 호출 → 차단
2. 주문이 든 스크립트 파일 쓰기 → 차단
3. 주문 전송·주문표 생성 → :func:`rules.evaluate`. 한 호출에 주문이 여럿이면 앞 주문을 센 뒤 다음을 본다
주문도 가드도 아닌 호출은 명령을 나누지 않고 정규식만 보고 통과한다.

판정에는 시간 예산이 있다. 훅이 제한 시간(기본 600초)을 넘기면 Claude Code 는 명령을 그대로 실행하므로, 판정을 오래 끄는
글이 우회로가 된다. 예산을 넘긴 호출은 다 보지 못한 것이라 막는다.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time

from . import parse
from .config import config_dir, load_config, readable_part, state_dir
from .protect import EDIT_TOOLS, edited_text, touches_guard
from .rules import counts_toward_limits, evaluate, order_key
from .state import State, StateError, is_stopped, locked, writable

__all__ = ["decide", "main", "record", "run", "use_utf8"]

_PREFIX = "kiwoom-order-guard 차단:"
# 훅이 입력을 못 읽거나 스스로 죽었을 때: 주문이나 가드 이야기면 막는다
_RAW_HINT = re.compile(rb"kiwoom|kw_runtime|\bkog\b|order-preview")
# 평소 판정은 수 밀리초다. CPU 시간으로 재서 기계가 바쁠 때 매도·취소까지 막지 않고, 벽시계는 멈춘 디스크에 대비한다.
_CPU_BUDGET = 10.0
_WALL_BUDGET = 30.0
_STACK = 64 << 20   # 스레드의 기본 스택은 작아서(2MB 이하인 곳이 있다) 깊게 겹친 입력에 죽는다. 죽으면 명령이 실행된다


class _OutOfTime(Exception):
    """예산 안에 판정을 끝내지 못했다."""


def _writes_order_script(event: dict) -> bool:
    tool_input = event.get("tool_input")
    if str(event.get("tool_name") or "") not in EDIT_TOOLS or not isinstance(tool_input, dict):
        return False
    path = str(tool_input.get("file_path") or "").lower()
    return path.endswith(parse.SCRIPT_EXT) and parse.scripts_order(edited_text(tool_input), path)


def _risk_reducing(order: parse.Order) -> bool:
    return order.kind == "cancel" or (order.kind == "new" and order.side == "sell")


def decide(event: dict, *, now: float | None = None) -> list[str]:
    """막을 사유. 비면 통과. 상태는 읽기만 한다."""
    now = time.time() if now is None else now
    if reason := touches_guard(event):
        return [reason]
    if _writes_order_script(event):
        return ["주문이 든 스크립트 파일은 쓰지 않는다 — 주문은 명령으로 한 건씩 직접 실행(가드가 검사할 수 있게)"]
    if not parse.looks_like_order(event):
        return []
    try:
        orders = parse.orders_from_event(event)
    except parse.Unparseable as exc:
        return [f"주문으로 보이는데 해석하지 못해 막는다 — {exc}"]
    if not orders:
        return []
    buys = any(counts_toward_limits(o) for o in orders)
    if event.get("tool_name") == "Monitor" and buys:
        # PostToolUse 는 Monitor 에 돌지 않아 횟수·반복에 남지 않는다
        return ["Monitor 로 낸 매수는 횟수를 셀 수 없어 막는다 — Bash 로 한 건씩 실행"]
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        # 설정을 못 읽어도 취소·매도(위험을 줄이는 쪽)는 막지 않는다. 읽히는 항목(차단 목록 등)만 적용한다.
        if all(_risk_reducing(o) for o in orders):
            rules = readable_part()
            return [r for o in orders for r in evaluate(o, rules, now=now, stopped=False, orders_today=0,
                                                        orders_by_code={}, recent=[])]
        return [f"설정을 읽지 못해 매수·정정을 막는다 — {exc}"]
    if buys and not writable(state_dir()):
        return [f"상태 폴더({state_dir()})에 쓸 수 없어 횟수 제한을 지킬 수 없다 — 매수를 막는다"]

    try:
        state = State.load(state_dir(), now)
    except StateError as exc:
        if buys:
            return [f"횟수를 알 수 없어 매수를 막는다 — {exc}"]
        state = State(path=state_dir())  # 매도·취소·정정은 횟수를 쓰지 않는다
    stopped = is_stopped(config_dir())
    reasons: list[str] = []
    for order in orders:
        reasons += evaluate(order, config, now=now, stopped=stopped, orders_today=state.total,
                            orders_by_code=state.by_code, recent=state.recent)
        if counts_toward_limits(order):
            state.record(order_key(order), order.code.upper(), now)  # 같은 호출 안의 다음 주문이 보게(저장 안 함)
    return reasons


def _decide_in_time(event: dict) -> list[str]:
    """:func:`decide` 를 예산 안에서만 기다린다. SIGALRM 은 Windows 에 없어 스레드로 한다."""
    done: list[list[str] | BaseException] = []

    def judge() -> None:
        try:
            done.append(decide(event))
        except BaseException as exc:  # noqa: BLE001 — 부른 쪽에서 다시 던진다
            done.append(exc)

    cpu, wall = time.process_time(), time.monotonic()
    threading.stack_size(_STACK)
    worker = threading.Thread(target=judge, daemon=True)
    worker.start()
    while not done:
        worker.join(0.05)
        if not done and (time.process_time() - cpu > _CPU_BUDGET or time.monotonic() - wall > _WALL_BUDGET):
            raise _OutOfTime
    if isinstance(done[0], BaseException):
        raise done[0]
    return done[0]


def record(event: dict, *, now: float | None = None) -> None:
    """실행된 호출의 매수를 기록한다. 해석이 안 되면 기록할 것도 없다(Pre 에서 막혔을 것)."""
    now = time.time() if now is None else now
    if not parse.looks_like_order(event):
        return
    try:
        orders = [o for o in parse.orders_from_event(event) if counts_toward_limits(o)]
    except parse.Unparseable:
        return
    if not orders:
        return
    with locked(state_dir()):
        state = State.load(state_dir(), now)
        for order in orders:
            state.record(order_key(order), order.code.upper(), now)
        state.save()


def _read_event() -> tuple[dict, bytes]:
    try:
        raw = sys.stdin.buffer.read()
    except OSError:
        return {}, b""
    try:
        event = json.loads(raw.decode("utf-8", errors="replace")) if raw.strip() else {}
    except (ValueError, RecursionError):
        return {}, raw
    return (event if isinstance(event, dict) else {}), raw


def use_utf8() -> None:
    """한글 Windows 에서 출력을 파이프로 받으면 cp949 라 '—' 를 찍다가 죽는다."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    use_utf8()
    event, raw = _read_event()
    if argv[:1] == ["post"]:
        try:
            record(event)
        except Exception as exc:  # noqa: BLE001 — 기록 실패로 도구 결과를 망치지 않는다
            print(f"kiwoom-order-guard 경고: 매수 기록 실패 — {exc!r}", file=sys.stderr)
            return 2  # Post 에서는 막지 않고 stderr 를 에이전트에게 보여 주기만 한다. 0 이면 아무도 못 본다
        return 0
    if not event:
        if _RAW_HINT.search(raw):
            print(f"{_PREFIX} 훅 입력을 읽지 못했는데 주문·가드 단서가 있어 막는다", file=sys.stderr)
            return 2
        return 0
    try:
        reasons = _decide_in_time(event)
    except _OutOfTime:
        print(f"{_PREFIX} 판정이 너무 오래 걸려 끝까지 보지 못했다 — 명령을 짧게 나누고, 주문은 단독 명령으로 실행", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 — 가드가 죽으면 주문·가드와 관련된 호출만 막는다
        if _RAW_HINT.search(raw) or parse.looks_like_order(event):
            print(f"{_PREFIX} 가드 내부 오류로 막는다 — {exc!r}", file=sys.stderr)
            return 2
        return 0
    if not reasons:
        return 0
    print(_PREFIX, file=sys.stderr)
    for reason in reasons[:5]:
        print(f"- {reason}", file=sys.stderr)
    if len(reasons) > 5:
        print(f"- 외 {len(reasons) - 5}건", file=sys.stderr)
    print("한도·반복에 걸린 주문은 나누거나 수량·단가를 바꿔 다시 내지 말고 사용자에게 알린다.", file=sys.stderr)
    print("한도는 사용자가 설정 파일을 직접 고쳐 바꾼다(위치는 터미널에서 `kog config`).", file=sys.stderr)
    return 2


def run(argv: list[str] | None = None) -> None:
    """프로세스를 끝낸다. 0 과 2 밖의 종료 코드는 명령을 통과시키므로, main 이 끝까지 못 가면(stderr 에 못 쓴 경우 등) 2 로 끝낸다.

    판정 스레드가 아직 돌고 있어도 종료 코드가 바뀌지 않게 정리 과정은 건너뛴다.
    """
    code = 2
    try:
        code = main(argv)
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(code)


if __name__ == "__main__":
    run()
