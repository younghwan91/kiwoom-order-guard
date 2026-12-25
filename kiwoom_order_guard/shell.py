"""셸 명령 원문을 구간(파이프·; ·&& 로 나뉜 명령 하나)과 단어로 나눈다.

``shlex`` 는 따옴표 안팎의 연산자를 구별하지 못하고 리다이렉션·주석·``$( )`` 을 모른다. 가드가 셸과 다르게
읽으면 그 차이가 곧 우회로가 된다(``--qty 1 2>&1 --qty 1000``, ``# don't`` 뒤의 주문). 여기서는 실행하거나
변수를 펼치지 않고 나누기만 한다. 확신이 없으면 :class:`ShellSyntaxError`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Self

__all__ = ["Segment", "ShellSyntaxError", "Unparseable", "command_words", "is_text_only", "program", "split", "substitutes",
           "substitutions"]

# 인자를 실행하지 않고 글자로만 다루는 명령 — 이걸로 시작하는 구간의 "orders buy" 는 주문이 아니다
_TEXT_ONLY = {"grep", "egrep", "fgrep", "rg", "ag", "echo", "printf", "cat", "less", "more", "head", "tail",
              "wc", "git", "gh", "man", "ls", "diff"}
# git·gh 는 인자를 명령으로 실행하는 형태가 있다(git -c alias.x='!…', rebase --exec, bisect run, gh alias)
_GIT_TEXT = {"commit", "log", "diff", "grep", "show", "blame", "tag", "status", "notes", "add", "push", "fetch", "pull",
             "branch", "switch", "checkout", "stash", "merge", "remote", "reset", "restore", "revert", "cherry-pick"}
# 긴 플래그는 줄여 쓸 수 있고(--exe=), 짧은 플래그는 묶을 수 있다(-nO)
_GIT_RUNS = re.compile(r"--(?:ex(?:e|=|$)|ext-|up(?:l|=|$)|rece|op)|-[A-Za-z]*O")
_GH_TEXT = {"pr", "issue", "release", "repo", "run", "search", "api", "workflow", "gist", "label", "browse", "status"}
# 파이프로 받은 글자를 실행하는 명령
_SHELLS = r"sh|bash|zsh|dash|ksh|fish|pwsh|powershell|iex|invoke-expression|eval|source|xargs|parallel"
_SHELL_RUNNER = re.compile(rf"^(?:{_SHELLS})$")
_ANY_RUNNER = re.compile(rf"^(?:{_SHELLS}|python[\d.]*|perl|ruby|node|ssh|at|batch|crontab)$")
_ASSIGNMENT = re.compile(r"^\w+\+?=")
_ARRAY = re.compile(r"^\w+\+?=$")   # args=( … ) 의 여는 괄호 앞
_PREFIXES = {"then", "do", "else", "elif", "if", "!", "time", "sudo", "env", "command", "nohup", "exec"}

_REDIRECT = re.compile(r"<<<|<<-|<<|<>|<&|>>|>&|>\||[<>]")
_OPERATOR = re.compile(r"&&|\|\||\|&|;;|[;&|()]")
# 특별한 뜻이 없는 글자는 한꺼번에 읽는다(긴 명령에서 한 글자씩 붙이면 느리다)
_PLAIN = re.compile(r"[^\s'\"\\`$#<>&;|(){}]+")
# "$(cat <<'EOF' … EOF)" — 따옴표 친 heredoc 을 그대로 내보낼 뿐이다(Claude Code 가 커밋 메시지를 쓰는 형태).
# 이스케이프를 풀기 전의 원문에만 쓴다. 푼 뒤에는 `x\` 다음 줄의 끝 표시나 `\$(` 를 구별할 수 없다.
_LITERAL_CAT = re.compile(r"\$\(cat <<'(\w+)'\n((?:(?![ \t]*\1[ \t]*\r?\n)[^\n]*\n)*)\1\n[ \t]*\)")
_CAT_REPLACED = re.compile(r"\bfunction\s+cat\b|\bcat\s*=|\bPATH\+?=")
_SUBSTITUTION = re.compile(r"\$\(|`")
_MAX_DEPTH = 40


class ShellSyntaxError(ValueError):
    """나눌 수 없는 명령."""


class Unparseable(ValueError):
    """주문 전송 시도로 보이지만 필드를 읽지 못했다."""


@dataclass
class Segment:
    words: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)   # > 로 쓰는 파일
    inputs: list[str] = field(default_factory=list)    # < 로 읽는 파일
    feeds_shell: bool = False                          # 출력이 파이프를 따라 셸로 들어간다
    feeds_runner: bool = False                         # 〃 셸이나 인터프리터로 들어간다
    body: Body | None = field(default=None, repr=False)   # heredoc·<<< 본문에서 나온 구간이면 그 본문
    next: Segment | None = field(default=None, repr=False)            # | 로 출력을 받는 구간
    starts: str = ""                                   # 이 구간을 연 연산자와 닫은 연산자
    ends: str = ""
    # 아래는 split 안에서만 쓴다
    members: list[Segment] = field(default_factory=list, repr=False)   # `| ( … )` 처럼 묶음이 입력을 받을 때 그 안
    closes: list[Segment] = field(default_factory=list, repr=False)    # 바로 앞에서 닫힌 묶음
    takes_shell: bool = field(default=False, repr=False)
    takes_runner: bool = field(default=False, repr=False)


@dataclass(eq=False)
class Body:
    """heredoc·``<<<`` 본문. 무엇을 하는 글인지는 받는 명령(host)이 정한다: 파이썬이면 코드, ``cat > a.md`` 면 문서."""
    text: str = ""
    host: Segment | None = None


class _Op(str):
    """따옴표 밖의 연산자(글자가 같은 인자 ';' 와 구별한다)."""


class _Output(str):
    """출력 리다이렉션의 파일 이름."""


class _Input(str):
    """입력 리다이렉션의 파일 이름."""


class _BodyMark(_Op):
    """본문의 자리. 같은 표시가 받는 명령 안에 한 번, 본문의 앞뒤에 한 번씩 나온다."""

    def __new__(cls) -> Self:
        mark = super().__new__(cls, "")
        mark.body = Body()
        return mark


def command_words(words: list[str]) -> list[str]:
    """``LC_ALL=C grep``·``sudo grep``·``do grep`` 에서 실제 명령부터."""
    i = 0
    while i < len(words) and (_ASSIGNMENT.match(words[i]) or words[i] in _PREFIXES):
        i += 1
    return words[i:]


def program(words: list[str]) -> str:
    """실행 파일 이름(경로·.exe 를 떼고 소문자로)."""
    return re.split(r"[/\\]", words[0])[-1].lower().removesuffix(".exe") if words else ""


def is_text_only(words: list[str]) -> bool:
    head = program(words)
    if head == "git":
        args = words[1:]
        while args[:1] in (["--no-pager"], ["-C"]):
            args = args[2 if args[0] == "-C" else 1:]
        return bool(args) and args[0] in _GIT_TEXT and not any(_GIT_RUNS.match(a) for a in args)
    if head == "gh":
        return len(words) > 1 and words[1] in _GH_TEXT
    return words[:2] == ["kog", "check"] or head in _TEXT_ONLY


def split(command: str, *, powershell: bool = False, functions: bool = False) -> list[Segment]:
    """``functions``: ``f()`` 를 만나도 그만두지 않는다(파이썬 본문의 ``main()`` 도 같은 모양이다)."""
    tokens = _Lexer(command, powershell, trusts_cat=not _CAT_REPLACED.search(command)).run()
    segments = [Segment()]
    open_groups: list[int] = []
    bodies: list[Body] = []   # 지금 읽는 본문(겹치면 안쪽이 뒤)
    for i, tok in enumerate(tokens):
        last = segments[-1]
        if isinstance(tok, _BodyMark):
            if tok.body.host is None:
                tok.body.host = last
                continue
            if bodies and bodies[-1] is tok.body:
                bodies.pop()
            else:
                bodies.append(tok.body)
            segments.append(Segment(body=bodies[-1] if bodies else None))
            continue
        if isinstance(tok, _Output):
            last.outputs.append(tok)
            continue
        if isinstance(tok, _Input):
            last.inputs.append(tok)
            continue
        if not isinstance(tok, _Op):
            last.words.append(tok)
            continue
        before, after = (tokens[i - 1] if i else _Op("")), (tokens[i + 1] if i + 1 < len(tokens) else "")
        if not functions and tok == "(" and isinstance(after, _Op) and after == ")" and not isinstance(before, _Op):
            raise ShellSyntaxError("함수 안의 주문은 보지 않는다 — 주문은 한 건씩 단독 명령으로")
        new = Segment(body=last.body, starts=str(tok))
        last.ends = str(tok)
        if tok in ("|", "|&"):
            for source in _pipe_sources(segments):
                source.next = source.next or new
        elif tok in ("(", "{"):
            open_groups.append(len(segments) - 1)
        elif tok in (")", "}") and open_groups:
            start = open_groups.pop()
            new.closes = segments[start:]
            if not segments[start].words:
                segments[start].members = segments[start + 1:]
        segments.append(new)
    _trace_pipes(segments)
    return [s for s in segments if s.words or s.outputs or s.inputs]


def substitutes(word: str) -> bool:
    """글자만 다루는 명령의 인자라도 ``$( )``·백틱 안은 셸이 실행한다."""
    return bool(re.search(r"\$\(|`|\$\{[\s|]", word))   # ${ cmd; } 는 bash 5.3


def substitutions(word: str) -> Iterator[str]:
    """단어 안의 ``$( )``·백틱이 실행하는 명령들(바깥 것만). 짝이 맞지 않으면 :class:`ShellSyntaxError`."""
    i = 0
    while m := _SUBSTITUTION.search(word, i):
        lexer = _Lexer(word, powershell=False)
        i = lexer._skip_backtick(m.start()) if m.group() == "`" else lexer._skip_nested(m.end() - 1)
        yield word[m.end():i - 1]


def _pipe_sources(segments: list[Segment]) -> list[Segment]:
    """지금 만난 | 로 출력을 넘기는 구간들. ``{ a; b; } | c`` 와 ``for …; done | c`` 는 안의 것 전부."""
    last = segments[-1]
    if last.words in (["done"], ["fi"], ["esac"]):
        return segments
    return last.closes if last.closes and not last.words else [last]


def _trace_pipes(segments: list[Segment]) -> None:
    """파이프 끝에 셸·인터프리터가 있나. 받는 쪽이 늘 뒤에 있으므로 뒤에서부터 한 번만 훑는다."""
    for seg in reversed(segments):
        head = program(command_words(seg.words))
        if seg.next:
            seg.feeds_shell, seg.feeds_runner = seg.next.takes_shell, seg.next.takes_runner
        seg.takes_shell = bool(_SHELL_RUNNER.match(head)) or seg.feeds_shell or any(m.takes_shell for m in seg.members)
        seg.takes_runner = bool(_ANY_RUNNER.match(head)) or seg.feeds_runner or any(m.takes_runner for m in seg.members)


class _Lexer:
    def __init__(self, text: str, powershell: bool, *, depth: int = 0, expands: bool = False,
                 trusts_cat: bool = True) -> None:
        self.text = text
        self.trusts_cat = trusts_cat      # cat 을 함수·별칭·PATH 로 바꿔 놓지 않았다
        self.depth = depth                # 겹친 따옴표·$( )·heredoc. 끝없이 겹치면 읽기를 그만둔다
        self.expands = expands            # heredoc 본문: 주석처럼 보여도 $( ) 는 실행된다
        self.ps = powershell
        self.escape = "`" if powershell else "\\"
        self.out: list[str] = []
        self.word: list[str] | None = None   # 지금 단어의 조각들. None = 단어 밖
        self.quoted = False
        self.redirect = ""                # 바로 앞 리다이렉션 연산자 — 다음 단어는 인자가 아니라 파일
        self.in_array = False             # args=( … ) 안: 줄바꿈은 빈칸과 같다
        self.heredocs: list[tuple[str, bool, bool, _BodyMark]] = []   # (끝 표시, <<- 인가, 끝 표시에 따옴표, 자리)
        self.here_strings: list[tuple[str, _BodyMark]] = []

    def run(self) -> list[str]:
        i, text = 0, self.text
        while i < len(text):
            ch = text[i]
            if m := _PLAIN.match(text, i):
                self._add(m.group())
                i = m.end()
            elif ch == self.escape:
                i = self._escaped(i)
            elif ch == "'":
                end = self._skip_single(i)
                self._add(text[i + 1:end - 1], quoted=True)
                i = end
            elif ch == "$" and text.startswith("$'", i) and not self.ps:
                end = self._skip_single(i + 1)
                self._add("$" + text[i + 2:end - 1], quoted=True)  # $ 를 남겨 값을 확신하지 못한다는 표시로
                i = end
            elif ch == '"':
                end = self._skip_double(i)
                self._add(self._unescape(self._literal_cats(text[i + 1:end - 1])), quoted=True)
                i = end
            elif text.startswith(("$(", "${"), i) or (ch == "`" and not self.ps):
                end = self._skip_nested(i + 1) if ch == "$" else self._skip_backtick(i)
                self._add(text[i:end])
                i = end
            elif ch in " \t" or (ch == "\r" and (self.ps or text[i + 1:i + 2] in ("\n", ""))):
                self._flush()
                i += 1
            elif ch == "\n":
                self._flush()
                if self.in_array and not self.heredocs and not self.here_strings:
                    i += 1
                    continue
                self.out.append(_Op("\n"))
                self._emit_here_strings()
                i = self._read_heredocs(i + 1)
            elif ch == "#" and self.word is None:
                end = text.find("\n", i)
                end = len(text) if end < 0 else end
                if self.expands and re.search(r"\$\(|`", text[i:end]):
                    self.out += [text[i:end], _Op("\n")]
                i = end
            elif self.ps and text.startswith("<#", i):
                raise ShellSyntaxError("블록 주석이 든 명령은 해석하지 않는다")
            elif ch in "<>" or text.startswith("&>", i):
                i = self._redirected(i + (ch == "&"))
            elif self.ps and ch in "{}":
                self._operator(ch)
                i += 1
            elif m := _OPERATOR.match(text, i):
                self._operator(m.group())
                i = m.end()
            else:
                self._add(ch)
                i += 1
        self._flush()
        self._emit_here_strings()
        return self.out

    def _add(self, text: str, *, quoted: bool = False) -> None:
        if self.word is None:
            self.word = []
        self.word.append(text)
        self.quoted |= quoted

    def _flush(self) -> None:
        if self.word is None:
            return
        word, quoted, redirect = "".join(self.word), self.quoted, self.redirect
        self.word, self.quoted, self.redirect = None, False, ""
        if redirect in ("<<", "<<-", "<<<"):
            mark = _BodyMark()
            self.out.append(mark)
            if redirect == "<<<":
                self.here_strings.append((word, mark))
            else:
                self.heredocs.append((word, redirect == "<<-", quoted, mark))
        elif redirect:
            self.out.append(_Output(word) if ">" in redirect else _Input(word))
        elif word in ("{", "}") and not quoted:
            self.out.append(_Op(word))
        else:
            self.out.append(word)

    def _operator(self, op: str) -> None:
        if op == "(" and self.word is not None and not self.quoted and _ARRAY.match("".join(self.word)):
            self.in_array = True
        elif op == ")":
            self.in_array = False
        self._flush()
        self.redirect = ""
        self.out.append(_Op(op))

    def _escaped(self, i: int) -> int:
        # 줄 잇기: 앞뒤 글자가 그대로 붙는다. bash 는 \\r\\n 을 잇지 않는다(\\r 만 이스케이프)
        for newline in ("\n", "\r\n") if self.ps else ("\n",):
            if self.text.startswith(newline, i + 1):
                return i + 1 + len(newline)
        self._add(self.text[i + 1:i + 2], quoted=True)
        return i + 2

    def _redirected(self, i: int) -> int:
        if self.word is not None and len(self.word) == 1 and self.word[0].isdigit() and not self.quoted:
            self.word = None  # `2>` 의 파일 번호
        self._flush()
        m = _REDIRECT.match(self.text, i)
        if self.text.startswith("(", m.end()):
            raise ShellSyntaxError("<( )·>( ) 안의 주문은 보지 않는다 — 주문 명령을 그대로 실행")
        self.redirect = m.group()
        return m.end()

    def _read_heredocs(self, i: int) -> int:
        """본문도 명령처럼 나눈다 — 셸에 먹이는 것인지 문서인지 여기서는 모른다."""
        while self.heredocs:
            delimiter, strip_tabs, literal, mark = self.heredocs.pop(0)
            lines: list[str] = []
            while i < len(self.text):
                end = self.text.find("\n", i)
                end = len(self.text) if end < 0 else end
                line = self.text[i:end].rstrip("\r")
                i = end + 1
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
                lines.append(line)
            self._emit_body("\n".join(lines), mark, expands=not literal)
        return i

    def _emit_here_strings(self) -> None:
        for body, mark in self.here_strings:
            self.out.append(_Op("\n"))
            self._emit_body(body, mark, expands=False)
        self.here_strings = []

    def _emit_body(self, body: str, mark: _BodyMark, *, expands: bool) -> None:
        if self.depth >= _MAX_DEPTH:
            raise ShellSyntaxError("명령이 너무 깊게 겹침")
        mark.body.text = body
        self.out.append(mark)
        try:
            self.out += _Lexer(body, self.ps, depth=self.depth + 1, expands=expands,
                               trusts_cat=self.trusts_cat).run()
        except ShellSyntaxError:
            self.out.append(body)  # 셸 문법이 아닌 글(don't …) — 통째로 한 단어. 주문이 들었는지는 호출부가 본다
        self.out += [_Op("\n"), mark]

    def _literal_cats(self, body: str) -> str:
        """큰따옴표 안의 ``$(cat <<'EOF' … )`` 를 셸이 펼치지 않는 글로 바꾼다. 글 자체는 남겨 호출부가 본다."""
        if self.ps or not self.trusts_cat or "$(cat <<'" not in body:
            return body
        out, i = [], 0
        while i < len(body):
            if body[i] == "\\":
                out.append(body[i:i + 2])
                i += 2
            elif m := _LITERAL_CAT.match(body, i):
                out.append(re.sub(r"[$`\\]", "'", m.group(2)))
                i = m.end()
            elif body.startswith(("$(", "${"), i):
                end = self._nested_end(body, i)
                out.append(body[i:end])
                i = end
            else:
                out.append(body[i])
                i += 1
        return "".join(out)

    def _nested_end(self, body: str, i: int) -> int:
        return _Lexer(body, self.ps, depth=self.depth, trusts_cat=self.trusts_cat)._skip_nested(i + 1)

    def _unescape(self, body: str) -> str:
        if self.ps:
            return body.replace("`", "")
        return re.sub(r'\\(?:(\r?\n)|([$`"\\]))', lambda m: m.group(2) or "", body)

    def _skip_single(self, i: int) -> int:
        """여는 작은따옴표 자리에서 닫는 자리 다음까지. $'…' 안에서는 이스케이프한 따옴표가 닫지 않는다."""
        ansi = i > 0 and self.text[i - 1] == "$" and not self.ps
        i += 1
        while i < len(self.text):
            if ansi and self.text[i] == "\\":
                i += 2
            elif self.text[i] == "'":
                return i + 1
            else:
                i += 1
        raise ShellSyntaxError("명령을 나눌 수 없음: 따옴표가 닫히지 않음")

    def _skip_double(self, i: int) -> int:
        """여는 큰따옴표 자리에서 닫는 큰따옴표 다음 자리까지."""
        i += 1
        while i < len(self.text):
            if self.text[i] == self.escape:
                i += 2
            elif self.text[i] == '"':
                return i + 1
            elif self.text.startswith(("$(", "${"), i):
                i = self._skip_nested(i + 1)
            elif self.text[i] == "`" and not self.ps:
                i = self._skip_backtick(i)
            else:
                i += 1
        raise ShellSyntaxError("명령을 나눌 수 없음: 따옴표가 닫히지 않음")

    def _skip_nested(self, i: int) -> int:
        """``$(`` 나 ``${`` 의 여는 괄호 자리에서 짝이 맞는 닫는 괄호 다음 자리까지."""
        opening, closing = self.text[i], ")" if self.text[i] == "(" else "}"
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            raise ShellSyntaxError("명령이 너무 깊게 겹침")
        if self.trusts_cat and not self.ps and (m := _LITERAL_CAT.match(self.text, i - 1)):
            self.depth -= 1
            return m.end()   # 본문의 따옴표(don't)는 짝을 맞추지 않는다
        level = 0
        while i < len(self.text):
            ch = self.text[i]
            if ch == self.escape:
                i += 2
            elif ch == '"':
                i = self._skip_double(i)
            elif ch == "'":
                i = self._skip_single(i)
            elif self.text.startswith(("$(", "${"), i):
                i = self._skip_nested(i + 1)
            else:
                level += (ch == opening) - (ch == closing)
                i += 1
                if level == 0:
                    self.depth -= 1
                    return i
        raise ShellSyntaxError("명령을 나눌 수 없음: 괄호가 닫히지 않음")

    def _skip_backtick(self, i: int) -> int:
        end = i + 1
        while (end := self.text.find("`", end)) >= 0:
            if self.text[end - 1] != "\\":
                return end + 1
            end += 1
        raise ShellSyntaxError("명령을 나눌 수 없음: 백틱이 닫히지 않음")
