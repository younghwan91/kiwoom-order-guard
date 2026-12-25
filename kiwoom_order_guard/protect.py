"""에이전트가 가드를 무르는 도구 호출을 찾는다: 설정·상태 파일 쓰기, 비상정지 해제, 플러그인 끄기·고치기.

읽기는 허용한다 — 왜 막혔는지 설명할 수 있어야 한다. 셸 명령은 두 번 본다. 구간마다 "무슨 프로그램이 어느 경로를
쓰나"로 막을 것을 찾고, 거기서 걸리지 않아도 글에 가드 이야기가 있으면(:data:`_MENTIONS`) 무해하다고 증명될 때만
(:mod:`.harmless`) 통과시킨다. 분리기가 모르는 표현이 그대로 구멍이 되지 않게 하기 위해서다.
마음먹은 우회까지 막지는 못한다(가이드 "못 막는 것").
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Callable, Iterator
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

from .config import config_dir, state_dir
from .deletes import MAY_DELETE, deletes_guard
from .harmless import is_harmless
from .parse import COMMAND_KEYS, SHELL_TOOLS
from .places import Places
from .pyfiles import MAY_CHANGE, changes_guard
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
    r"|kiwoom-o(?:(?!kiwoom-o)[\w-])*\*"
)
# 폴더 이름만으로 짐작하는 모양. cwd 를 붙인 경로에는 쓰지 않는다(레포 폴더 안의 `make stop`)
_LIKELY = re.compile(rf"kiwoom-order-guard/(?:config\.toml|stop|state){_END}")
_HUMAN_ONLY = re.compile(r"\b(?:kog|kiwoom_order_guard\.cli)(?:\.exe)?[\s\"']+(?:resume|init)\b")
_PLUGIN_OFF = re.compile(r"\bplugins?\s+(?:marketplace\s+)?(?:disable|uninstall|remove|rm)\b")
_OUR_PLUGIN = re.compile(r"kiwoom-order-guard|\s(?:-a|--all)\b")
_STOP = re.compile(r"\bstop\b")
_DELETE = re.compile(r"-delete\b|\b(?:rm|unlink|mv)\b")
_SETTINGS = re.compile(r"settings(?:\.local)?\.json\b")
# 글 어디에든 있으면 의심하는 것
_MENTIONS = re.compile(
    r"(?:\.config|\.local/state|appdata[%}]?(?:/roaming|/local)?)/kiwoom-order-guard"
    r"|kiwoom-order-guard/(?:config\.toml|stop\b|state)|kiwoom-o(?:(?!kiwoom-o)[\w-])*\*"
    r"|\.claude/plugins/(?:installed_plugins|(?:cache|marketplaces)/[^/\s]*kiwoom-order-guard)"
    r"|\b(?:kog|kiwoom_order_guard\.cli)(?:\.exe)?[\s\"'/]+(?:resume|init)\b"
    r"|disableallhooks"
)
_DELETES = re.compile(r"-delete\b|\b(?:rm|unlink|mv|del|ri|remove-item|move-item)\b")
_HOOK_OFF = ("disableallhooks", "kiwoom_order_guard_home")
_ENABLED = re.compile(r'"kiwoom-order-guard@[^"]*"\s*:\s*true')
_ENTRY = re.compile(r'"kiwoom-order-guard@[^"]*"')
# 이 글자가 하나도 없는 셸 명령은 나눠 보지 않는다(모든 Bash 호출에서 돌기 때문)
_HINT = re.compile(r"kiwoom|\bkog\b|\bstop\b|settings|disableallhooks|plugin|\.config|\.local|appdata|\.claude")

_RUNS_CODE = re.compile(r"\b(?:python|node|deno|bun|perl|ruby|php)")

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
_HOME_ANYWHERE = re.compile(r"~(?=/)|\$home\b|\$\{home\}|\$env:userprofile\b|%userprofile%")
_MCP_READ = re.compile(
    r"^(?:read|get|list|search|stat|info|tree|view|find)"
    r"(?:_(?:text|media|multiple|allowed|file|files|info|content|contents|directory|directories|dir|dirs|tree|path|paths"
    r"|code|issue|issues|pull|request|requests|commit|commits|repository|repositories))*$")
# 받은 글을 실행할 수 있는 도구(서버 이름까지 본다)
_MCP_RUNS = re.compile(r"exec|eval|run|shell|term|tmux|ssh|repl|python|query|send|type|keys|input")
# 사람이 읽는 글이 들어가는 필드 / 파일 본문. 뒤의 것은 어느 파일인지 함께 적혀 있을 때만 글로 본다
_PROSE = {"title", "body", "message", "description", "comment", "subject", "summary", "query", "prompt"}
_FILE_KEYS = {"path", "file_path", "filepath", "filename", "file", "uri"}
_CONTENT = {"content", "contents", "text", "new_string", "old_string", "new_text", "old_text", "newtext", "oldtext",
            "new_str", "old_str"}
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
        return _mcp(name.lower(), tool_input, cwd)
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
        path = f"{cwd}/{path}".replace("\\", "/")   # 바꾸지 않으면 .. 이 C:\… 전체를 한 폴더로 보고 지운다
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


@lru_cache(maxsize=4)
def _places(config: str, state: str, claude: str) -> Places:
    """지우면 횟수·비상정지·설정이나 설치된 훅이 사라지는 파일들."""
    plugin = f"{claude}/plugins/cache/kiwoom-order-guard"
    folders = {config: ("config.toml", "STOP"), state: ("state.json", "initialized"),
               plugin: ("kiwoom-order-guard/0/hooks/hooks.json", "kiwoom-order-guard/0/kiwoom_order_guard/hook.py")}
    return Places({**{_real(k): v for k, v in folders.items()}, **folders}, _absolute)


def _guard_places() -> Places:
    return _places(str(config_dir()), str(state_dir()), os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude"))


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
    if not depth and (reason := _indirect(command, folded, cwd, powershell)):
        return reason
    if not _HINT.search(folded) and not any(posixpath.basename(d) in folded for d in _guard_dirs()):
        return None
    try:
        if depth > 10:
            raise ShellSyntaxError("명령이 너무 깊게 겹침")
        segments = split(command, powershell=powershell)
    except ShellSyntaxError:
        blunt = (_PROTECTED, _LIKELY, _HUMAN_ONLY)
        return _HUMAN if any(p.search(folded) for p in blunt) or _mentions_guard(command) else None
    start = cwd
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
    if _mentions_guard(command) and not is_harmless(
            segments, _writable_after_cds(segments, start), has_heredoc="<<" in command):
        return _HUMAN + ". 읽기는 cat·grep 같은 명령 하나로"
    return None


def _indirect(command: str, folded: str, cwd: str, powershell: bool) -> str | None:
    """가드 폴더를 이름으로 적지 않은 삭제와, 경로를 조각으로 만드는 코드."""
    runs = bool(_RUNS_CODE.search(folded) and MAY_CHANGE.search(command))
    if not runs and not MAY_DELETE.search(folded):
        return None
    places = _guard_places()

    def code(text: str, folder: str) -> bool:
        return changes_guard(text, folder, places, shell=lambda c, f: _shell(c, f) is not None)

    return _HUMAN if deletes_guard(command, cwd, places, powershell=powershell, code=code if runs else None) else None


def _turns_plugin_off(folded: str) -> bool:
    m = _PLUGIN_OFF.search(folded)
    return bool(m and _OUR_PLUGIN.search(folded, m.end()))


def _mentions_guard(text: str) -> bool:
    folded = _fold(text)
    at_home = _HOME_ANYWHERE.sub(lambda _: _fold(str(Path.home())), folded)
    if _MENTIONS.search(folded) or _turns_plugin_off(folded) or any(d in folded or d in at_home for d in _guard_dirs()):
        return True
    near = "kiwoom-order-guard" in folded or ".config" in folded
    if near and re.search(r"\bSTOP\b", text) and _DELETES.search(folded):
        return True
    return bool(_SETTINGS.search(folded) and ("kiwoom-order-guard" in folded or "enabledplugins" in folded))


def _writable_after_cds(segments: list[Segment], cwd: str) -> Callable[[str], bool]:
    """cd 는 실패하거나 서브셸 안일 수 있다. 있을 수 있는 폴더 전부에서 가드와 상관없는 경로여야 쓸 수 있다."""
    folders: set[str] = {cwd}
    unknown = False
    for seg in segments:
        words = command_words(seg.words)
        if program(words) not in _CD:
            continue
        target = words[-1] if len(words) > 1 else "~"
        unknown |= target == "-" or bool(re.search(r"[$`*?]", target.replace("$HOME", ""))) or len(folders) > 64
        if not unknown:
            folders |= {_absolute(target, f) for f in folders}

    def writable(path: str) -> bool:
        folded = _fold(path)
        if _SETTINGS.search(folded) or re.search(r"(?:^|/)stop$", folded) or "/.claude" in folded:
            return False
        if unknown and not posixpath.isabs(_absolute(path, "")):
            return False
        return not any(_is_protected(path, f) or _contains_guard(path, f) for f in folders)
    return writable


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
    if _HUMAN_ONLY.search(text) or _turns_plugin_off(text) or "disableallhooks" in text:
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
            if key:   # {"files": {"…/config.toml": "…"}} 처럼 경로가 키로 온다
                yield key, str(k)
            yield from _strings(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, key)


def _mcp(tool: str, tool_input: dict, cwd: str) -> str | None:
    """알려진 읽기가 아니면 모든 필드를 본다. 사람이 읽는 글과, 어느 파일인지 적힌 본문만 예외다."""
    server, _, action = tool.rpartition("__")
    fields = [(k.lower(), v) for k, v in _strings(tool_input)]
    cwd = str(tool_input.get("cwd") or tool_input.get("workdir") or cwd)
    reads = bool(_MCP_READ.match(action))
    runs = bool(_MCP_RUNS.search(f"{server}_{action}"))
    names_file = any(k in _FILE_KEYS for k, _ in fields)

    command = "\n".join(" ".join(v for k, v in fields if k == key) for key in COMMAND_KEYS).strip()
    if command and (reason := _shell(command, cwd)):
        return reason
    others = [v for k, v in fields if k not in COMMAND_KEYS
              and not (reads and _PATH_KEY.search(k))
              and not (k in _PROSE and not runs)
              and not (k in _CONTENT and names_file and not runs)]
    if _mentions_guard("\n".join(others)) or (not _mentions_guard(command) and _mentions_guard(" ".join([command, *others]))):
        return _HUMAN
    if reads:
        return None
    body = "\n".join(v for _, v in fields)
    for path in (v.removeprefix("file://") for k, v in fields if _PATH_KEY.search(k)):
        if _is_protected(path, cwd) or (_SETTINGS.search(_fold(path)) and _loosens(body)):
            return _HUMAN
        if _settings_with_guard(path, cwd) and not _ENABLED.search(str(tool_input.get("content") or "")):
            return _SETTINGS_BY_SHELL
    return None
