"""에이전트가 가드를 무르는 도구 호출을 찾는다: 설정·상태 파일 쓰기, 비상정지 해제, 플러그인 끄기·고치기.

읽기는 허용한다 — 왜 막혔는지 설명할 수 있어야 한다. 셸 명령은 구간마다 "무슨 프로그램이 어느 경로를 쓰나"로
판단하고, 나눌 수 없는 명령은 글 전체에서 찾는다. 마음먹은 우회까지 막지는 못한다(가이드 "못 막는 것").
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Iterator
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

from .config import config_dir, state_dir
from .parse import COMMAND_KEYS, SHELL_TOOLS
from .shell import Segment, ShellSyntaxError, command_words, is_text_only, program, split, substitutes

__all__ = ["EDIT_TOOLS", "edited_text", "touches_guard"]

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_HUMAN = "가드 설정·상태와 가드 켜고 끄기는 사람이 직접 한다 — 에이전트는 건드리지 않는다"
_SETTINGS_BY_SHELL = ("이 플러그인이 켜져 있는 Claude Code 설정 파일은 셸로 고치지 않는다 — 가드가 꺼지는지 볼 수 있게 "
                      "Edit·Write 도구로")

# 아래 정규식은 전부 _fold 한 글(소문자, 구분자 /)에 쓴다. Windows 는 대소문자를 가리지 않는다.
_END = r"(?=$|[/\s'\"*;.)\]])"
_PROTECTED = re.compile(
    rf"(?:^|[/\s'\"=])(?:\.config|\.local/state)/kiwoom-order-guard{_END}"
    rf"|appdata(?:/roaming|/local)?[%}}]?/kiwoom-order-guard{_END}"
    r"|\.claude/plugins/(?:cache|marketplaces)/[^/\s]*kiwoom-order-guard"
    r"|\.claude/plugins/installed_plugins\.json"
    r"|kiwoom-o[\w-]*\*"
)
# 폴더 이름만으로 짐작하는 모양. cwd 를 붙인 경로에는 쓰지 않는다(레포 폴더 안의 `make stop`)
_LIKELY = re.compile(rf"kiwoom-order-guard/(?:config\.toml|stop|state){_END}")
_HUMAN_ONLY = re.compile(r"\b(?:kog|kiwoom_order_guard\.cli)(?:\.exe)?[\s\"']+(?:resume|init)\b")
_PLUGIN_OFF = re.compile(
    r"\bplugins?\s+(?:marketplace\s+)?(?:disable|uninstall|remove|rm)\b[^\n]*kiwoom-order-guard"
    r"|\bplugins?\s+disable\b[^\n]*\s(?:-a|--all)\b"
)
_STOP = re.compile(r"\bstop\b")
_DELETE = re.compile(r"-delete\b|\b(?:rm|unlink|mv)\b")
_SETTINGS = re.compile(r"settings(?:\.local)?\.json\b")
_HOOK_OFF = ("disableallhooks", "kiwoom_order_guard_home")
_ENABLED = re.compile(r'"kiwoom-order-guard@[^"]*"\s*:\s*true')
_ENTRY = re.compile(r'"kiwoom-order-guard@[^"]*"')
# 이 글자가 하나도 없는 셸 명령은 나눠 보지 않는다(모든 Bash 호출에서 돌기 때문)
_HINT = re.compile(r"kiwoom|\bkog\b|\bstop\b|settings|disableallhooks|plugin|\.config|\.local|appdata|\.claude")

_READERS = {"stat", "file", "test", "[", "[[", "sort", "uniq", "cut", "cmp", "tree", "sha256sum", "md5sum", "jq",
            "cd", "pushd", "set-location", "realpath", "readlink", "get-content", "gc", "type", "dir",
            "get-childitem", "gci", "select-string", "sls", "test-path"}
_GIT_READS = {"commit", "log", "diff", "grep", "show", "blame", "tag", "status", "notes"}
_COPIERS = {"cp", "copy", "copy-item", "install", "rsync", "scp"}   # 원본은 읽기만 한다
# 쓰는 곳을 마지막 인자 대신 플래그로 받는 형태(cp -t DIR, Copy-Item -Destination …)
_TARGET_FLAG = re.compile(r"-\w{0,4}t$|-t|--t|-dest", re.IGNORECASE)
_REMOVERS = {"rm", "rmdir", "mv", "unlink", "remove-item", "move-item", "ri", "del", "erase", "rd", "move", "ren",
             "rename-item"}
_WRITERS = _COPIERS | _REMOVERS | {"tee", "sed", "perl", "truncate", "ln", "dd", "set-content", "add-content",
                                   "clear-content", "out-file", "new-item", "sponge"}
_DRIVE_PATH = re.compile(r"\b[A-Za-z]:\\[^\s'\"]*")
_CD = {"cd", "pushd", "set-location"}
_HOME_VARS = re.compile(r"^(?:~(?=$|[/\\])|\$HOME\b|\$\{HOME\}|\$env:USERPROFILE\b|%USERPROFILE%)", re.IGNORECASE)
_MCP_READ = re.compile(r"(?:^|_)(?:read|get|list|search|stat|info|tree|view|find)(?:_|$)")
_PATH_KEY = re.compile(r"path|file|dir|source|dest|target|uri", re.IGNORECASE)


def touches_guard(event: dict) -> str | None:
    """가드를 무르는 호출이면 막는 사유."""
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    name = str(event.get("tool_name") or "")
    cwd = str(event.get("cwd") or "")
    if name in EDIT_TOOLS:
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        return _edit(path, tool_input, cwd)
    if name in SHELL_TOOLS:
        return _shell(str(tool_input.get("command") or ""), cwd, powershell=name == "PowerShell")
    if name.startswith("mcp__"):
        return _mcp(name.rsplit("__", 1)[-1].lower(), tool_input, cwd)
    return None


def edited_text(tool_input: dict) -> str:
    """편집 도구가 새로 쓰는 글만(Edit 의 old_string 은 빼고)."""
    parts = [str(tool_input.get(k) or "") for k in ("content", "new_string", "new_source")]
    parts += [str(e.get("new_string") or "") for e in _edits(tool_input)]
    return "\n".join(parts)


def _edits(tool_input: dict) -> list[dict]:
    edits = tool_input.get("edits")
    return [e for e in edits if isinstance(e, dict)] if isinstance(edits, list) else []


# ------------------------------------------------------------------ 경로

def _fold(text: str) -> str:
    return text.replace("\\", "/").lower()


def _absolute(path: str, cwd: str) -> str:
    """홈과 cwd 를 풀고 .. 를 접는다(대소문자는 그대로). cwd 를 모르면 상대 경로로 남는다."""
    path = _HOME_VARS.sub(lambda _: str(Path.home()), path).replace("\\", "/")
    if cwd and not re.match(r"/|[A-Za-z]:|[$%]", path):
        path = f"{cwd}/{path}"
    return posixpath.normpath(path) if path else ""


def _guard_dirs() -> set[str]:
    return _with_real_paths(str(config_dir()), str(state_dir()))


@lru_cache(maxsize=4)
def _with_real_paths(*dirs: str) -> set[str]:
    return {_fold(d) for d in [*dirs, *map(_real, dirs)]}


def _real(path: str) -> str:
    try:
        return os.path.realpath(path)
    except (OSError, ValueError):   # NUL·짝 없는 서로게이트가 든 경로
        return path


def _is_protected(path: str, cwd: str, *, follow: bool = True) -> bool:
    absolute = _absolute(path, cwd)
    folded = _fold(absolute)
    if _LIKELY.search(_fold(path)) or _PROTECTED.search(_fold(path)) or _PROTECTED.search(folded):
        return True
    # 심볼릭 링크는 파일을 만지는 명령에서만 따라간다(긴 글의 단어마다 디스크를 보지 않게)
    places = {folded, _fold(_real(absolute))} if follow and posixpath.isabs(absolute) else {folded}
    return any(p == d or p.startswith(f"{d}/") for d in _guard_dirs() for p in places)


def _contains_guard(path: str, cwd: str) -> bool:
    """지우거나 옮기면 가드도 함께 사라지는 상위 폴더인가(글로브 포함)."""
    pattern = _fold(_absolute(path, cwd)).removesuffix("/*").split("/")
    claude = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    targets = _guard_dirs() | {_fold(f"{claude}/plugins/cache/kiwoom-order-guard")}
    return len(pattern) > 1 and any(
        fnmatchcase("/".join(t.split("/")[:len(pattern)]), "/".join(pattern)) for t in targets)


# ------------------------------------------------------------------ Claude Code 설정 파일

def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return ""


def _settings_with_guard(path: str, cwd: str) -> bool:
    return bool(_SETTINGS.search(_fold(path)) and _ENABLED.search(_read(_absolute(path, cwd))))


def _loosens(body: str) -> bool:
    return any(h in body.lower() for h in _HOOK_OFF) or bool(_ENTRY.search(body) and not _ENABLED.search(body))


def _edit(path: str, tool_input: dict, cwd: str) -> str | None:
    if _is_protected(path, cwd):
        return _HUMAN
    if not _SETTINGS.search(_fold(path)):
        return None
    body = edited_text(tool_input)
    if _loosens(body):
        return _HUMAN
    before = _read(_absolute(path, cwd))
    if _ENABLED.search(before) and not _ENABLED.search(_after_edit(before, tool_input)):
        return _HUMAN  # 지금 켜져 있는 이 플러그인 항목을 빼거나 뒤집는다
    return None


def _after_edit(text: str, tool_input: dict) -> str:
    if "content" in tool_input:
        return str(tool_input.get("content") or "")
    for edit in _edits(tool_input) or [tool_input]:
        old = str(edit.get("old_string") or "")
        if old:
            text = text.replace(old, str(edit.get("new_string") or ""), -1 if edit.get("replace_all") else 1)
    return text


# ------------------------------------------------------------------ 셸

def _shell(command: str, cwd: str, *, powershell: bool = False, depth: int = 0) -> str | None:
    # bash 는 따옴표 없는 C:\Users 의 \ 를 지우지만, 뜻한 경로는 분명하니 그대로 읽는다
    command = _DRIVE_PATH.sub(lambda m: m.group().replace("\\", "/"), command)
    folded = _fold(command)
    if not _HINT.search(folded) and not any(posixpath.basename(d) in folded for d in _guard_dirs()):
        return None
    try:
        if depth > 10:
            raise ShellSyntaxError("명령이 너무 깊게 겹침")
        segments = split(command, powershell=powershell)
    except ShellSyntaxError:
        blunt = (_PROTECTED, _LIKELY, _HUMAN_ONLY, _PLUGIN_OFF)
        return _HUMAN if any(p.search(folded) for p in blunt) or "disableallhooks" in folded else None
    for seg in segments:
        words = command_words(seg.words)
        if reason := _segment(seg, words, folded, cwd):
            return reason
        if not is_text_only(words):
            for w in words:   # bash -c "cd ~/.config && rm -rf …"
                if w != command and re.search(r"\s", w) and (
                        reason := _shell(w, cwd, powershell=powershell, depth=depth + 1)):
                    return reason
        if program(words) in _CD and len(words) > 1:
            cwd = _absolute(words[-1], cwd)
    return None


def _reads_only(words: list[str]) -> bool:
    head = program(words)
    if head == "git":
        return len(words) > 1 and words[1] in _GIT_READS
    if head == "sed":
        return not any(re.match(r"-\w*i|--in-place", w) for w in words[1:])
    if head == "find":
        return not any(re.match(r"-(?:delete|exec|ok|fprint)", w) for w in words)
    return is_text_only(words) or head in _READERS


def _segment(seg: Segment, words: list[str], command: str, cwd: str) -> str | None:
    text = _fold(" ".join(words))
    if is_text_only(words) and not seg.feeds_runner:
        # 글자만 다뤄도 $( )·백틱 안은 셸이 실행한다
        text = _fold(" ".join(w for w in words if substitutes(w)))
    if _HUMAN_ONLY.search(text) or _PLUGIN_OFF.search(text) or "disableallhooks" in text:
        return _HUMAN
    head = program(words)
    deletes = head in _REMOVERS or _DELETE.search(text)   # 뒤의 것은 find … -exec rm
    if _STOP.search(text) and deletes and (".config" in command or "kiwoom-order-guard" in command):
        return _HUMAN

    reads = _reads_only(words) and not seg.feeds_shell
    if head == "kog":   # resume·init 은 위에서 막았다. stop 은 설정 폴더 안에서도 되어야 한다
        written = []
    elif reads:
        written = [w for w in words if substitutes(w)]
    elif head in _COPIERS and not any(_TARGET_FLAG.match(w) for w in words[1:]):
        written = [w for w in words[1:] if not w.startswith("-")][-1:]
    else:
        written = [part for w in seg.words for part in {w, w.partition("=")[2]} if part]
    written += seg.outputs
    follow = head in _WRITERS
    if any(_is_protected(w, cwd, follow=follow or w in seg.outputs) for w in written):
        return _HUMAN
    if head in _REMOVERS and any(_contains_guard(w, cwd) for w in words[1:] if not w.startswith("-")):
        return _HUMAN
    writes_settings = written if head in _WRITERS and not reads else seg.outputs
    if any(_SETTINGS.search(_fold(w)) for w in writes_settings) and any(
            h in command for h in (*_HOOK_OFF, "kiwoom-order-guard@", "enabledplugins")):
        return _HUMAN
    if any(_settings_with_guard(w, cwd) for w in writes_settings):
        return _SETTINGS_BY_SHELL
    if _SETTINGS.search(text) and not (reads and head != "jq") and any(
            h in command for h in ("kiwoom-order-guard@", "enabledplugins", "kiwoom_order_guard_home")):
        return _HUMAN
    return None


# ------------------------------------------------------------------ MCP

def _strings(value: object, key: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, key)


def _mcp(action: str, tool_input: dict, cwd: str) -> str | None:
    """경로를 쓰는 필드와 명령 필드만 본다. 글 본문에 설정 경로가 나오는 것은 막지 않는다."""
    for key, value in _strings(tool_input):
        if key.lower() in COMMAND_KEYS:
            if reason := _shell(value, cwd):
                return reason
        elif _PATH_KEY.search(key) and not _MCP_READ.search(action):
            path = value.removeprefix("file://")
            if _is_protected(path, cwd):
                return _HUMAN
            body = "\n".join(v for _, v in _strings(tool_input))
            if _SETTINGS.search(_fold(path)) and _loosens(body):
                return _HUMAN
            if _settings_with_guard(path, cwd) and not _ENABLED.search(str(tool_input.get("content") or "")):
                return _SETTINGS_BY_SHELL
    return None
