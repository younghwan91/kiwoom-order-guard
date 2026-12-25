"""배열·``set --``·``read`` 에 담아 둔 주문을 실행하는 곳을 찾는다.

:mod:`.parse` 는 주문을 담는 자리에서 그 주문을 읽고 한 건으로 센다. 실제로 나가는 것은 ``"${args[@]}"`` 가 있는 자리의
명령이라, 그 사이에 바뀌거나(``args[7]=900000``) 뒤에 덧붙거나(``"${args[@]}" --qty 900000``) 여러 번 실행될 수 있다.
여기서는 실행하는 자리마다 배열을 펼쳐 다시 읽는다. 첫 실행은 이미 센 것이고, 그다음부터는 한 건씩 더 센다.
배열을 통째로 쓰지 않는 모양(원소 바꾸기·잘라 쓰기·다른 이름으로 가리키기)은 읽지 않고 막는다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    from .parse import Order

__all__ = ["ARRAY_NAME", "LOOP_ANY", "LOOP_HEADS", "repeated_runs"]

ARRAY_NAME = re.compile(r"^(\w+)(\+?)=$")
# 한 명령으로 여러 번 실행되는 구문: 구간 첫 단어 / 어디든(소문자로 비교)
LOOP_HEADS = {"for", "while", "until", "select", "function", "repeat", "foreach"}
LOOP_ANY = {"xargs", "parallel", "watch", "-exec", "-execdir", "-ok", "foreach-object"}

_ONE_LINE = "주문 명령 전체를 한 줄로 직접 실행"
_CHANGED = f"담아 둔 주문을 바꾸거나 일부만 쓰는 명령은 해석하지 않는다 — {_ONE_LINE}"
_UNCOUNTED = f"담아 둔 주문을 몇 번 실행하는지 셀 수 없다 — {_ONE_LINE}"
_POSITIONAL = "@"   # set -- 로 담는 "$@"
_WHOLE = re.compile(r"^\$(?:(\w+|[@*])|\{(\w+|[@*])(?:\[[@*]\])?\})$")   # zsh 는 $args 가 배열 전체다
_COUNT = re.compile(r"\$\{#\w*(?:\[[@*]\])?\}|\$#")
_KEYED = re.compile(r"^\[[^\]]*\]\+?=")   # args=(… [7]=900000)
# 배열 앞에 와도 실행 횟수가 바뀌지 않는 단어: timeout 30, $KW, $(which kiwoomcli)
_SIMPLE = re.compile(r"^(?:[^\s$`]*|\$\w+|\$\{\w+\}|\$\((?:which|command -v) [\w./-]+\))$")
_LOOKS = {"[", "[[", "test", ":", "true", "print"}   # 인자를 실행하지 않는다
_READS = {"read", "mapfile", "readarray"}
_DECLARES = {"declare", "typeset", "local"}
_MAX_WORDS = 5_000
_MAX_CHOICES = 32
Judge = Callable[[list[str]], "Order | None"]


@dataclass(eq=False)
class _Value:
    """이름에 담긴 단어들. 주문이면 복사본끼리 ``runs`` 를 함께 쓴다."""
    words: list[str]
    order: Order | None = None
    runs: list[int] = field(default_factory=lambda: [0])
    line: bool = False   # read 로 받은 글 한 줄: 명령 자리에 있을 때만 실행이다


def repeated_runs(segments: list[Segment], judge: Judge, documents: set[int]) -> list[Order]:
    """담아 둔 주문을 두 번째부터 실행하는 만큼의 주문. 바뀌었거나 셀 수 없으면 :class:`Unparseable`."""
    runs = _Runs(judge, documents)
    runs.scan(segments)
    if runs.aliases & runs.order_names:
        raise Unparseable(_CHANGED)
    return runs.extra


class _Runs:
    def __init__(self, judge: Judge, documents: set[int]) -> None:
        self.judge = judge
        self.documents = documents
        self.values: dict[str, list[_Value]] = {}   # 갈래(if·&&)가 있으면 이름 하나에 여러 값
        self.order_names: set[str] = set()
        self.aliases: set[str] = set()              # declare -n ref=args 의 args
        self.partial: re.Pattern[str] | None = None
        self.extra: list[Order] = []

    # -------------------------------------------------------------- 훑기

    def scan(self, segments: list[Segment], *, nested: bool = False) -> None:
        bodies = {id(s.body.host): s.body for s in segments if s.body and s.body.host}
        branches = any(s.ends in ("&&", "||") or s.words[:1] in (["if"], ["case"]) for s in segments)
        loops = nested and any(program(command_words(s.words)) in LOOP_HEADS for s in segments)
        for before, seg in zip([Segment(), *segments], segments, strict=False):
            if seg.body and id(seg.body) in self.documents:
                continue
            array = ARRAY_NAME.match(before.words[-1]) if before.words and seg.starts == "(" else None
            if array:
                self._store(array[1], self._read(seg.words), keep=branches, append=bool(array[2]))
                self._inside(seg.words)
                continue
            if loops and any(self._whole(w) in self.order_names for w in seg.words):
                raise Unparseable(_UNCOUNTED)
            self._use(seg, bodies.get(id(seg)), branches)

    def _inside(self, words: Iterable[str]) -> None:
        """``out=$("${args[@]}")`` 처럼 단어 안에서 실행하는 명령."""
        for word in words:
            if not self.order_names or not substitutes(word):
                continue
            try:
                for command in substitutions(word):
                    self.scan(split(command), nested=True)
            except ShellSyntaxError as exc:
                if self._changes(word) or any(name in word for name in self.order_names):
                    raise Unparseable(_CHANGED) from exc

    def _use(self, seg: Segment, body: Body | None, branches: bool) -> None:
        words = command_words(seg.words)
        head = program(words)
        self._inside(seg.words)
        if head in _DECLARES and any(re.match(r"-\w*n", w) for w in words):
            self.aliases |= {w.partition("=")[2] for w in words if "=" in w}
        if self.order_names:
            self._run(seg, words, head)
        if head == "set":
            name, given = _positional(words[1:])
            if given:
                self._store(name, self._read(given), keep=branches)
        elif head in _READS:
            names = {w for w in words[1:] if not w.startswith("-")}
            if names & self.order_names:
                raise Unparseable(_CHANGED)
            if body:
                for name in names:
                    self._store(name, [_Value(body.text.split(), line=True)], keep=branches, may_fail=True)

    # -------------------------------------------------------------- 담기

    def _read(self, words: list[str]) -> list[_Value]:
        """담는 단어들이 가질 수 있는 값. 이미 담아 둔 주문을 옮겨 담으면 실행 횟수를 함께 센다."""
        out = []
        for expanded, sources in self._choices(words):
            source = next((s for s in sources if s.order), None)
            out.append(_Value(expanded, runs=source.runs if source else [0]))
        if self.order_names and any(self._changes(w) for w in words):
            raise Unparseable(_CHANGED)
        return out

    def _store(self, name: str, values: list[_Value], *, keep: bool, append: bool = False, may_fail: bool = False) -> None:
        old = self.values.get(name, [])
        if append and old:
            values = [_Value([*o.words, *v.words][:_MAX_WORDS]) for o in old[:_MAX_CHOICES] for v in values[:1]]
        for value in values:
            try:
                value.order = self._order(value.words)
            except Unparseable:
                if not may_fail:   # 주문 예시가 든 글을 변수에 읽어 두는 것뿐일 수 있다
                    raise
            if value.order and (any(_KEYED.match(w) for w in value.words) or any(re.search(r"\s", w) for w in value.words)):
                raise Unparseable(_CHANGED)   # 따옴표 없이 펼치면 빈칸에서 나뉜다
            if value.order:
                self.order_names.add(name)
        self.values[name] = ([*old, *values] if keep and not append else values)[-_MAX_CHOICES:]
        plain = "|".join(sorted(map(re.escape, self.order_names - {_POSITIONAL})))
        named = rf"\$\{{?[!#]?(?:{plain})(?!\w)|(?<![\w\-./?&])(?:{plain})(?:\[|\+?=)" if plain else ""
        given = r"\$\{?!?[@*]|^\$\{?\d+\}?$" if _POSITIONAL in self.order_names else ""
        self.partial = re.compile("|".join(filter(None, (named, given)))) if named or given else None

    def _order(self, words: list[str]) -> Order | None:
        try:
            return self.judge(words)
        except Unparseable:
            if any(w.startswith("--confirm") for w in words) or any("$" in w or "`" in w for w in words):
                raise
            return None   # 전송하지 않는 프리뷰

    # -------------------------------------------------------------- 실행

    def _run(self, seg: Segment, words: list[str], head: str) -> None:
        if head == "printf" and "-v" in words[:3] and self._changes(words[words.index("-v") + 1:][:1]):
            raise Unparseable(_CHANGED)
        if (is_text_only(words) or head in _LOOKS) and not (
                seg.feeds_runner and any(self._names(w) & self.order_names for w in words)):
            return
        stores = seg.words[-1:] if seg.ends == "(" and seg.words and ARRAY_NAME.match(seg.words[-1]) else []
        if self._changes(seg.words[:len(seg.words) - len(stores)]):
            raise Unparseable(_CHANGED)
        at = [i for i, w in enumerate(words) if self._whole(w) in self.order_names]
        if not at:
            return
        if head == "set":
            return   # 옮겨 담기
        lines = all(v.line for i in at for v in self.values[self._whole(words[i]) or ""])
        if lines and at[0] != 0 and head != "eval":
            return
        if head == "trap" or is_text_only(words) or not all(map(_SIMPLE.match, words[:at[0]])) and not all(
                self._whole(w) in self.values or _SIMPLE.match(w) for w in words[:at[0]]):
            raise Unparseable(_UNCOUNTED)
        found = []
        for expanded, sources in self._choices(words):
            if (program(expanded) in LOOP_HEADS or LOOP_ANY.intersection(w.lower() for w in expanded)
                    or any(re.search(r"\s", w) and not _SIMPLE.match(w) for w in expanded[:at[0]])):
                raise Unparseable(_UNCOUNTED)
            if order := self._order(expanded):
                found.append((order, next((s for s in sources if s.order), None)))
        fresh = [s for order, s in found if s and not s.runs[0] and s.order == order]
        for source in fresh:
            source.runs[0] += 1
        if found and not fresh:
            self.extra.append(found[-1][0])

    # -------------------------------------------------------------- 펼치기

    def _whole(self, word: str) -> str | None:
        m = _WHOLE.match(word) if word.startswith("$") else None
        name = m and (m[1] or m[2])
        return _POSITIONAL if name == "*" else name

    def _names(self, word: str) -> set[str]:
        return {_POSITIONAL if n in "@*" else n for n in re.findall(r"\$\{?(\w+|[@*])", word)}

    def _changes(self, words: str | list[str]) -> bool:
        """주문이 담긴 이름을 통째로 펼치는 것 말고 다르게 쓰나."""
        if not self.partial:
            return False
        for word in [words] if isinstance(words, str) else words:
            if self._whole(word) in self.order_names:
                continue
            rest = word
            if substitutes(word):
                try:
                    for command in substitutions(word):   # 안쪽은 _inside 가 본다
                        rest = rest.replace(command, "", 1)
                except ShellSyntaxError:
                    pass
            if self.partial.search(_COUNT.sub("", rest)):
                return True
        return False

    def _choices(self, words: list[str]) -> list[tuple[list[str], list[_Value]]]:
        """배열을 펼친 단어들. 값이 여럿이면 하나씩 바꿔 가며."""
        names = list(dict.fromkeys(n for w in words if (n := self._whole(w)) in self.values))
        picks: list[dict[str, _Value]] = [{}]
        for name in names:
            picks = [{**p, name: v} for p in picks for v in self.values[name]]
            if len(picks) > _MAX_CHOICES:
                raise Unparseable(_UNCOUNTED)
        out = []
        for pick in picks:
            expanded: list[str] = []
            for word in words:
                value = pick.get(self._whole(word) or "")
                expanded += value.words if value else [word]
                if len(expanded) > _MAX_WORDS:
                    break
            if len(expanded) > _MAX_WORDS and names:
                expanded = [*expanded[:_MAX_WORDS], "$"]   # 나머지는 모르는 값
            out.append((expanded, list(pick.values())))
        return out


def _positional(args: list[str]) -> tuple[str, list[str]]:
    """``set -euo pipefail -- a b`` → ("@", [a, b]), zsh 의 ``set -A args a b`` → ("args", [a, b])."""
    i = 0
    while i < len(args) and re.match(r"[-+]\w", args[i]):
        if args[i][1:] == "A" and i + 1 < len(args):
            return args[i + 1], args[i + 2:]
        i += 2 if args[i].endswith("o") else 1
    return _POSITIONAL, args[i + (args[i:i + 1] == ["--"]):]
