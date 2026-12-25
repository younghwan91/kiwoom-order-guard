"""훅 이벤트에서 주문을 꺼낸다.

세 경로만 본다. 입력 모양은 전부 공식 자료에서 가져왔다(추측 금지 — 틀리면 가드가 조용히 통과시킨다).

1. 플러그인: ``python -m kw_runtime.cli order-preview --side buy --symbol 005930 --qty 10
   --order-type limit --price 70000`` (Kiwoom-Plugin ``skills/kiwoom-order/SKILL.md``, ``kw_runtime/cli.py``).
   전송(``order-confirm``)은 프리뷰가 만든 주문표 ID 만 받으므로 프리뷰에서 막으면 주문표가 생기지 않는다.
   이 argparse 는 ``allow_abbrev`` 가 기본값(True)이라 ``--mark`` 같은 줄임 플래그도 먹는다 → 아는 플래그 밖은 막는다.
2. CLI 직접: ``kiwoomcli domestic orders buy --code 005930 --qty 1 --order-type limit --price 70000 --confirm``
   (kwcli 1.0.3 ``maps/arguments.csv``). ``--confirm`` 이 없으면 미전송 프리뷰라 보지 않는다.
3. MCP: ``kiwoom_order_submit(command_path, options, confirm)`` (kiwoom-exec ``server.py``).
   ``options`` 키는 ``order_type`` 이든 ``order-type`` 이든 CLI 에선 같은 플래그가 되고, ``None``·``False`` 값은
   빠진다(``options_to_args``).

탐지는 넓게, 해석은 좁게: 원문이 주문처럼 보이는데(공식 ``prod_guard`` 처럼 정규식) 구조 해석으로 모든 호출을
설명하지 못하면 :class:`Unparseable` — 호출부는 막는다. ``bash -c``·``$( )``·반복문 안의 주문이 여기 걸린다.
구조 해석은 :mod:`.shell` 이 셸과 같은 방식으로 나눈 단어 위에서 한다.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

from .code import runs_code, sends_order
from .shell import (
    Body,
    Segment,
    ShellSyntaxError,
    Unparseable,
    command_words,
    is_text_only,
    program,
    split,
    substitutes,
    substitutions,
)
from .stored import ARRAY_NAME, LOOP_ANY, LOOP_HEADS, repeated_runs

__all__ = ["COMMAND_KEYS", "SCRIPT_EXT", "SHELL_TOOLS", "Order", "Unparseable", "is_stock_code", "looks_like_order", "orderish_text", "orders_from_event",
           "scripts_order"]

# 셸 명령을 tool_input.command 로 받는 도구. hooks.json 매처에 Monitor 를 적어야 Monitor 로 들어온다 —
# Bash 만 적으면 같은 명령이 Bash 호출로 와서, 기록되지 않는 매수를 가려낼 수 없다(Claude Code 훅 문서).
SHELL_TOOLS = {"Bash", "PowerShell", "Monitor"}
COMMAND_KEYS = ("command", "cmd", "script")   # MCP 셸 도구가 명령을 받는 필드
SCRIPT_EXT = (".sh", ".bash", ".zsh", ".py", ".ps1", ".bat", ".cmd")

_CONTINUATION = re.compile(r"\\\r?\n")
_COMMENT = re.compile(r"(?<!\S)#[^\n]*")   # 여러 줄 목록의 항목 사이에 낄 수 있다
_PS_ESCAPE = re.compile(r"`(?:\r?\n)?")
_WRITE = r"(?:buy|sell|modify|cancel|credit-\w+|gold-\w+)\b"
# 따옴표·백슬래시를 지운 원문에서 찾는다 — 실행 파일 이름과 무관하게(`$KW`, `ki''woomcli` 도 걸리게).
# 단어 사이의 쉼표는 파이썬 인자 목록(["orders", "buy", …])이다.
_SENDS = re.compile(rf"\borders[\s,]+{_WRITE}|\bexchange[\s,]+request\b")
_CONFIRM = re.compile(r"--confirm(?![\w-])")
_PREVIEW = re.compile(r"(?<![\w./-])order-preview(?![\w/*-]|\.(?:md|py|js|ts|json|txt|sh|toml|ya?ml|html|\*))")
# 구조 해석을 해 볼 만한 명령: --confirm 이나 주문 동작이 변수 안에 숨어 있을 수 있다.
_CANDIDATE = re.compile(rf"\borders[\s,]+(?:{_WRITE}|\$)|\bexchange[\s,]+request\b|\border-preview\b"
                        r"|\b(?:domestic|overseas)[\s,]+orders\b")
# 주문 명령을 변수·함수·별칭에 담고 --confirm 은 따로 붙이는 형태
_STORED = re.compile(rf"\borders[\s,]+{_WRITE}|\bexchange[\s,]+request\b|\b(?:domestic|overseas)[\s,]+orders(?:$|[\s,]*[\])]|\s+\$)")
# 만들어 둔 목록에 덧붙이는 중인가: args+=( / cmd.append( 의 괄호 앞 단어
_APPENDS = re.compile(r"(?:=|\[|\.(?:append|extend|insert))$")
_BRACKET = re.compile(r"[\[\]()]")
_LIST_ITEMS = re.compile(r"[\"'](?:\s*,|[ \t]*\r?\n\s*[\"'])")   # "a", 또는 이어 붙는 "a"⏎"b"
_TEXT_SINKS = {"tee", "jq", "sort", "uniq", "cut", "tr", "sed", "awk", "base64", "nl", "column", "fold", "pbcopy", "xclip"}
_SCHEDULERS = {"crontab", "at", "batch", "schtasks"}
_SQUASH = re.compile(r"[\"'\\]")
# 주문 명령의 일부가 변수에 들어 있을 수 있는 명령: kiwoomcli domestic $g buy … --confirm / 인터프리터에 넘기는 코드
_CLI_WORD = re.compile(r"kiwoom_?cli|\b(?:domestic|overseas|orders)\b")
_INTERPRETER = re.compile(r"\b(?:python|node|deno|bun|perl|ruby|php)")
_SCRIPT_FILE = re.compile(rf"(?i)(?:{'|'.join(map(re.escape, SCRIPT_EXT))})\b")
_CLI_NAMES = {"kiwoomcli", "kiwoom_cli", "domestic", "overseas", "orders", "exchange"}
# 값 하나가 여러 인자로 펼쳐지는 모양: bash 의 {KRX,--qty,5000}, PowerShell 의 @more
_SPREADS = re.compile(r"\{.*(?:,|\.\.).*\}|^@")
_MCP_SUBMIT = re.compile(r"^mcp__.+__kiwoom_order_submit$")
# kwcli 1.0.3 api_commands.csv 에서 safety_policy=order_write 인 명령 전부.
_WRITE_ORDERS = {
    "buy", "sell", "modify", "cancel",
    "credit-buy", "credit-sell", "credit-modify", "credit-cancel",
    "gold-buy", "gold-sell", "gold-modify", "gold-cancel",
}
# 플러그인 order-preview 의 argparse 플래그(kw_runtime/cli.py).
_PLUGIN_FLAGS = {"kind", "side", "symbol", "qty", "order-type", "price", "market", "exchange", "order-id", "stop-price"}
_OVERSEAS_EXCHANGES = {"NASDAQ", "NYSE", "AMEX"}
_DOMESTIC_EXCHANGES = {"KRX", "NXT", "SOR"}
_DOMESTIC_CODE = re.compile(r"^[0-9][0-9A-Z]{5}$")
_GOLD_CODE = re.compile(r"^M0402\d{4}$")  # kwcli 금 현물 코드(M04020000·M04020100)
_TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
# 단가가 실제로 쓰이는 주문 유형(kwcli ``maps/order_price_policies.csv`` 의 required, 플러그인 ``PRICED_ORDER_TYPES``).
# 그 밖의 유형은 플러그인이 --price 를 조용히 버리고 시장가로 내므로, 적혀 있어도 단가로 믿지 않는다.
PRICED = {"limit", "conditional-limit", "after-hours-single", "limit-ioc", "limit-fok", "stop-limit",
           "vwap-limit", "twap-limit", "loc"}
_FALSY = {False, None, "false", "False", "0", ""}  # False == 0


@dataclass(frozen=True)
class Order:
    source: str            # plugin-preview | kiwoomcli | mcp
    kind: str              # new | modify | cancel | fx(환전)
    side: str              # buy | sell | "" (정정·취소는 모를 수 있다)
    code: str
    qty: int
    price: float | None    # 지정가 단가(국내 원, 해외 USD). 시장가류는 None
    order_type: str
    market: str = "domestic"

    @property
    def notional(self) -> float | None:
        return None if self.price is None else self.qty * self.price


def orderish_text(text: str) -> bool:
    """따옴표를 지운 글이 주문 전송·주문표 생성처럼 보이나(스크립트 파일 검사에도 쓴다)."""
    text = _SQUASH.sub("", text)
    if _PREVIEW.search(text):
        return True
    sends = _SENDS.search(text)
    return bool(sends and _CONFIRM.search(text, sends.end()))


def _uncommented(text: str) -> tuple[str, str]:
    """원문과 주석을 지운 글. ``#`` 이 따옴표 안의 글자일 수도 있어 둘 다 본다."""
    return text, _COMMENT.sub("", text)


def looks_like_order(event: dict) -> bool:
    name = str(event.get("tool_name") or "")
    if _MCP_SUBMIT.match(name):
        return True
    if name not in SHELL_TOOLS and not name.startswith("mcp__"):
        return False
    return _names_order(event) or _may_hide_order(event)


def _names_order(event: dict) -> bool:
    return any(_CANDIDATE.search(_SQUASH.sub("", t)) for t in _uncommented(_joined(event)))


def _may_hide_order(event: dict) -> bool:
    text = _SQUASH.sub("", _joined(event))
    return bool(_CLI_WORD.search(text) and (_INTERPRETER.search(text) or _SCRIPT_FILE.search(text) or ("$" in text and _CONFIRM.search(text))))


def orders_from_event(event: dict) -> list[Order]:
    """이 도구 호출이 전송(또는 주문표 생성)하려는 주문들. 주문이 없으면 빈 목록."""
    name = str(event.get("tool_name") or "")
    tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if _MCP_SUBMIT.match(name):
        return _from_mcp(tool_input)
    if not looks_like_order(event):
        return []
    if _may_hide_order(event):
        try:
            _reject_hidden(split(_command(event), powershell=name == "PowerShell", functions=True))
        except ShellSyntaxError as exc:
            if sends_order(_command(event), python=False):
                raise Unparseable(_IN_CODE) from exc
    if not _names_order(event):
        return []
    try:
        segments = split(_command(event), powershell=name == "PowerShell")
    except ShellSyntaxError as exc:
        text = _SQUASH.sub("", _joined(event))
        if orderish_text(text) or _CONFIRM.search(text):
            raise Unparseable(str(exc)) from exc
        return []
    return _from_segments(segments)


def _command(event: dict) -> str:
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return ""
    if not str(event.get("tool_name") or "").startswith("mcp__"):
        return str(tool_input.get("command") or "")
    values = [tool_input.get(k) or "" for k in COMMAND_KEYS]
    args = tool_input.get("args") or tool_input.get("arguments")
    if isinstance(args, list):   # {"command": "kiwoomcli", "args": ["domestic", …]}
        values = [f"{' '.join(map(str, v)) if isinstance(v, list) else v} {' '.join(map(str, args))}" for v in values if v]
    return "\n".join(" ".join(map(str, v)) if isinstance(v, list) else str(v) for v in values).strip("\n")


def _joined(event: dict) -> str:
    """탐지용 원문: 줄 잇기를 붙이고, PowerShell 이면 이스케이프 문자(백틱)를 지운다."""
    command = _CONTINUATION.sub("", _command(event))
    return _PS_ESCAPE.sub("", command) if event.get("tool_name") == "PowerShell" else command


def _from_segments(segments: list[Segment]) -> list[Order]:
    orders: list[Order] = []
    live = [s for s in segments if not is_text_only(command_words(s.words))]
    any_order = any(orderish_text(" ".join(s.words)) for s in segments)   # echo 한 글을 뒤의 반복문이 실행할 수 있다
    # 구간마다, 그리고 이어 붙여서도 본다 — 파이썬 목록은 "orders", 와 "buy", 가 다른 줄에 있을 수 있다
    texts = [_SQUASH.sub("", " ".join(s.words)) for s in live]
    stored = any(_STORED.search(t) for t in [*texts, " ".join(texts)])
    documents = _documents(segments)
    bodies = list({id(s.body): s.body for s in segments if s.body}.values())
    if any(id(b) in documents and _wraps_order(b.text) for b in bodies):
        raise Unparseable("여러 줄로 나눈 인자 목록 안의 주문은 해석하지 않는다 — 주문 명령 전체를 한 줄로 직접 실행")
    if any(t.lower().endswith(SCRIPT_EXT) for s in segments for t in _files_written(s)) and any(
            [*(orderish_text(" ".join(s.words)) for s in segments), *(_scripted(b) for b in bodies)]):
        raise Unparseable("주문이 든 스크립트 파일은 쓰지 않는다 — 주문은 명령으로 한 건씩 직접 실행")
    order_arrays: set[str] = set()
    for before, seg in zip([Segment(), *segments], segments, strict=False):
        words = command_words(seg.words)
        array = ARRAY_NAME.match(before.words[-1]) if before.words else None
        if array and array[2] and array[1] in order_arrays:   # args+=(--qty 5000): 뒤의 값이 이긴다
            raise Unparseable("주문이 든 배열에 덧붙인 인자는 해석하지 않는다 — 주문 명령 전체를 한 줄로 직접 실행")
        text_only = is_text_only(words)
        given = seg.words[:len(seg.words) - len(words)]   # GIT_EDITOR='…' git commit 처럼 앞에 붙은 변수
        for tok in [*given, *seg.outputs, *seg.inputs]:
            if orderish_text(tok) and (tok in given or substitutes(tok)):
                raise Unparseable("변수나 파일 자리에 든 주문은 해석하지 않는다 — 주문 명령을 그대로 실행")
        # kog check 와 글자만 다루는 명령(grep·echo·git…)은 인자를 실행하지 않는다 — 단 $( )·백틱은 셸이 실행한다
        for tok in seg.words:
            runs = substitutes(tok)
            if tok != "order-preview" and orderish_text(tok) and (runs or not text_only):
                raise Unparseable("따옴표·bash -c·$( ) 로 감싼 주문 명령은 해석하지 않는다 — 실제로 낼 주문이면 감싸지 말고 "
                                  "한 건으로, 판정만 볼 때는 kog check '<명령>' 으로")
        if text_only:
            # 인자를 그대로 내보내는 것은 echo·printf 뿐이다(grep 의 인자는 검색어)
            text = " ".join(words)
            if orderish_text(text) and any(substitutes(w) for w in words):
                raise Unparseable("$( ) 와 함께 적힌 주문 글은 해석하지 않는다 — 주문 명령을 그대로 실행")
            if program(words) in ("echo", "printf") and orderish_text(text) and (
                    seg.feeds_runner or (seg.next is not None and not _only_text(seg.next))):
                raise Unparseable("셸로 넘기는 주문 글은 해석하지 않는다 — 주문 명령을 그대로 실행")
            continue
        repeats = bool(words) and (words[0].lower() in LOOP_HEADS or words[0] == "%"
                                   or bool(LOOP_ANY.intersection(w.lower() for w in words)))
        if repeats and (_mentions_order(words) or (any_order and not _xargs_reads(words))):
            raise Unparseable("반복문·xargs·find -exec 안의 주문은 보지 않는다 — 주문은 한 건씩 단독 명령으로")
        order = _from_words(words)
        if order is not None:
            orders.append(order)
            if seg.ends == "(":   # PowerShell: --exchange ($more)
                raise Unparseable("괄호로 넘긴 인자는 해석하지 않는다 — 값을 그대로 적는다")
            if seg.starts == "{" and before.words and before.words[-1] == "=":   # PowerShell: $b = { 주문 }; & $b; & $b
                raise Unparseable("변수에 담은 스크립트 블록은 몇 번 실행하는지 셀 수 없다 — 주문 명령 전체를 한 줄로 직접 실행")
            if array:
                order_arrays.add(array[1])
        elif stored and _CONFIRM.search(" ".join(seg.words)) and not (
                id(seg.body) in documents and _explains_flag(words, before)):
            raise Unparseable("변수·함수·별칭에 담은 주문은 해석하지 않는다 — 주문 명령 전체를 한 줄로 직접 실행")
    if orders and any(program(command_words(s.words)) in _SCHEDULERS for s in segments):
        raise Unparseable("예약 실행(crontab·at)하는 주문은 횟수를 셀 수 없어 막는다")
    return orders + repeated_runs(segments, _from_words, documents)


_IN_CODE = "코드가 만드는 주문은 해석하지 않는다(일부가 변수에 있어도) — 주문 명령 전체를 한 줄로 직접 실행"


def scripts_order(text: str, path: str) -> bool:
    """스크립트 파일에 쓰는 글이 주문을 보내나. 매수·매도 구분 같은 일부가 변수에 있어도 찾는다."""
    return orderish_text(text) or sends_order(text, python=path.lower().endswith(".py"))


def _reject_hidden(segments: list[Segment], depth: int = 0) -> None:
    """주문 명령의 일부가 변수에 있는 구간과, 주문을 만드는 코드를 막는다."""
    documents = _documents(segments)
    live = [s for s in segments if id(s.body) not in documents]
    for body in {id(s.body): s.body for s in segments if s.body}.values():
        if body.host and _runs_as_code(body, segments, documents) and sends_order(body.text):
            raise Unparseable(_IN_CODE)
    for seg in live:
        words = command_words(seg.words)
        if is_text_only(words):
            words = []
        elif any(w == "--confirm" or w.startswith("--confirm=") for w in words):
            path = words[:next(i for i, w in enumerate(words) if w.startswith("--"))]
            if any(map(_expands, path[1:])) and _CLI_NAMES.intersection(program([w]) for w in path):
                raise Unparseable("주문 명령의 일부가 변수임 — 주문 명령 전체를 한 줄로 직접 실행")
        coded = any(runs_code(program([w])) for w in words)
        for word in words if coded else ():
            if len(word) > 20 and sends_order(word):
                raise Unparseable(_IN_CODE)
        if depth > 5:
            continue
        for word in seg.words:   # out=$(python3 -c '…'), bash -c "python3 -c …"
            if not _INTERPRETER.search(word):
                continue
            inner = [word] if words and not coded and re.search(r"\s", word) else []
            try:
                inner += substitutions(word) if substitutes(word) else []
                for command in inner:
                    _reject_hidden(split(command, functions=True), depth + 1)
            except ShellSyntaxError:
                if sends_order(word, python=False):
                    raise Unparseable(_IN_CODE) from None


def _runs_as_code(body: Body, segments: list[Segment], documents: set[int]) -> bool:
    """셸이 아닌 프로그램에 넘기거나 스크립트로 쓰는 본문인가. 셸에 넘기는 본문은 구간으로 나눠 따로 본다."""
    if id(body) not in documents:
        return not body.host.takes_shell
    files = _files_written(body.host)
    if any(f.lower().endswith(SCRIPT_EXT) for f in files):
        return True
    return any(f in s.words or f in s.inputs for s in segments if s is not body.host and not is_text_only(command_words(s.words))
               for f in files)


def _documents(segments: list[Segment]) -> set[int]:
    """실행되지 않고 글로만 남는 본문(``cat > NOTES.md <<EOF``, ``git commit -F - <<EOF``)의 id."""
    stays_text: set[int] = set()
    for seg in reversed(segments):   # 파이프로 받는 쪽이 늘 뒤에 있다
        if _only_text(seg) and (seg.next is None or id(seg.next) in stays_text):
            stays_text.add(id(seg))
    return {id(s.body) for s in segments if s.body and id(s.body.host) in stays_text}


def _explains_flag(words: list[str], before: Segment) -> bool:
    """문서에서 플래그로 시작하는 설명 줄인가(``- `--confirm` sends it``). ``args+=(--confirm)`` 은 아니다."""
    return bool(words) and words[0].lstrip("`").startswith("-") and not (
        before.words and _APPENDS.search(before.words[-1]))


def _wraps_order(text: str) -> bool:
    """괄호 안에서 여러 줄로 나눈 인자 목록(``run(["orders", "buy",⏎ "--confirm"])``)에 주문이 있나."""
    level = start = 0
    spans = []
    for m in _BRACKET.finditer(text):
        if m.group() in "[(":
            start = start if level else m.start()
            level += 1
        elif level:
            level -= 1
            if not level:
                spans.append(text[start:m.end()])
    if level:
        spans.append(text[start:])   # 닫히지 않은 괄호: 끝까지 목록일 수 있다
    return any("\n" in s and _LIST_ITEMS.search(s) and any(map(orderish_text, _uncommented(s))) for s in spans)


def _scripted(body: Body) -> bool:
    """스크립트 파일로 갈 수 있는 본문에 주문이 있나. 다른 파일에 쓰는 것이 분명하면 아니다."""
    files = _files_written(body.host) if body.host else []
    goes_to_script = not files or any(f.lower().endswith(SCRIPT_EXT) for f in files)
    return goes_to_script and any(map(orderish_text, _uncommented(body.text)))


def _only_text(sink: Segment) -> bool:
    """받은 글을 실행하지 않는 것이 분명한 명령인가(while read … eval, timeout 5 sh 는 아니다)."""
    words = command_words(sink.words)
    return is_text_only(words) or program(words) in _TEXT_SINKS


def _files_written(seg: Segment) -> list[str]:
    words = command_words(seg.words)
    return seg.outputs + ([w for w in words[1:] if not w.startswith("-")] if program(words) == "tee" else [])


def _xargs_reads(words: list[str]) -> bool:
    """``xargs wc -l``: 받은 이름을 읽기만 한다."""
    if program(words) != "xargs":
        return False
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[1:]
    return is_text_only(rest)


def _mentions_order(words: list[str]) -> bool:
    """--confirm 은 표준입력으로 들어올 수 있으니(xargs) 주문 명령 이름만 본다."""
    return bool(re.search(rf"\borders\s+{_WRITE}|\bexchange\s+request\b", " ".join(words)))


def _expands(token: str) -> bool:
    return "$" in token or "`" in token


def _from_words(seg: list[str]) -> Order | None:
    """실행 파일이 무엇이든(kiwoomcli, $KW, python -m kiwoom_cli) 명령 구조로 찾는다."""
    if "order-preview" in seg:
        rest = seg[seg.index("order-preview") + 1:]
        if "--help" in rest or "-h" in rest:
            return None
        flags, extra = _flags(rest, allowed=_PLUGIN_FLAGS)
        _reject_extra(extra)
        if flags.get("kind") != "cancel":
            _reject_variables(flags)
        return _from_plugin(flags)
    for i in range(len(seg) - 2):
        market, group, action = seg[i], seg[i + 1], seg[i + 2]
        if group == "exchange" and action == "request" and market == "overseas":
            rest = seg[i + 3:]
            sends = "--confirm" in rest or any(_expands(t) for t in _flags(rest)[1])
            return Order("kiwoomcli", "fx", "", "", 0, None, "") if sends else None
        if group == "orders" and market in ("domestic", "overseas") and _expands(action):
            raise Unparseable(f"매수·매도 구분이 변수임: {action!r}")
        if group == "orders" and action in _WRITE_ORDERS:
            flags, extra = _flags(seg[i + 3:])
            cancel = action.endswith("cancel")
            if "confirm" not in flags and (cancel or not any(_expands(t) for t in extra)):
                return None  # 미전송 프리뷰
            if not cancel:  # 남는 변수 안에 --confirm 이나 다른 --qty 가 있을 수 있다
                _reject_extra(extra + ([flags["confirm"]] if flags.get("confirm") else []))
                _reject_variables(flags)
            return _from_cli(market, action, flags)
    if orderish_text(" ".join(seg)):
        raise Unparseable("주문처럼 보이는데 명령 구조를 읽지 못함")
    return None


def _reject_extra(extra: list[str]) -> None:
    """공식 CLI 두 개 모두 주문에 위치 인자를 받지 않는다. 남는 글은 수량·--confirm 을 숨긴 변수일 수 있다."""
    if extra:
        raise Unparseable(f"해석하지 못한 인자 {extra[0]!r} — 변수 없이 --플래그 값 으로만 적는다")


def _reject_variables(flags: dict[str, str]) -> None:
    """따옴표 없는 변수는 값 하나가 아닐 수 있다(X='KRX --qty 5000')."""
    for key, value in flags.items():
        if _expands(value) or _SPREADS.search(value):
            raise Unparseable(f"--{key} 값이 변수임: {value!r} — 값을 그대로 적는다")


def _flags(tokens: list[str], *, allowed: set[str] | None = None) -> tuple[dict[str, str], list[str]]:
    """``--qty 10`` / ``--qty=10`` / ``--confirm`` → {"qty": "10", "confirm": ""}, 그리고 플래그가 아닌 나머지."""
    out: dict[str, str] = {}
    extra: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("--"):
            key, eq, val = tok[2:].partition("=")
            if allowed is not None and key not in allowed:
                raise Unparseable(f"모르는 플래그 --{key} (줄임 플래그 금지 — 전체 이름으로)")
            if key in out:
                raise Unparseable(f"--{key} 가 두 번 나옴")
            if eq:
                out[key] = val
            elif i + 1 < len(tokens) and not tokens[i + 1].startswith("--"):
                out[key] = tokens[i + 1]
                i += 1
            else:
                out[key] = ""
        else:
            extra.append(tok)
        i += 1
    return out, extra


def _market(market: str | None, exchange: str, symbol: str) -> str:
    if market:
        if market not in ("domestic", "overseas"):
            raise Unparseable(f"알 수 없는 --market {market!r}")
        return market
    if exchange.upper() in _OVERSEAS_EXCHANGES:
        return "overseas"
    if exchange.upper() in _DOMESTIC_EXCHANGES or _DOMESTIC_CODE.match(symbol):
        return "domestic"
    if _TICKER.match(symbol.upper()):
        return "overseas"
    raise Unparseable(f"종목은 코드로 적는다(국내 6자리, 해외 티커) — {symbol!r}")


def is_stock_code(code: str) -> bool:
    """주문의 종목과 맞을 수 있는 코드(국내·금 현물·해외 티커)인가. A005930 은 티커처럼 생겼지만 국내 단축코드다."""
    return bool(_DOMESTIC_CODE.match(code) or _GOLD_CODE.match(code)
                or (_TICKER.match(code) and not re.match(r"^A\d{6}$", code)))


def _check_code(code: str, market: str) -> str:
    code = code.strip().upper()
    ok = _DOMESTIC_CODE.match(code) if market == "domestic" else _TICKER.match(code)
    if not ok:
        raise Unparseable(f"종목은 코드로 적는다(국내 6자리, 해외 티커) — {code!r}. 이름이면 종목코드를 먼저 확인")
    return code


def _from_plugin(f: dict[str, str]) -> Order:
    kind = f.get("kind", "new") or "new"
    if kind == "cancel":
        return Order("plugin-preview", "cancel", "", "", 0, None, "")
    symbol = f.get("symbol", "")
    if kind == "new":
        side = f.get("side", "")
        if side not in ("buy", "sell"):
            raise Unparseable(f"매수·매도 구분을 읽지 못함: --side {side!r}")
        if not symbol:
            raise Unparseable("종목(--symbol)이 없음 — 활성 종목에 기대지 말고 명시")
        market = _market(f.get("market"), f.get("exchange", ""), symbol.upper())
        order_type, price = _type_and_price(f)
        return Order("plugin-preview", "new", side, _check_code(symbol, market), _int(f, "qty"),
                     price, order_type, market)
    if kind == "modify":
        # 정정은 런타임이 원주문에서 종목을 가져온다. 국내는 수량·단가 모두 필요(SKILL.md 7.2).
        market = f.get("market") or ("overseas" if f.get("exchange", "").upper() in _OVERSEAS_EXCHANGES else "domestic")
        if market not in ("domestic", "overseas"):
            raise Unparseable(f"알 수 없는 --market {market!r}")
        if market == "overseas":
            return Order("plugin-preview", "modify", "", "", 0, _price(f.get("price")), "", "overseas")
        return Order("plugin-preview", "modify", "", "", _int(f, "qty"), _require_price(f), "", "domestic")
    raise Unparseable(f"알 수 없는 --kind {kind!r}")


def _from_cli(market: str, action: str, f: dict[str, str]) -> Order:
    if market not in ("domestic", "overseas"):
        raise Unparseable(f"알 수 없는 시장 {market!r}")
    if action.endswith("cancel"):
        return Order("kiwoomcli", "cancel", "", f.get("code", ""), 0, None, "", market)
    raw_code = f.get("code", "").strip().upper()
    code = raw_code if action.startswith("gold-") and _GOLD_CODE.match(raw_code) else _check_code(raw_code, market)
    if action.endswith("modify"):
        if market == "overseas":
            return Order("kiwoomcli", "modify", "", code, 0, _price(f.get("price")), "", "overseas")
        return Order("kiwoomcli", "modify", "", code, _int(f, "qty"), _require_price(f), "", market)
    side = "sell" if action.endswith("sell") else "buy"
    order_type, price = _type_and_price(f)
    return Order("kiwoomcli", "new", side, code, _int(f, "qty"), price, order_type, market)


def _type_and_price(f: dict[str, str]) -> tuple[str, float | None]:
    order_type = (f.get("order-type") or "limit").lower()  # 플러그인 기본값. kwcli 는 필수라 비면 스스로 거절한다
    return order_type, _price(f.get("price")) if order_type in PRICED else None


def _from_mcp(tool_input: dict) -> list[Order]:
    if tool_input.get("confirm", False) in _FALSY:
        return []  # 서버는 confirm 이 참일 때만 --confirm 을 붙인다
    path = str(tool_input.get("command_path") or "").removeprefix("kiwoomcli ").split()
    raw = tool_input.get("options") or {}
    if not isinstance(raw, dict):
        raise Unparseable("options 가 dict 가 아님")
    # options_to_args 처럼 None·False 는 빼고, True 는 값 없는 플래그
    flags: dict[str, str] = {}
    for k, v in raw.items():
        if v is None or v is False:
            continue
        key = str(k).replace("_", "-").lstrip("-")
        if key in flags:  # order_type 과 order-type 이 함께 오면 CLI 는 뒤의 것을 쓴다
            raise Unparseable(f"--{key} 가 두 번 나옴")
        flags[key] = "" if v is True else str(v)
    flags["confirm"] = ""
    order = _from_words(["kiwoomcli", *path, *_as_args(flags)])
    if order is None:
        raise Unparseable(f"주문 명령 경로를 읽지 못함: {tool_input.get('command_path')!r}")
    return [replace(order, source="mcp")]


def _as_args(flags: dict[str, str]) -> list[str]:
    out: list[str] = []
    for k, v in flags.items():
        out.append(f"--{k}")
        if v != "":
            out.append(v)
    return out


def _int(f: dict[str, str], key: str) -> int:
    raw = f.get(key, "")
    if raw == "":
        raise Unparseable(f"--{key} 가 없음")
    try:
        value = int(str(raw).replace(",", ""))
    except ValueError as exc:
        raise Unparseable(f"--{key} 를 정수로 읽지 못함: {raw!r}") from exc
    if value < 1:
        raise Unparseable(f"--{key} 가 1 미만: {value}")
    return value


def _require_price(f: dict[str, str]) -> float:
    price = _price(f.get("price"))
    if price is None:
        raise Unparseable("정정에는 --price 가 필요")
    return price


def _price(raw: str | None) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        value = float(str(raw).replace(",", ""))
    except ValueError as exc:
        raise Unparseable(f"--price 를 숫자로 읽지 못함: {raw!r}") from exc
    if not math.isfinite(value) or value <= 0:  # nan 은 어떤 상한 비교도 통과한다
        raise Unparseable(f"--price 가 0보다 큰 수가 아님: {raw}")
    return value
