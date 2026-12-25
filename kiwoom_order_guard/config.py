"""설정과 상태 파일 위치.

설정은 사람이 직접 고친다. 에이전트가 이 폴더를 건드리는 도구 호출은 훅이 막는다(:mod:`.protect`).
상태(횟수·최근 주문·초기화 표시)는 설정과 다른 폴더에 둔다 — 설정 폴더를 통째로 옮겨도
"한 번 초기화했는데 설정이 없다"는 걸 알아채고 주문을 막는다.
"""

from __future__ import annotations

import math
import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from difflib import get_close_matches
from pathlib import Path

from .parse import is_stock_code

__all__ = ["DEFAULT_TOML", "INIT_MARKER", "MAX_WINDOW_SEC", "Config", "config_dir", "load_config", "readable_part", "state_dir"]

INIT_MARKER = "initialized"
MAX_WINDOW_SEC = 86_400  # 반복 차단 시간의 최댓값이자 최근 매수를 보관하는 기간(:mod:`.state`)


def _guard_home() -> Path | None:
    """`~` 와 상대 경로는 홈 기준으로 푼다. 훅과 `kog` 는 실행 폴더가 달라 그대로 쓰면 서로 다른 곳을 본다."""
    env = os.environ.get("KIWOOM_ORDER_GUARD_HOME")
    if not env:
        return None
    path = Path(env)
    return path if path.is_absolute() else Path.home() / path.expanduser()  # 홈을 모르는 환경에서도 절대 경로는 된다


def _base(variable: str, *default: str) -> Path:
    """비었거나 상대 경로면 홈 아래 기본값(XDG 규격: 상대 경로는 무시한다)."""
    value = Path(os.environ.get(variable) or "")
    return value if value.is_absolute() else Path.home().joinpath(*default)


def config_dir() -> Path:
    if home := _guard_home():
        return home
    if sys.platform == "win32":
        return _base("APPDATA") / "kiwoom-order-guard"
    return _base("XDG_CONFIG_HOME", ".config") / "kiwoom-order-guard"


def state_dir() -> Path:
    if home := _guard_home():
        return home / "state"
    if sys.platform == "win32":
        return _base("LOCALAPPDATA") / "kiwoom-order-guard" / "state"
    return _base("XDG_STATE_HOME", ".local", "state") / "kiwoom-order-guard"


@dataclass(frozen=True)
class Config:
    # 금액·수량 (매수와 정정에 적용. 매도는 보유분 청산을 막지 않도록 기본 제외)
    max_notional_krw: int = 1_000_000      # 국내 지정가 1건 금액 상한(수량×단가)
    max_qty: int = 1_000                   # 1건 수량 상한
    apply_caps_to_sell: bool = False
    # 시장가류(단가 없음)는 금액을 알 수 없다
    allow_market_buy: bool = False
    allow_market_sell: bool = True
    # 반복·횟수 — 매수만 센다. 실제로 실행된 호출만 기록한다(PostToolUse). 체결 수가 아니다
    duplicate_window_sec: int = 120
    max_orders_per_day: int = 20
    max_orders_per_code: int = 5
    # 종목. blocklist 는 매도에도 건다(보유 종목을 에이전트가 팔지 못하게). whitelist 는 매수만
    blocklist: frozenset[str] = field(default_factory=frozenset)
    whitelist: frozenset[str] = field(default_factory=frozenset)
    # 해외는 USD. 0 = 해외 신규 매수 차단
    max_notional_usd: float = 1_000.0
    # 가드가 금액을 읽지 못하는 쓰기 명령
    allow_overseas_modify: bool = False    # 해외 정정은 잔량 전체 단가가 바뀌는데 수량을 모른다
    allow_fx: bool = False                 # 환전(overseas exchange request)


DEFAULT_TOML = """\
# kiwoom-order-guard 설정 — 사람이 직접 고친다. AI 에이전트의 수정은 훅이 막는다.
max_notional_krw = 1000000     # 국내 지정가 1건 금액 상한(원)
max_qty = 1000                 # 1건 수량 상한
apply_caps_to_sell = false     # true 면 매도에도 금액·수량 상한
allow_market_buy = false       # 시장가류 매수 허용 여부(금액을 미리 알 수 없다)
allow_market_sell = true
duplicate_window_sec = 120     # 같은 매수(종목·수량·단가) 반복 차단 시간(초, 0 = 끔, 최대 86400)
max_orders_per_day = 20        # 하루 매수 시도 상한(0 = 끔)
max_orders_per_code = 5        # 종목당 하루 매수 시도 상한(0 = 끔)
max_notional_usd = 1000.0      # 해외 지정가 1건 상한(USD, 0 = 해외 신규 매수 차단)
allow_overseas_modify = false  # 해외 정정 허용
allow_fx = false               # 환전 허용
blocklist = []                 # 항상 차단할 종목코드(매수·매도 모두)
whitelist = []                 # 비어 있지 않으면 이 종목만 매수 허용
"""


def _coerce(name: str, value: object, default: object, path: Path) -> object:
    def bad(expected: str) -> ValueError:
        return ValueError(f"{name} 의 값이 틀림({value!r}) — {expected} ({path})")

    if isinstance(default, frozenset):
        if not isinstance(value, list) or not all(isinstance(v, str | int) and not isinstance(v, bool) for v in value):
            raise bad('["005930"] 처럼 목록으로 적는다')
        codes = frozenset(str(v).strip().upper() for v in value)
        if wrong := sorted(c for c in codes if not is_stock_code(c)):
            # 어떤 주문과도 맞지 않는 값은 조용히 안 걸린다(005930 을 5930·A005930·삼성전자로 적은 경우)
            raise ValueError(f'{name} 에 종목코드가 아닌 값: {", ".join(wrong)} — "005930" 처럼 적는다 ({path})')
        return codes
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise bad("true 또는 false 로 적는다(따옴표 없이)")
        return value
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise bad("0 이상의 정수로 적는다(따옴표·쉼표 없이)")
        if name == "duplicate_window_sec" and value > MAX_WINDOW_SEC:
            raise ValueError(f"{name} 는 {MAX_WINDOW_SEC}(하루)까지 — {path}")
        return value
    if isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
            raise bad("0 이상의 숫자로 적는다(따옴표·쉼표 없이)")
        return float(value)
    raise TypeError(name)  # Config 에 새 형식의 필드를 더했을 때만


def readable_part(path: Path | None = None) -> Config:
    """:func:`load_config` 가 실패한 파일에서 읽을 수 있는 항목만. 오타 하나로 사람이 건 매도 규칙까지 사라지지 않게."""
    path = path or config_dir() / "config.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return Config()
    default, kept = Config(), {}
    for f in fields(Config):
        value = data.get(f.name)
        if f.name == "blocklist" and isinstance(value, list):
            value = [v for v in value if isinstance(v, str | int) and not isinstance(v, bool)
                     and is_stock_code(str(v).strip().upper())]
        try:
            if value is not None:
                kept[f.name] = _coerce(f.name, value, getattr(default, f.name), path)
        except ValueError:
            continue
    return Config(**kept)


def load_config(path: Path | None = None) -> Config:
    """없으면 기본값. 오타·형식 오류는 ValueError — 조용히 무시하면 사람이 건 한도가 안 걸린다."""
    path = path or config_dir() / "config.toml"
    try:
        text = path.read_text(encoding="utf-8-sig")  # Windows 편집기가 붙이는 BOM
    except FileNotFoundError:
        if path.is_symlink() or (state_dir() / INIT_MARKER).exists():
            raise ValueError(f"설정 파일이 사라졌다({path}) — 사람이 `kog init` 으로 다시 만든다") from None
        return Config()
    except UnicodeDecodeError as exc:
        raise ValueError(f"설정 파일이 UTF-8 이 아님 — UTF-8 로 다시 저장한다 ({path})") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"설정 파일 문법 오류 — {exc} ({path}). 숫자는 쉼표 없이, true·false 는 소문자로, "
                         '종목코드는 "005930" 처럼 따옴표로 적는다') from exc
    default = Config()
    known = {f.name for f in fields(Config)}
    unknown = sorted(set(data) - known)
    if unknown:
        close = [m for k in unknown for m in get_close_matches(k, known, n=1)]
        hint = f" — {', '.join(close)} 인가?" if close else ""
        raise ValueError(f"알 수 없는 설정 키: {', '.join(unknown)}{hint} ({path})")
    return Config(**{k: _coerce(k, v, getattr(default, k), path) for k, v in data.items()})
