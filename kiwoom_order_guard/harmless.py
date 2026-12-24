"""가드 이야기가 든 셸 명령이 무해하다고 증명되는가.

:mod:`.protect` 의 구간 판정은 알아본 것만 막는다. 여기서는 거꾸로, 아래에 적힌 형태만 무해하다고 한다. 모르는
프로그램·플래그·변수·``$( )``·반복문이 하나라도 있으면 무해하다고 하지 않는다. 목록에 더할 때는 그 프로그램이
파일을 쓰거나 다른 명령을 실행하는 플래그가 있는지 먼저 본다.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .shell import Segment, program, substitutes

__all__ = ["is_harmless"]

_MAX_SEGMENTS = 300   # 구간마다 경로를 풀어 보므로, 훅 제한 시간 안에 끝날 만큼만
_LOCALE = re.compile(r"^(?:LC_\w+|LANG|LANGUAGE|TZ|NO_COLOR)=[\w.:/-]*$")
_LITERAL = re.compile(r"^[^$`*?\[\]{}]+$")
_DOCS = (".md", ".txt", ".rst")
# 플래그가 무엇이든 파일을 쓰거나 명령을 실행하지 않는 것
_PURE = {"grep", "egrep", "fgrep", "echo", "cat", "head", "tail", "wc", "ls", "stat", "test", "[", "[[", "cut", "cmp",
         "sha256sum", "md5sum", "jq", "cd", "pushd", "set-location", "realpath", "readlink", "get-content", "gc", "dir",
         "get-childitem", "gci", "select-string", "sls", "test-path", "true", "pwd"}
# 여기 맞는 인자가 있으면 무해하지 않은 것
_UNLESS = {
    "rg": re.compile(r"--pre|--hostname-bin|-\w*z|--search-zip"),
    "diff": re.compile(r"--output"),
    "printf": re.compile(r"-v"),
    "sort": re.compile(r"-\w*[oT]|--[octf]"),
    "tree": re.compile(r"-\w*[oR]|--output"),
    "find": re.compile(r"-(?:delete|exec|ok|fprint|fls)"),
}
_GIT = {"commit", "log", "diff", "grep", "show", "blame", "tag", "status", "notes", "add", "push"}
# git 은 긴 플래그를 줄여 쓸 수 있어(--exe=, --outp=) 막을 것 대신 되는 것을 적는다
_GIT_LONG = {
    "all", "amend", "author", "branch", "cached", "color", "count", "date", "decorate", "diff-filter", "dry-run", "fixed-strings",
    "follow", "force-with-lease", "format", "graph", "grep", "ignore-case", "line-number", "max-count", "message", "name-only",
    "name-status", "no-color", "no-edit", "no-merges", "numstat", "oneline", "patch", "porcelain", "pretty", "quiet", "reverse",
    "set-upstream", "short", "shortstat", "signoff", "since", "staged", "stat", "tags", "trailer", "until", "verbose", "word-diff",
}
_GH = {("pr", "create"), ("pr", "view"), ("pr", "list"), ("pr", "edit"), ("pr", "comment"), ("pr", "diff"), ("pr", "checks"),
       ("pr", "status"), ("issue", "create"), ("issue", "view"), ("issue", "list"), ("issue", "edit"), ("issue", "comment"),
       ("repo", "view"), ("search", "code"), ("search", "issues"), ("search", "prs")}
_SED_PRINT = re.compile(r"^(?:\d+|\$|/[^/]*/)(?:,(?:\d+|\$|/[^/]*/))?p$")
_SIMPLE_FLAG = re.compile(r"^-[afinprRv]+$")


def is_harmless(segments: list[Segment], writable: Callable[[str], bool], *, has_heredoc: bool) -> bool:
    """``writable(path)``: 써도 가드와 상관없는 곳인가(cd 한 곳까지 따져서)."""
    return len(segments) <= _MAX_SEGMENTS and all(_segment(s, writable, has_heredoc) for s in segments)


def _segment(seg: Segment, writable: Callable[[str], bool], has_heredoc: bool) -> bool:
    words = seg.words
    while words and _LOCALE.match(words[0]):
        words = words[1:]
    if any(substitutes(w) or "${" in w or "$_" in w for w in [*seg.words, *seg.outputs, *seg.inputs]):
        return False
    if not words or not _command(words, writable):
        return False
    files = [o for o in seg.outputs if o != "/dev/null" and not o.isdigit()]
    if not all(_LITERAL.match(o) and writable(o) for o in files):
        return False
    # 글을 파일로 옮겨 두면 나중에 실행할 수 있다
    prints_text = program(words) in ("echo", "printf") or (program(words) == "cat" and has_heredoc)
    return not (files and prints_text) or all(o.lower().endswith(_DOCS) for o in files)


def _command(words: list[str], writable: Callable[[str], bool]) -> bool:
    head, args = program(words), words[1:]
    operands = [a for a in args if not a.startswith("-")]
    if head in _UNLESS and any(_UNLESS[head].match(a) for a in args):
        return False
    if "/" in words[0] and not words[0].startswith(("/bin/", "/usr/bin/")):
        return False   # ./cat 은 우리가 아는 cat 이 아니다
    if head == "git":
        return bool(args) and args[0] in _GIT and all(
            a[2:].partition("=")[0] in _GIT_LONG if a.startswith("--") and a != "--" else not re.match(r"-[^-]*O", a)
            for a in args[1:])
    if head == "gh":
        return tuple(args[:2]) in _GH and not any(re.match(r"--web|--editor|-[we]$", a) for a in args)
    if head in _PURE or head in _UNLESS:
        return True
    if head == "kog":
        return args[:1] in (["check"], ["status"], ["config"], ["stop"])
    if head == "uniq":
        return len(operands) + args.count("-") <= 1
    if head == "sed":
        return len(args) >= 2 and args[0] == "-n" and bool(_SED_PRINT.match(args[1])) and args[2:] == operands[1:]
    if re.fullmatch(r"python[\d.]*", head):
        return args == ["-m", "json.tool"]
    if head == "tee":
        return all(_LITERAL.match(o) and writable(o) and o.lower().endswith(_DOCS) for o in operands)
    if head == "claude":
        return args[:1] in (["plugin"], ["plugins"]) and (
            args[1:2] in (["list"], ["update"], ["install"], ["enable"], ["validate"])
            or (args[1:2] in (["disable"], ["uninstall"]) and len(args) == 3 and not args[2].startswith("-")
                and "kiwoom" not in args[2] and bool(_LITERAL.match(args[2]))))
    if head in ("cp", "rm", "mkdir", "touch"):
        if not operands or not all(a in operands or _SIMPLE_FLAG.match(a) for a in args):
            return False
        written = operands[-1:] if head == "cp" else operands
        return all(_LITERAL.match(o) for o in operands) and all(writable(o) for o in written)
    return False
