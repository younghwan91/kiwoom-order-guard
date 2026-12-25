"""파이썬 코드가 가드 파일을 지우거나 고치는가. 경로를 조각으로 만들어도(``Path.home() / ".config" / 이름``) 찾는다.

코드를 실행하지 않고 경로 값을 아는 데까지만 이어 붙인다. 파일을 바꾸는 호출마다 대상을 따로 보므로, 가드 설정을 읽어
다른 곳에 쓰는 코드는 막지 않는다. 대상을 모르는 호출은 코드에 가드 경로가 있을 때만 막는다.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import textwrap
import warnings
from collections.abc import Callable
from fnmatch import fnmatchcase
from pathlib import Path

from .places import Place, Places

__all__ = ["MAY_CHANGE", "changes_guard"]

MAY_CHANGE = re.compile(r"unlink|remove|rmtree|rmdir|rename|replace|move|write|truncate|touch|open|system|subprocess|rmSync|rm\b|exec|Popen|copy")
_UNKNOWN = "\0"
_MODULES = {"os", "shutil", "posix", "path"}
_DELETES = {"unlink", "remove", "send2trash"}
_TREES = {"rmtree", "rename", "renames", "move", "replace", "removedirs"}   # 폴더째 사라진다
_WRITES = {"write_text", "write_bytes", "touch", "truncate", "rmdir", "symlink_to", "hardlink_to"}
_COPIES = {"copy", "copy2", "copyfile", "copytree", "copyfileobj"}
_RUNS = {"system", "popen", "run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput",
         "create_subprocess_exec", "create_subprocess_shell", "execvp", "execv", "spawnvp"}
_SAME = {"str", "fspath", "Path", "PurePath", "PosixPath", "resolve", "absolute", "as_posix", "realpath", "abspath", "normpath",
         "sorted", "list", "set", "tuple", "reversed", "iter", "quote"}
_MAX_TEXT = 4_000
_MAX_CHOICES = 32
# 파이썬으로 읽히지 않는 코드: 폴더 이름이 따옴표·쉼표만 두고 이어지고, 파일을 바꾸는 말이 있다
_PIECES = re.compile(r"(?:\.config|state)[\"'`\s,/+().]{1,12}kiwoom-order-guard\b(?!/(?!stop|config|state))", re.IGNORECASE)
_CHANGES = re.compile(r"\b(?:rm|rmSync|rmdir|rmdirSync|rimraf|unlink\w*|rename\w*|write\w*|truncate\w*|remove\w*|rmtree|remove_entry\w*)\b")
Found = list[Place]
Value = str | list | None


def changes_guard(text: str, cwd: str, places: Places, *, shell: Callable[[str, str], bool]) -> bool:
    """``shell(명령, cwd)``: 코드가 실행하는 셸 명령이 가드를 고치나."""
    if not MAY_CHANGE.search(text):
        return False
    tree = None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for source in (text, textwrap.dedent(text).strip()):
            try:
                tree = ast.parse(source)
                break
            except (SyntaxError, ValueError):
                continue
            except (RecursionError, MemoryError):
                break
    if tree is not None:
        try:
            reader = _Reader(places, cwd, shell)
            reader.children(tree)
            return reader.hit or (reader.unknown_target and reader.names_guard)
        except RecursionError:
            pass
    return bool(_PIECES.search(text) and _CHANGES.search(text))


class _Found(list):
    """훑어서 얻은, 지키는 것들(변수 하나가 그중 어느 것이든 될 수 있다)."""


class _Reader:
    def __init__(self, places: Places, cwd: str, shell: Callable[[str, str], bool]) -> None:
        self.places, self.cwd, self.shell = places, cwd, shell
        self.values: dict[str, Value] = {}
        self.hit = self.unknown_target = self.names_guard = False

    def children(self, node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            self.visit(child)

    def visit(self, node: ast.AST) -> None:
        if self.hit:
            return
        if isinstance(node, ast.expr):
            self.read(node)
        elif isinstance(node, ast.Assign):
            value = self.read(node.value)
            for target in node.targets:
                self.bind(target, value)
        elif isinstance(node, ast.AnnAssign) and node.value:
            self.bind(node.target, self.read(node.value))
        elif isinstance(node, ast.AugAssign):
            value = self.read(node.value)
            if isinstance(node.target, ast.Name):
                old = self.values.get(node.target.id)
                self.values[node.target.id] = _glue(old, value) if isinstance(node.op, ast.Add) else _join(old, value)
        elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
            self.bind(node.target, self.item(self.read(node.iter)))
            for child in [*node.ifs] if isinstance(node, ast.comprehension) else [*node.body, *node.orelse]:
                self.visit(child)
        elif isinstance(node, ast.withitem):
            value = self.read(node.context_expr)
            if node.optional_vars:
                self.bind(node.optional_vars, value)
        elif isinstance(node, ast.arg):
            self.values.pop(node.arg, None)
        else:
            self.children(node)

    @staticmethod
    def item(value: Value) -> Value:
        if isinstance(value, _Choice):   # 폴더마다 훑은 결과
            return value
        if isinstance(value, list) and not isinstance(value, _Found):
            found = [p for v in value if isinstance(v, _Found) for p in v]
            return _Found(found) if found else value[0] if len(value) == 1 else _Choice(value)
        return value if isinstance(value, _Found | _Choice) else None

    def bind(self, target: ast.expr, value: Value) -> None:
        if isinstance(target, ast.Name):
            self.values[target.id] = value
        elif isinstance(target, ast.Tuple | ast.List):
            for i, one in enumerate(target.elts):
                if isinstance(value, _Found):   # for root, dirs, files in os.walk(…)
                    self.bind(one, value)
                else:
                    self.bind(one, value[i] if isinstance(value, list) and i < len(value) else None)

    # -------------------------------------------------------------- 값

    def read(self, node: ast.expr) -> Value:
        value = self.value(node)
        for one in value if isinstance(value, _Choice) else [value]:
            if isinstance(one, str) and "/" in one and self.places.inside(one, self.cwd):
                self.names_guard = True
        return value

    def value(self, node: ast.expr) -> Value:
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.Name):
            return self.values.get(node.id)
        if isinstance(node, ast.JoinedStr):
            parts = [self.read(v.value) if isinstance(v, ast.FormattedValue) else self.read(v) for v in node.values]
            return next((p for p in parts if isinstance(p, _Found)), None) or "".join(
                p if isinstance(p, str) else _UNKNOWN for p in parts)
        if isinstance(node, ast.List | ast.Tuple | ast.Set):
            return [self.read(e) for e in node.elts]
        if isinstance(node, ast.BinOp):
            left, right = self.read(node.left), self.read(node.right)
            return _join(left, right) if isinstance(node.op, ast.Div) else _glue(left, right) if isinstance(node.op, ast.Add) else None
        if isinstance(node, ast.NamedExpr):
            value = self.read(node.value)
            self.bind(node.target, value)
            return value
        if isinstance(node, ast.Subscript):
            self.read(node.value)
            key = self.read(node.slice) if isinstance(node.slice, ast.expr) else None
            if isinstance(node.value, ast.Attribute) and node.value.attr == "environ" and isinstance(key, str):
                return os.environ.get(key)
            return None
        if isinstance(node, ast.Attribute):
            base = self.read(node.value)
            if isinstance(base, str) and node.attr == "parent":
                return os.path.dirname(base)
            return base if isinstance(base, _Found) and node.attr in ("path", "name", "parent") else None
        if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp):
            for generator in node.generators:
                self.visit(generator)
            value = self.read(node.elt)
            return value if isinstance(value, _Found) else None
        if isinstance(node, ast.IfExp):
            self.read(node.test)
            return _Choice([self.read(node.body), self.read(node.orelse)])
        if isinstance(node, ast.Call):
            return self.call(node)
        self.children(node)
        return None

    def call(self, node: ast.Call) -> Value:
        attribute = isinstance(node.func, ast.Attribute)
        name = node.func.attr if attribute else getattr(node.func, "id", "")
        owner = node.func.value if attribute else None
        module = owner.id if isinstance(owner, ast.Name) and owner.id not in self.values else ""
        base = self.read(owner) if owner is not None else None
        if owner is None:
            self.read(node.func)
        args: list[Value] = []
        for a in node.args:
            value = self.read(a.value if isinstance(a, ast.Starred) else a)
            args += value if isinstance(a, ast.Starred) and type(value) is list else [value]
        options = {k.arg: self.read(k.value) for k in node.keywords}
        first = args[0] if args else next((options[k] for k in ("path", "src", "args", "name", "file") if k in options), None)
        method = attribute and not module and not (isinstance(owner, ast.Attribute) and owner.attr == "path")
        self.change(name, base if method else first, first if method else (args[1] if len(args) > 1 else options.get("dst")),
                    args, options, method=method)
        if name in _RUNS and not self.hit:
            self.hit = self.runs(first if name not in ("create_subprocess_exec", "execvp", "execv") else
                                 args[1] if len(args) > 1 and isinstance(args[1], list) else args)
        return self.result(name, base, first, args, module)

    def result(self, name: str, base: Value, first: Value, args: list[Value], module: str) -> Value:
        if name in ("home", "gethomedir"):
            return str(Path.home())
        if name in ("cwd", "getcwd"):
            return self.cwd or None
        if name == "chdir" and isinstance(first, str):
            self.cwd = self.places.absolute(first, self.cwd)
        if name == "expanduser":
            text = first if isinstance(first, str) else base
            return re.sub(r"^~(?=/|$)", lambda _: str(Path.home()), text) if isinstance(text, str) else text
        if name in ("getenv", "get") and isinstance(first, str) and first.isupper():
            return os.environ.get(first) or (args[1] if len(args) > 1 else None)
        if name in ("join", "joinpath", "Path", "PurePath", "PosixPath"):
            if name == "join" and isinstance(base, str) and isinstance(first, list):
                return base.join(v if isinstance(v, str) else _UNKNOWN for v in first)[:_MAX_TEXT]
            out = base if name == "joinpath" else None
            for i, arg in enumerate(args):
                out = arg if not i and name != "joinpath" else _join(out, arg)
            return out
        if name == "dirname" and isinstance(first, str):
            return os.path.dirname(first)
        if name in ("with_name", "with_suffix") and isinstance(base, str):
            return _join(os.path.dirname(base), first if name == "with_name" else _UNKNOWN)
        if name in ("rglob", "glob", "iglob", "iterdir", "listdir", "scandir", "walk", "fwalk"):
            return self.listed(name, base, first, module)
        if name in _SAME:
            return first if args else base
        return None

    def listed(self, name: str, base: Value, first: Value, module: str) -> Value:
        """폴더를 훑어 얻을 수 있는, 지키는 것."""
        if module and name in ("glob", "iglob"):   # glob.glob("…/*/STOP", recursive=True)
            if not isinstance(first, str):
                return None
            here, _, rest = first.partition("**")
            found = self.places.under(here if rest else first, self.cwd)
            depth = None if rest else len(self.places.pattern(first, self.cwd) or ())
            return _Found(p for p in found if depth in (None, len(p.parts)) and _ends(p, rest))
        folder = base if name in ("rglob", "glob", "iterdir") or (name == "walk" and not module) else first or "."
        if isinstance(folder, _Choice):
            each = [self.listed(name, one, first, module) if folder is base else self.listed(name, base, one, module) for one in folder]
            return _Choice(e for e in each if e is not None)
        if not isinstance(folder, str):
            return folder if isinstance(folder, _Found) else None
        start = len(self.places.pattern(folder, self.cwd) or ())
        found = self.places.under(folder, self.cwd, hidden=True)
        pattern = first if isinstance(first, str) and name in ("rglob", "glob") else ""
        if name == "rglob" or name in ("walk", "fwalk") or "**" in pattern:
            return _Found(p for p in found if _ends(p, pattern))
        depth = start + (pattern.strip("/").count("/") + 1)
        inside = [_UNKNOWN] if self.places.inside(folder, self.cwd) else []
        listed = _Found(p for p in found if len(p.parts) == depth and _ends(p, pattern))
        return listed or (folder + "/" + inside[0] if inside else None)

    # -------------------------------------------------------------- 바꾸는 호출

    def change(self, name: str, target: Value, other: Value, args: list[Value], options: dict, *, method: bool) -> None:
        if name == "open":
            mode = args[0 if method else 1] if len(args) > (0 if method else 1) else options.get("mode")
            if isinstance(mode, str) and re.search(r"[wax+]", mode):
                self.touch(target, recursive=False)
        elif name in _TREES:
            if name == "replace" and method and len(args) != 1:
                return   # 문자열의 replace("a", "b")
            self.touch(target, recursive=True)
            self.touch(other, recursive=False, known=True)
        elif name in _DELETES or name in _WRITES:
            if name == "remove" and method and not isinstance(target, str | _Found):
                return   # 목록의 remove
            self.touch(target, recursive=False)
        elif name in _COPIES and not method:
            self.touch(other, recursive=False)

    def touch(self, target: Value, *, recursive: bool, known: bool = False) -> None:
        if isinstance(target, _Found):
            self.hit |= any(recursive or not p.folder for p in target)
        elif isinstance(target, _Choice):
            for one in target:
                self.touch(one, recursive=recursive, known=True)
        elif isinstance(target, str):
            self.hit |= self.places.inside(target, self.cwd) or self.places.deleted(target, self.cwd, recursive=recursive)
        elif not known:
            self.unknown_target = True

    def runs(self, command: Value) -> bool:
        if isinstance(command, str):
            return self.shell(command.replace(_UNKNOWN, "$X"), self.cwd)
        if isinstance(command, list) and not isinstance(command, _Found):
            words = [w if isinstance(w, str) else _UNKNOWN for w in command]
            return self.shell(shlex.join(words).replace(_UNKNOWN, "$X"), self.cwd)
        return False


class _Choice(list):
    """이 중 하나인 값."""


def _join(left: Value, right: Value) -> Value:
    for one in (left, right):
        if isinstance(one, _Found):
            return one
    if isinstance(left, _Choice):
        return _Choice(_join(one, right) for one in left[:_MAX_CHOICES])
    if isinstance(right, _Choice):
        return _Choice(_join(left, one) for one in right[:_MAX_CHOICES])
    if isinstance(right, str) and right.startswith("/"):
        return right
    if not isinstance(left, str):
        return None
    return f"{left.rstrip('/')}/{right if isinstance(right, str) else _UNKNOWN}"[:_MAX_TEXT]


def _glue(left: Value, right: Value) -> Value:
    for one in (left, right):
        if isinstance(one, _Found):
            return one
    if isinstance(left, list) or isinstance(right, list):
        return [*(left if isinstance(left, list) else [None]), *(right if isinstance(right, list) else [None])][:_MAX_TEXT]
    if left is None and right is None:
        return None
    return ((_UNKNOWN if left is None else left) + (_UNKNOWN if right is None else right))[:_MAX_TEXT]


def _ends(place: Place, pattern: str) -> bool:
    """``rglob("*.json")``·``**/STOP`` 의 끝부분에 맞나."""
    wanted = [p for p in pattern.lower().split("/") if p and p != "**"]
    return not wanted or all(fnmatchcase(n, w) for n, w in zip(place.parts[-len(wanted):], wanted, strict=False))
