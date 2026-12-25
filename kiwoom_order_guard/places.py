"""지키는 파일이 있는 자리와, 어떤 경로를 지우면 그 파일이 사라지는지."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from fnmatch import fnmatchcase
from typing import NamedTuple

__all__ = ["Place", "Places", "expand_braces"]

_GLOB = re.compile(r"[*?\[]")
_BRACE = re.compile(r"(?<!\$)\{([^{}]*)\}")
_MAX_EXPANDED = 128


class Place(NamedTuple):
    parts: tuple[str, ...]   # 소문자 절대 경로를 / 로 나눈 것
    folder: bool


class Places:
    """``folders``: 폴더와 그 안의 파일 이름들. ``absolute``: 홈·cwd 를 풀어 절대 경로로 만드는 함수."""

    def __init__(self, folders: dict[str, tuple[str, ...]], absolute: Callable[[str, str], str]) -> None:
        self.absolute = absolute
        self.all: list[Place] = []
        for folder, files in folders.items():
            parts = _parts(folder)
            self.all += [Place(parts, True), *(Place((*parts, *_parts(f)), False) for f in files)]
        self.roots = {_parts(f) for f in folders}
        self.above = {p.parts[:i] for p in self.all for i in range(len(p.parts))} | self.roots
        self.files = {p.parts for p in self.all if not p.folder}

    def under(self, path: str, cwd: str, *, hidden: bool = False) -> list[Place]:
        """``path``(글로브 가능)이거나 그 아래에 있는 것. ``hidden``: ``*`` 가 .으로 시작하는 이름에도 맞나."""
        pattern = self.pattern(path, cwd)
        if pattern is None or (pattern not in self.above and pattern not in self.files and not _GLOB.search("/".join(pattern))):
            return []
        return [p for p in self.all if len(p.parts) >= len(pattern) and _matches(pattern, p.parts, hidden)]

    def deleted(self, path: str, cwd: str, *, recursive: bool, hidden: bool = False) -> bool:
        """``path`` 를 지우면 지키는 것이 사라지나."""
        pattern = self.pattern(path, cwd)
        if pattern is None:
            return False
        if any(pattern[:len(root)] == root and (recursive or len(pattern) > len(root)) for root in self.roots):
            return True
        found = self.under(path, cwd, hidden=hidden)
        return any(recursive or (not p.folder and len(p.parts) == len(pattern)) for p in found)

    def inside(self, path: str, cwd: str) -> bool:
        """지키는 폴더이거나 그 안인가."""
        pattern = self.pattern(path, cwd)
        return pattern is not None and any(pattern[:len(root)] == root for root in self.roots)

    def pattern(self, path: str, cwd: str) -> tuple[str, ...] | None:
        """절대 경로로 풀 수 없으면 None. ``**`` 부터는 어디든 될 수 있다."""
        full = self.absolute(path, cwd).replace("\\", "/").lower() if path else ""
        if not re.match(r"/|[a-z]:", full):
            return None
        parts = _parts(full)
        return parts[:parts.index("**")] if "**" in parts else parts


def _parts(path: str) -> tuple[str, ...]:
    return tuple(p for p in path.replace("\\", "/").lower().split("/") if p)


def _matches(pattern: Iterable[str], parts: tuple[str, ...], hidden: bool) -> bool:
    return all(want == name or (fnmatchcase(name, want.replace("[^", "[!")) and (hidden or name[0] != "." or want[0] not in "*?["))
               for want, name in zip(pattern, parts, strict=False))


def expand_braces(word: str) -> list[str]:
    """``~/.config/{a,b}`` 를 셸처럼 펼친다. 너무 많으면 나머지 묶음은 ``*`` 로 본다."""
    words = [word]
    while m := _BRACE.search(words[0]):
        body = m[1]
        if ".." in body and "," not in body or len(words) * (body.count(",") + 1) > _MAX_EXPANDED:
            options = ["*"]
        elif "," in body:
            options = body.split(",")
        else:
            options = [f"\1{body}\2"]   # {} 나 {x} 는 그대로 남는다
        words = [w.replace(m[0], option, 1) for w in words for option in options]
    return [w.replace("\1", "{").replace("\2", "}") for w in words]
