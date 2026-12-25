"""가드 폴더를 이름으로 적지 않고 지우는 셸 명령을 찾는다.

``rm -rf ~/.config`` 처럼 상위 폴더를 지우거나, ``find ~/.local/state -type f -delete`` 처럼 훑어서 지우거나, 훑은 목록을
``xargs rm``·``while read``·``for`` 로 넘기는 형태다. 같은 명령 안에서 정한 변수(``D=~/.config``)와 중괄호는 풀어 본다.
``find`` 의 조건은 지키는 파일마다 따져서, 그 파일일 수 없는 것(``-name '*.pyc'``)이면 막지 않는다. 알 수 없는 조건
(``-mtime +7``)은 맞을 수 있다고 본다. 이 명령 밖에서 정한 변수는 모른다.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from .parse import _documents, _files_written
from .places import Place, Places, expand_braces
from .shell import Segment, ShellSyntaxError, _Lexer, command_words, is_text_only, program, split, substitutes

__all__ = ["MAY_DELETE", "deletes_guard"]

# 이 글자가 없는 명령은 볼 것이 없다(소문자로 바꾼 글에 쓴다)
MAY_DELETE = re.compile(r"\b(?:rm|mv|find|fd|fdfind|xargs|parallel|rsync|shred|srm|trash(?:-put)?|remove-item|move-item|ri|rd|del|erase|unlink|git\b.*\bclean)\b|>\s*[\"']?\$")
RUNS_CODE = re.compile(r"^(?:python[\d.]*w?|py|ipython3?|node|deno|bun|perl|ruby|php)$")

_RM = {"rm", "srm", "remove-item", "ri", "del", "erase", "rd", "unlink", "shred"}
_MOVE = {"mv", "move-item", "trash", "trash-put", "rimraf"}   # 폴더째 옮긴다
_OVERWRITES = {"truncate", "tee"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "eval", "pwsh", "powershell"}
_DELETING_TEXT = re.compile(r"(?i)\b(?:rm|mv|unlink|shred|truncate|remove-item|rmtree|remove)\b")
_WRAPPERS = {"timeout", "nice", "ionice", "stdbuf", "doas", "busybox"}
_CD = {"cd", "pushd", "set-location", "chdir", "sl"}
_LISTS = {"get-childitem", "gci", "dir"}
_ECHOES = {"echo", "printf", "print"}
_DECLARES = {"export", "local", "declare", "typeset", "readonly"}
_ASSIGN = re.compile(r"^(\w+)\+?=(.*)$", re.DOTALL)
_VARIABLE = re.compile(r"\$(?:env:)?(\w+)|\$\{(?:env:)?(\w+)(?:\[[@*]\])?(?::?-((?:[^{}]|\$\{\w+\})*))?\}", re.IGNORECASE)
_KNOWN_ENV = {"HOME", "USERPROFILE", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "KIWOOM_ORDER_GUARD_HOME", "CLAUDE_CONFIG_DIR",
              "APPDATA", "LOCALAPPDATA"}
_SUBSTITUTION = re.compile(r"\$\(|`")
_MAX_VALUES = 64
_MAX_VALUE = 4_096
_MAX_DEPTH = 8

# find 의 식
_ONE_ARG = re.compile(r"^-(?:i?name|i?path|i?wholename|i?lname|i?regex|regextype|x?type|size|[acm](?:time|min)|newer\w*|anewer|cnewer|user|group"
                      r"|uid|gid|perm|links|inum|samefile|fstype|maxdepth|mindepth|used|printf|fprint0?|fls|context)$")
_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
_PRINTS = {"-print", "-print0", "-printf", "-ls"}


@dataclass
class _Variable:
    values: list[str] = field(default_factory=list)
    found: list[Place] = field(default_factory=list)   # 훑은 목록에서 온 값
    listed: bool = False                               # 이 명령이 읽은 목록의 이름 하나(ls … | while read d)


def deletes_guard(command: str, cwd: str, places: Places, *, powershell: bool = False,
                  code: Callable[[str, str], bool] | None = None) -> bool:
    """``code(글, cwd)``: 인터프리터에 넘기는 코드가 가드를 고치나."""
    try:
        return _Reader(places, powershell, code).command(command, cwd)
    except RecursionError:
        return True


class _Reader:
    def __init__(self, places: Places, powershell: bool, code: Callable[[str, str], bool] | None) -> None:
        self.places = places
        self.powershell = powershell
        self.code = code
        self.variables: dict[str, _Variable] = {}
        self.feeds: dict[int, list[Segment]] = {}   # 파이프로 받는 구간 → 넘기는 구간들
        self.given: dict[int, str] = {}   # 구간이 받는 heredoc·<<< 본문
        self.loop_input = ""
        self.depth = 0

    def command(self, text: str, cwd: str) -> bool:
        if self.depth > _MAX_DEPTH:
            return False
        try:
            segments = split(text, powershell=self.powershell, functions=True)
        except ShellSyntaxError:
            return self.unreadable(text, cwd)
        before, self.depth = (self.feeds, self.given, self.loop_input), self.depth + 1
        self.feeds = _feeds(segments)
        try:
            return self.run(segments, cwd)
        finally:
            (self.feeds, self.given, self.loop_input), self.depth = before, self.depth - 1

    def unreadable(self, text: str, cwd: str) -> bool:
        """``while read f; do rm "$f"; done < <(find ~/.local/state)``: 나누지 못하니 적힌 경로만 본다."""
        if not re.search(r"<\s+<\(", text) or not _DELETING_TEXT.search(text):
            return False
        home = len(self.places.pattern("~", "") or ())
        return any(len(self.places.pattern(w, cwd) or ()) > home and self.places.under(w, cwd)
                   for w in re.split(r"[\s;|&()<>'\"`]+", text) if "/" in w)

    def run(self, segments: list[Segment], cwd: str) -> bool:
        documents = _written_only(segments)
        # xargs rm <<< ~/.config, while read f; do … done <<< "$(find …)"
        self.given = {id(s.body.host): s.body.text for s in segments if s.body and s.body.host}
        self.loop_input = "\n".join(s.body.text for s in segments if s.body and s.body.host and s.body.host.words == ["done"])
        if self.code:
            for body in {id(s.body): s.body for s in segments if s.body and id(s.body) not in documents}.values():
                if body.host and not body.host.takes_shell and self.code(body.text, cwd):
                    return True
        for before, seg in zip([Segment(), *segments], segments, strict=False):
            if id(seg.body) in documents:
                continue
            words = command_words(seg.words)
            if any(self.command(inner, cwd) for w in seg.words if substitutes(w) for inner in _substitutions(w)):
                return True
            array = _ASSIGN.match(before.words[-1]) if before.words else None
            if array and not array[2]:
                self.variables[array[1]] = self.collect(seg.words, cwd)   # files=( … )
                continue
            self.assign(seg, words, cwd)
            if self.segment(seg, words, cwd):
                return True
            if program(words) in _CD:
                targets = self.resolve(words[-1], cwd) if len(words) > 1 else ["~"]
                cwd = self.places.absolute(targets[0], cwd) if targets else cwd
        return False

    # -------------------------------------------------------------- 변수

    def assign(self, seg: Segment, words: list[str], cwd: str) -> None:
        given = seg.words[:len(seg.words) - len(words)]
        if program(words) in _DECLARES:
            given = [*given, *words[1:]]
        for word in given:
            if m := _ASSIGN.match(word):
                new = self.collect([m[2]], cwd)
                if seg.words[0] in ("then", "else", "do") and (old := self.variables.get(m[1])):
                    new = _Variable([*old.values, *new.values][-_MAX_VALUES:], [*old.found, *new.found])
                self.variables[m[1]] = new
        raw = seg.words
        if len(raw) > 3 and "for" in raw[:2] and "in" in raw[2:4]:
            at = raw.index("for")
            self.variables[raw[at + 1]] = self.collect(raw[at + 3:], cwd)
            self.variables[raw[at + 1]].listed = any(map(substitutes, raw[at + 3:]))
        elif "read" in raw[:4]:
            found = self.piped(seg, cwd) + self.named(self.loop_input, cwd)
            for name in raw[raw.index("read") + 1:]:
                if not name.startswith("-"):
                    self.variables[name] = _Variable(found=found, listed=True)
        elif program(words) in ("foreach-object", "%"):
            self.variables["_"] = _Variable(found=self.piped(seg, cwd))

    def collect(self, words: list[str], cwd: str) -> _Variable:
        out = _Variable()
        for word in words:
            out.found += self.found(word, cwd)
            values = [v for v in self.resolve(word, cwd) if len(v) <= _MAX_VALUE and not substitutes(v)]
            if len(out.values) + len(values) <= _MAX_VALUES:
                out.values += values
            else:
                out.found += [p for v in values for p in self.places.under(v, cwd)]
        return out

    def found(self, word: str, cwd: str) -> list[Place]:
        """단어 안의 ``$(find …)`` 나 목록을 담은 변수에서 올 수 있는, 지키는 것."""
        out = [p for m in _VARIABLE.finditer(word) if (v := self.variables.get(m[1] or m[2])) for p in v.found]
        if substitutes(word):
            for inner in _substitutions(word):
                try:
                    segments = split(inner, powershell=self.powershell, functions=True)
                except ShellSyntaxError:
                    continue
                feeds, self.feeds = self.feeds, _feeds(segments)
                out += self.emitted(segments[-1], cwd) if segments else []
                self.feeds = feeds
        return out

    def resolve(self, word: str, cwd: str) -> list[str]:
        """변수와 중괄호를 푼 값들. 모르는 변수는 그대로 남는다."""
        values = [word]
        if "$" in word:
            for m in list(_VARIABLE.finditer(word))[:16]:
                name = m[1] or m[2]
                if name in self.variables:
                    known = self.variables[name]
                    options = known.values or (["*"] if known.listed else [m[0]])
                elif name.upper() in _KNOWN_ENV and os.environ.get(name.upper()):
                    options = [os.environ[name.upper()]]
                elif m[3] is not None:
                    options = self.resolve(m[3], cwd)
                else:
                    options = [m[0]]
                values = [v.replace(m[0], o, 1) for v in values for o in options][:_MAX_VALUES]
        out = [e for v in values for e in (expand_braces(v) if "{" in v and len(v) <= _MAX_VALUE else [v])]
        return [os.path.expanduser(v) if re.match(r"~\w", v) else v for v in out]

    # -------------------------------------------------------------- 지우는 명령

    def segment(self, seg: Segment, words: list[str], cwd: str) -> bool:
        while program(words) in _WRAPPERS:
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"^[\d.]+[smhd]?$", words[0])):
                words = words[1:]
        head = program(words)
        if any("$" in o and (any(not p.folder for p in self.found(o, cwd)) or any(
                self.places.deleted(v, cwd, recursive=False) for v in self.resolve(o, cwd))) for o in seg.outputs):
            return True   # for f in …; do : > "$f"
        if head in _ECHOES and seg.feeds_shell and self.command(" ".join(words[1:]), cwd):
            return True
        if not words or is_text_only(words):
            return False
        if head == "git":
            at = words.index("clean") if "clean" in words else 0
            where = words[words.index("-C") + 1] if "-C" in words[:at] else "."
            return bool(at) and any(re.match(r"-\w*f|--force", w) for w in words[at:]) and any(
                self.places.under(p, cwd) for p in self.resolve(where, cwd))
        if self.code and any(RUNS_CODE.match(program([w])) for w in words) and any(
                len(w) > 12 and self.code(w, cwd) for w in words):
            return True
        if head in _SHELLS and any(re.search(r"\s", w) and self.command(w, cwd) for w in words[1:]):
            return True
        if head == "find":
            return any(self.acts(p, act) for p, act in self.find(words, cwd) if not _prints(act))
        if head in ("xargs", "parallel"):
            if any(self.acts(p, words[1:]) for p in self.piped(seg, cwd)):
                return True
            joined = [w.replace("{}", "*") for w in words if "{}" in w and "/" in w]   # ls … | xargs -I{} rm -rf ~/.config/{}
            return any(self.acts(p, words[1:]) for p in self.named(" ".join(joined), cwd))
        if head in ("fd", "fdfind"):
            at = next((i for i, w in enumerate(words) if w in ("-x", "-X", "--exec", "--exec-batch")), None)
            return at is not None and any(self.acts(p, words[at + 1:]) for p in self.fd(words[1:at], cwd))
        operands = [w for w in words[1:] if not w.startswith("-") or w == "-"]
        if head == "rsync":
            return any(w.startswith("--del") for w in words) and any(
                self.places.under(p, cwd) for w in operands[-1:] for p in self.resolve(w, cwd))
        if head not in _RM and head not in _MOVE:
            return False
        recursive = head in _MOVE or _recursive(words)
        if head in ("mv", "move-item") and len(operands) > 1:
            operands = operands[:-1]
        if self.powershell and not operands and any(self.acts(p, words) for p in self.piped(seg, cwd)):
            return True
        return any(any(self.acts(p, words) for p in self.found(w, cwd)) or any(
            self.places.deleted(p, cwd, recursive=recursive) for p in self.resolve(w, cwd)) for w in operands)

    def acts(self, place: Place, words: list[str] | str) -> bool:
        """``find -exec``·``xargs`` 뒤의 명령이 넘겨받은 것을 지우나."""
        if words == "-delete":
            return not place.folder   # 빈 폴더만 지운다. 안의 파일은 따로 따진다
        for i, word in enumerate(words):
            head = program([word])
            if head in _RM:
                return not place.folder or _recursive(words[i:])
            if head in _MOVE:
                return True
            if head in _OVERWRITES or (head in ("cp", "install") and words[-1] == "{}") or (
                    head in ("sed", "perl") and any(re.match(r"-\w*i", w) for w in words)):
                return not place.folder
            if re.search(r"\s", word) and _DELETING_TEXT.search(word):
                return True
        return False

    # -------------------------------------------------------------- 목록을 내는 명령

    def piped(self, seg: Segment, cwd: str) -> list[Place]:
        return [p for source in self.feeds.get(id(seg), []) for p in self.emitted(source, cwd)] + self.named(
            self.given.get(id(seg), ""), cwd)

    def named(self, text: str, cwd: str) -> list[Place]:
        """글에 적힌 경로(와 ``$( )`` 의 출력)에 있는, 지키는 것."""
        out = self.found(text, cwd) if "$" in text or "`" in text else []
        return out + [p for w in text.split() if "/" in w for v in self.resolve(w, cwd) for p in self.places.under(v, cwd)]

    def emitted(self, seg: Segment, cwd: str) -> list[Place]:
        """구간의 출력에 이름이 나올 수 있는, 지키는 것."""
        words = command_words(seg.words)
        head = program(words)
        operands = [w for w in words[1:] if not w.startswith("-")]
        if head == "find":
            return [p for p, act in self.find(words, cwd) if _prints(act)]
        if head in ("fd", "fdfind"):
            return self.fd(words[1:], cwd)
        if head in _ECHOES:
            return [p for w in operands for p in [*self.found(w, cwd), *(p for v in self.resolve(w, cwd) for p in self.places.under(v, cwd))]]
        if head == "ls":
            full = [w for w in operands if re.search(r"[*?\[{]", w) or any(re.match(r"-\w*d", f) for f in words[1:])]
            here = [w for w in operands or ["."] if self.places.absolute(w, cwd) == self.places.absolute(".", cwd)]
            return [p for w in [*full, *here] for v in self.resolve(w, cwd) for p in self.places.under(v, cwd)]
        if head in _LISTS:
            deep = any(re.match(r"(?i)-r", w) for w in words)
            wanted = {i + 1: w for i, w in enumerate(words) if re.match(r"(?i)-(?:filter|include)$", w)}
            roots = [w for i, w in enumerate(words) if i and i not in wanted and not w.startswith("-")] or ["."]
            return [p for w in roots for v in self.resolve(w, cwd) for p in self.places.under(v, cwd)
                    if (deep or len(p.parts) - len(self.places.pattern(v, cwd) or ()) <= 1)
                    and all(fnmatchcase(p.parts[-1], words[i].lower()) for i in wanted if i < len(words))]
        upstream = self.piped(seg, cwd)
        if head in ("grep", "egrep", "rg"):
            if upstream:
                return _grep(words[1:], upstream)
            return [p for w in operands[1:] for v in self.resolve(w, cwd) for p in self.places.under(v, cwd)]
        return upstream

    def fd(self, words: list[str], cwd: str) -> list[Place]:
        extensions = {words[i + 1].lstrip(".").lower() for i, w in enumerate(words[:-1]) if w in ("-e", "--extension")}
        operands = [w for i, w in enumerate(words) if not w.startswith("-") and (not i or words[i - 1] not in (
            "-e", "--extension", "-t", "--type", "-d", "--max-depth", "-E", "--exclude"))]
        found = [p for w in operands[1:] or ["."] for v in self.resolve(w, cwd) for p in self.places.under(v, cwd, hidden=True)
                 if not extensions or p.parts[-1].rpartition(".")[2] in extensions]
        return _grep(operands[:1], found) if operands[:1] else found

    def find(self, words: list[str], cwd: str) -> list[tuple[Place, list[str] | str]]:
        """``find`` 가 지키는 파일에 하는 일들."""
        i = 1
        while i < len(words) and re.match(r"-(?:[HLP]$|O\d?$|D$)", words[i]):
            i += 2 if words[i] == "-D" else 1
        roots = []
        while i < len(words) and not re.match(r"-\w|[(!,)]$", words[i]):
            roots.append(words[i])
            i += 1
        expression = _Expression(words[i:], lambda w: self.resolve(w, cwd))
        out = []
        for root in roots or ["."]:
            for path in self.resolve(root, cwd):
                base = len(self.places.pattern(path, cwd) or ())
                for place in self.places.under(path, cwd):
                    out += [(place, act) for act in expression.acts(place, path, len(place.parts) - base)]
        return out


class _Expression:
    """find 의 조건식. 참·거짓·모름(None)으로 따져, 어떤 동작까지 갈 수 있는지 본다."""

    def __init__(self, words: list[str], resolve: Callable[[str], list[str]]) -> None:
        self.words, self.resolve = words, resolve
        self.low, self.high = 0, float("inf")
        self.at = 0
        self.has_action = False
        self.tree = self._or()
        while self.at < len(words):   # 짝이 맞지 않는 괄호
            self.at += 1
            self.tree = ("or", [self.tree, self._or()])

    def acts(self, place: Place, root: str, depth: int) -> list[list[str] | str]:
        if not self.low <= depth <= self.high:
            return []
        done: list[list[str] | str] = []
        path = "/" + "/".join(place.parts)
        names = {path, path.lstrip("/"), "/".join([root.lower().rstrip("/"), *(place.parts[-depth:] if depth else ())])}
        value = self._value(self.tree, place, names, done)
        return done if self.has_action else ["-print"] if value is not False else []

    def _or(self) -> tuple:
        branches, current = [], []
        while self.at < len(self.words) and self.words[self.at] != ")":
            word = self.words[self.at]
            if word in ("-o", "-or", ","):
                self.at += 1
                branches.append(("and", current))
                current = []
            elif word in ("-a", "-and"):
                self.at += 1
            else:
                current.append(self._one())
        return ("or", [*branches, ("and", current)])

    def _one(self) -> tuple:
        word = self.words[self.at]
        self.at += 1
        if word in ("!", "-not"):
            return ("not", self._one()) if self.at < len(self.words) else ("test", "", "")
        if word == "(":
            inner = self._or()
            self.at += 1
            return inner
        if word in _EXEC:
            start = self.at
            while self.at < len(self.words) and self.words[self.at] != ";" and not (
                    self.words[self.at] == "+" and self.words[self.at - 1] == "{}"):
                self.at += 1
            self.at += 1
            self.has_action = True
            return ("act", self.words[start:self.at - 1])
        argument = ""
        if _ONE_ARG.match(word) and self.at < len(self.words):
            argument = self.words[self.at]
            self.at += 1
        if word in ("-maxdepth", "-mindepth"):
            if argument.isdigit():
                if word == "-maxdepth":
                    self.high = int(argument)
                else:
                    self.low = int(argument)
            return ("test", "-true", "")
        if word == "-delete" or word in _PRINTS:
            self.has_action = True
            return ("act", word)
        return ("test", word, argument)

    def _value(self, node: tuple, place: Place, names: set[str], done: list) -> bool | None:
        kind = node[0]
        if kind == "act":
            done.append(node[1])
            return None if isinstance(node[1], list) else True
        if kind == "not":
            value = self._value(node[1], place, names, done)
            return None if value is None else not value
        if kind in ("and", "or"):
            stop, out = kind == "or", kind == "and"
            for child in node[1]:
                value = self._value(child, place, names, done)
                if value is stop:
                    return stop
                out = None if value is None else out
            return out
        _, word, argument = node
        if word in ("-name", "-iname"):
            return _fits(self.resolve(argument), {place.parts[-1]})
        if word in ("-path", "-ipath", "-wholename", "-iwholename"):
            return _fits(self.resolve(argument), names)
        if word == "-type":
            return ("d" if place.folder else "f") in argument
        return {"-true": True, "-false": False, "-prune": True, "-depth": True, "-xdev": True, "-mount": True}.get(word)


def _prints(act: list[str] | str) -> bool:
    return isinstance(act, str) and act in _PRINTS


def _feeds(segments: list[Segment]) -> dict[int, list[Segment]]:
    out: dict[int, list[Segment]] = {}
    for seg in segments:
        if seg.next:
            out.setdefault(id(seg.next), []).append(seg)
    return out


def _fits(patterns: list[str], names: set[str]) -> bool | None:
    if any("$" in p or "`" in p for p in patterns):
        return None
    return any(fnmatchcase(n, p.lower()) for p in patterns for n in names)


def _grep(words: list[str], places: list[Place]) -> list[Place]:
    """``grep`` 을 지나고도 남을 수 있는 것. 읽지 못하는 패턴이면 전부."""
    flags = "".join(w[1:] for w in words if re.match(r"-\w+$", w))
    pattern = next((w for w in words if not w.startswith("-")), "")
    if re.search(r"\\[^.\-/]|[+?(){}|$`]\B.|\$\w", pattern) or any(w.startswith("--") or w == "-e" for w in words):
        return places
    try:
        wanted = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return places
    if "v" in flags:
        return [p for p in places if not wanted.search("/" + "/".join(p.parts))]
    return [p for p in places if wanted.search("/" + "/".join(p.parts))]


def _recursive(words: list[str]) -> bool:
    return any(re.match(r"-\w*r|--recursive", w, re.IGNORECASE) for w in words[1:]) or words[:1] == ["rd"]


def _substitutions(word: str) -> list[str]:
    """단어 안의 ``$( )``·백틱이 실행하는 명령들."""
    out, i = [], 0
    try:
        while m := _SUBSTITUTION.search(word, i):
            lexer = _Lexer(word, powershell=False)
            i = lexer._skip_backtick(m.start()) if m.group() == "`" else lexer._skip_nested(m.end() - 1)
            out.append(word[m.end():i - 1])
    except ShellSyntaxError:
        pass
    return out


def _written_only(segments: list[Segment]) -> set[int]:
    """글로만 남는 본문. 같은 명령에서 그 파일을 실행하거나 스크립트로 쓰면 글이 아니다."""
    documents = _documents(segments)
    for body in {id(s.body): s.body for s in segments if s.body}.values():
        files = _files_written(body.host) if body.host else []
        if any(f in s.words for s in segments if s is not body.host and not is_text_only(command_words(s.words)) for f in files):
            documents.discard(id(body))
    return documents

