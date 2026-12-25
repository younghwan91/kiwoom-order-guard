"""파이썬 같은 코드가 주문 명령을 만들어 보내는가. 코드를 실행하지 않고, 값을 아는 데까지만 이어 붙여 본다.

매수·매도 구분을 변수에 두거나(``side = "buy"``) f-string·``+``·``join``·``append`` 로 명령을 조립하면 글자만 찾아서는
``orders buy`` 가 보이지 않는다. 그래서 목록·문자열·호출 인자를 단어로 풀고, 모르는 값은 :data:`_UNKNOWN` 으로 둔다.
모르는 값이 주문 동작 자리에 있고 코드 어딘가에 ``--confirm`` 이 있으면 주문으로 본다. 수량·단가 자리의 변수는 상관없다 —
``--confirm`` 이 없으면 미전송 프리뷰다.
"""

from __future__ import annotations

import ast
import re
import textwrap
import warnings
from collections import Counter

__all__ = ["runs_code", "sends_order"]

_UNKNOWN = "\0"
_RUNNER = re.compile(r"^(?:python[\d.]*w?|py|ipython3?|node|deno|bun|perl|ruby|php)$")
_WRITE = re.compile(r"^(?:buy|sell|modify|cancel|credit-\w+|gold-\w+)$")
_MARKETS = {"domestic", "overseas"}
_CLI = re.compile(r"(?:^|[/\\])kiwoom_?cli(?:\.exe)?$")
_RELEVANT = re.compile(r"kiwoom|domestic|overseas|orders|order-preview")
_CONFIRM = re.compile(r"--confirm(?![\w-])")
_PLACEHOLDER = re.compile(r"%[\w.()-]*[sdrf]|\{[^{}\s]*\}|\$\{?\w+\}?")
# 글로만 쓰는 호출: print("--confirm 을 붙이세요"), parser.add_argument("--confirm")
_TALKS = {"print", "add_argument", "add_option", "debug", "info", "warning", "error", "exception", "critical", "startswith",
          "count", "index", "find", "Exception", "ValueError", "RuntimeError", "SystemExit", "exit"}
_MAX_TEXT = 4_000    # 이어 붙인 값은 끝부분만 들고 있는다(a = a + a)
_MAX_LIST = 400

# 파이썬으로 읽히지 않는 코드용
_COMMENT_LINE = re.compile(r"(?m)^\s*(?:#|//).*$")
_LITERAL = re.compile(r"\borders[\s,\"'`]+(?:buy|sell|modify|cancel|credit-\w+|gold-\w+)\b|\bexchange[\s,\"'`]+request\b")
_HELD = re.compile(r"\borders(?:\s*[\"'`]\s*(?:,\s*(?:\.\.\.)?[A-Za-z_$@*(\[]|\+|\.\s*\$|%)|\s*[\"'`]?\s*(?:\$|%s|#?\{))")
Value = str | list[str] | None


def runs_code(head: str) -> bool:
    return bool(_RUNNER.match(head))


def sends_order(text: str, *, python: bool = True) -> bool:
    if not _RELEVANT.search(text):
        return False
    if python:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = _parse(text)
            if tree is not None:
                reader = _Reader(tree)
                reader.block(tree.body)
                return reader.verdict("kiwoom" in text)
        except (RecursionError, MemoryError):
            return bool(_CONFIRM.search(text))
    code = _COMMENT_LINE.sub("", text)
    return bool(_CONFIRM.search(code) and (
        _LITERAL.search(code) or (_HELD.search(code) and re.search(r"kiwoom|domestic|overseas", code))))


def _parse(text: str) -> ast.Module | None:
    for source in (text, textwrap.dedent(text).strip()):
        try:
            return ast.parse(source)
        except (SyntaxError, ValueError):
            continue
    return None


class _Reader:
    def __init__(self, tree: ast.Module) -> None:
        self.values: dict[str, Value] = {}
        self.bound: Counter[str] = Counter()   # 두 번 이상 정한 이름은 어느 값인지 모른다
        self.quiet = 0
        self.confirms = self.has_flag_prefix = self.names_confirm = False
        self.strong = self.weak = self.orders_seen = self.preview = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
                self.bound[node.id] += 1
            elif isinstance(node, ast.arg):
                self.bound[node.arg] += 1
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
                self.bound[node.target.id] -= 1   # x += … 는 덧붙이기로 따라간다

    def verdict(self, names_cli: bool) -> bool:
        confirms = self.confirms or (self.has_flag_prefix and self.names_confirm)
        return self.preview or (confirms and (self.strong or (self.weak and (names_cli or self.orders_seen))))

    # -------------------------------------------------------------- 문장

    def block(self, body: list[ast.stmt]) -> None:
        for node in body:
            self.statement(node)

    def statement(self, node: ast.stmt) -> None:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return   # 설명 글
        if isinstance(node, ast.Assign):
            value = self.look(node.value)
            for target in node.targets:
                self.assign(target, value, node.value)
        elif isinstance(node, ast.AnnAssign):
            if node.value:
                self.assign(node.target, self.look(node.value), node.value)
        elif isinstance(node, ast.AugAssign):
            value = self.look(node.value)
            if isinstance(node.op, ast.Add) and isinstance(node.target, ast.Name):
                self.extend(node.target.id, value, spread=True)
        elif isinstance(node, ast.Assert | ast.Raise):
            self.quiet += 1
            self.children(node)
            self.quiet -= 1
        else:
            self.children(node)

    def children(self, node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                self.statement(child)
            elif isinstance(child, ast.expr):
                self.look(child)
            else:   # except·case·with 의 항목, 함수 인자
                self.children(child)

    def assign(self, target: ast.expr, value: Value, source: ast.expr) -> None:
        if isinstance(target, ast.Name):
            self.values[target.id] = value if self.bound[target.id] <= 1 else None
        elif isinstance(target, ast.Tuple | ast.List) and isinstance(source, ast.Tuple | ast.List) and len(
                target.elts) == len(source.elts):
            for one, its in zip(target.elts, source.elts, strict=True):
                self.assign(one, self.read(its), its)
        elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):   # cmd[3] = side
            self.replaced(target.value.id)

    def replaced(self, name: str) -> None:
        words = self.values.get(name)
        if isinstance(words, list) and any(w in _MARKETS or w == "orders" or _CLI.search(w) for w in words):
            self.strong = True

    def extend(self, name: str, value: Value, *, spread: bool) -> None:
        old = self.values.get(name)
        if isinstance(old, str):
            self.values[name] = (old + (value if isinstance(value, str) else _UNKNOWN))[-_MAX_TEXT:]
            self.check(self.values[name])
        elif isinstance(old, list):
            new = value if isinstance(value, list) else [value if isinstance(value, str) and not spread else _UNKNOWN]
            del old[:-_MAX_LIST]
            old += new
            self.check(old[-len(new) - 4:])

    # -------------------------------------------------------------- 식

    def look(self, node: ast.expr) -> Value:
        """식의 값을 읽고, 그 값이 주문 명령인지도 본다."""
        value = self.read(node)
        self.check(value)
        return value

    def read(self, node: ast.expr) -> Value:
        if isinstance(node, ast.Constant):
            if node.value == "confirm":
                self.names_confirm = True
            return node.value if isinstance(node.value, str) else str(node.value)[:50] if isinstance(
                node.value, int | float) else None
        if isinstance(node, ast.Name):
            value = self.values.get(node.id)
            return list(value) if isinstance(value, list) else value
        if isinstance(node, ast.JoinedStr):
            parts = [self.read(v.value) if isinstance(v, ast.FormattedValue) else self.read(v) for v in node.values]
            return "".join(p if isinstance(p, str) else _UNKNOWN for p in parts)
        if isinstance(node, ast.List | ast.Tuple | ast.Set):
            return self.items(node.elts)
        if isinstance(node, ast.BinOp):
            return self.binary(node)
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.Compare):
            self.quiet += 1
            self.children(node)
            self.quiet -= 1
            return None
        if isinstance(node, ast.NamedExpr):
            value = self.look(node.value)
            self.assign(node.target, value, node.value)
            return value
        if isinstance(node, ast.Dict):
            self.names_confirm |= any(isinstance(k, ast.Constant) and k.value == "confirm" for k in node.keys)
        self.children(node)
        return None

    def items(self, nodes: list[ast.expr]) -> list[str]:
        out: list[str] = []
        for node in nodes:
            value = self.read(node.value if isinstance(node, ast.Starred) else node)
            out += value if isinstance(value, list) else [_UNKNOWN if value is None else value]
        return out

    def binary(self, node: ast.BinOp) -> Value:
        left, right = self.read(node.left), self.read(node.right)
        if isinstance(node.op, ast.Mod) and isinstance(left, str):
            return _PLACEHOLDER.sub(_UNKNOWN, left)
        if not isinstance(node.op, ast.Add) or (left is None and right is None):
            self.check(left)
            self.check(right)
            return None
        if isinstance(left, list) or isinstance(right, list):
            joined = [*(left if isinstance(left, list) else [_UNKNOWN]), *(right if isinstance(right, list) else [_UNKNOWN])]
            if len(joined) > _MAX_LIST:
                self.check(joined)
            return joined[-_MAX_LIST:]
        text = (_UNKNOWN if left is None else left) + (_UNKNOWN if right is None else right)
        if len(text) > _MAX_TEXT:
            self.check(text)
        return text[-_MAX_TEXT:]

    def call(self, node: ast.Call) -> Value:
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        owner = node.func.value if isinstance(node.func, ast.Attribute) else None
        self.quiet += name in _TALKS
        for keyword in node.keywords:
            self.names_confirm |= keyword.arg == "confirm"
            self.quiet += keyword.arg == "help"
            self.look(keyword.value)
            self.quiet -= keyword.arg == "help"
        base = self.read(owner) if owner is not None else None
        args = [self.read(a.value if isinstance(a, ast.Starred) else a) for a in node.args]
        first = args[0] if args else None
        self.check([w for a in args for w in (a if isinstance(a, list) else [_UNKNOWN if a is None else a])])
        self.quiet -= name in _TALKS
        if isinstance(owner, ast.Name) and name in ("append", "extend", "insert"):
            if name == "insert":
                self.replaced(owner.id)
            else:
                self.extend(owner.id, first, spread=name == "extend")
            return None
        if name == "join" and isinstance(base, str) and args:
            return base.join(first)[-_MAX_TEXT:] if isinstance(first, list) else _UNKNOWN
        if name == "format" and isinstance(base, str):
            return _PLACEHOLDER.sub(_UNKNOWN, base)
        if name == "split":
            text = first if isinstance(owner, ast.Name) and owner.id == "shlex" else base
            if isinstance(text, str) and text is base and isinstance(first, str) and first:
                text = text.replace(first, " ")   # "a|b".split("|")
            return text.split()[-_MAX_LIST:] if isinstance(text, str) else None
        if name == "replace" and isinstance(base, str) and isinstance(first, str) and first and len(args) > 1:
            return base.replace(first, args[1] if isinstance(args[1], str) else _UNKNOWN)[-_MAX_TEXT:]
        if name == "join" and isinstance(first, list):   # shlex.join
            return " ".join(first)[-_MAX_TEXT:]
        if name in ("str", "list", "tuple", "quote", "Path"):
            return first
        if name in ("copy", "strip"):
            return base
        self.check(base)
        return None

    # -------------------------------------------------------------- 판정

    def check(self, value: Value) -> None:
        if not value:
            return
        text = value if isinstance(value, str) else " ".join(value)
        if "--" in text and not self.quiet:
            self.confirms |= bool(_CONFIRM.search(text))
            self.has_flag_prefix |= f"--{_UNKNOWN}" in text or bool(re.search(r"--[{$%]", text))
        if not (_UNKNOWN in text or _RELEVANT.search(text)):
            return
        words = [w for w in text.split() if w != "\\"]   # 여러 줄 문자열 안의 셸 줄 잇기
        self.preview |= "order-preview" in words and not self.quiet
        for i, word in enumerate(words):
            after = words[i + 1:i + 4]
            if word == "orders":
                self.orders_seen = True
                before = words[i - 1] if i else _UNKNOWN
                if before in _MARKETS and (not after or _action(after[0])):
                    self.strong = True
                elif _unknown(before) and after and _action(after[0]):
                    self.weak = True
            elif word == "exchange" and i and words[i - 1] == "overseas" and (
                    not after or after[0] == "request" or _unknown(after[0])):
                self.strong = True
            elif word in _MARKETS and len(after) > 1 and _unknown(after[0]) and _action(after[1]):
                self.weak = True
            elif after and _CLI.search(word) and (after[0] in _MARKETS or _unknown(after[0])) and all(
                    w == "orders" or _unknown(w) for w in after[1:2]) and all(map(_action, after[2:3])):
                self.strong = True


def _unknown(word: str) -> bool:
    return _UNKNOWN in word or bool(_PLACEHOLDER.search(word))


def _action(word: str) -> bool:
    return _unknown(word) or bool(_WRITE.match(word))
