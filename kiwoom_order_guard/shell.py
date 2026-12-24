"""셸 명령 원문을 구간(파이프·; ·&& 로 나뉜 명령 하나)과 단어로 나눈다.

``shlex`` 는 따옴표 안팎의 연산자를 구별하지 못하고 리다이렉션·주석·``$( )`` 을 모른다. 가드가 셸과 다르게
읽으면 그 차이가 곧 우회로가 된다(``--qty 1 2>&1 --qty 1000``, ``# don't`` 뒤의 주문). 여기서는 실행하거나
변수를 펼치지 않고 나누기만 한다. 확신이 없으면 :class:`ShellSyntaxError`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = ["Segment", "ShellSyntaxError", "command_words", "feeds_runner", "is_text_only", "program", "split"]

# 인자를 실행하지 않고 글자로만 다루는 명령 — 이걸로 시작하는 구간의 "orders buy" 는 주문이 아니다
_TEXT_ONLY = {"grep", "egrep", "fgrep", "rg", "ag", "echo", "printf", "cat", "less", "more", "head", "tail",
              "wc", "git", "gh", "man", "ls", "diff"}
# 파이프로 받은 글자를 실행하는 명령
_SHELLS = r"sh|bash|zsh|dash|ksh|fish|pwsh|powershell|iex|invoke-expression|eval|source|xargs|parallel"
_SHELL_RUNNER = re.compile(rf"^(?:{_SHELLS})$")
_ANY_RUNNER = re.compile(rf"^(?:{_SHELLS}|python[\d.]*|perl|ruby|node|ssh|at|batch)$")
_ASSIGNMENT = re.compile(r"^\w+\+?=")
_PREFIXES = {"then", "do", "else", "elif", "if", "!", "time", "sudo", "env", "command", "nohup", "exec"}

_REDIRECT = re.compile(r"<<<|<<-|<<|<>|<&|>>|>&|>\||[<>]")
_OPERATOR = re.compile(r"&&|\|\||\|&|;;|[;&|()]")
_NEWLINE = re.compile(r"\r?\n")


class ShellSyntaxError(ValueError):
    """나눌 수 없는 명령."""


@dataclass
class Segment:
    words: list[str] = field(default_factory=list)
    piped: bool = False                                # 앞 구간의 출력을 받는다
    outputs: list[str] = field(default_factory=list)   # > 로 쓰는 파일


class _Op(str):
    """따옴표 밖의 연산자(글자가 같은 인자 ';' 와 구별한다)."""


class _Output(str):
    """출력 리다이렉션의 파일 이름."""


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
    return words[:2] == ["kog", "check"] or program(words) in _TEXT_ONLY


def feeds_runner(segments: list[Segment], start: int, *, shells_only: bool = False) -> bool:
    """이 구간의 출력이 파이프를 따라 셸(또는 인터프리터)로 들어가나."""
    runner = _SHELL_RUNNER if shells_only else _ANY_RUNNER
    for seg in segments[start + 1:]:
        if not seg.piped:
            return False
        if runner.match(program(command_words(seg.words))):
            return True
    return False


def split(command: str, *, powershell: bool = False) -> list[Segment]:
    tokens = _Lexer(command, powershell).run()
    segments = [Segment()]
    for i, tok in enumerate(tokens):
        if isinstance(tok, _Output):
            segments[-1].outputs.append(tok)
        elif isinstance(tok, _Op):
            before, after = (tokens[i - 1] if i else _Op("")), (tokens[i + 1] if i + 1 < len(tokens) else "")
            if tok == "(" and isinstance(after, _Op) and after == ")" and not isinstance(before, _Op):
                raise ShellSyntaxError("함수 안의 주문은 보지 않는다 — 주문은 한 건씩 단독 명령으로")
            opens = tok in ("(", "{") and not segments[-1].words and segments[-1].piped
            segments.append(Segment(piped=tok in ("|", "|&") or opens))
        else:
            segments[-1].words.append(tok)
    return [s for s in segments if s.words]


class _Lexer:
    def __init__(self, text: str, powershell: bool) -> None:
        self.text = text
        self.ps = powershell
        self.escape = "`" if powershell else "\\"
        self.out: list[str] = []
        self.word: str | None = None      # None = 단어 밖
        self.quoted = False
        self.redirect = ""                # 바로 앞 리다이렉션 연산자 — 다음 단어는 인자가 아니라 파일
        self.heredocs: list[tuple[str, bool]] = []

    def run(self) -> list[str]:
        i, text = 0, self.text
        while i < len(text):
            ch = text[i]
            if ch == self.escape:
                i = self._escaped(i)
            elif ch == "'":
                end = text.find("'", i + 1)
                if end < 0:
                    raise ShellSyntaxError("명령을 나눌 수 없음: 따옴표가 닫히지 않음")
                self._add(text[i + 1:end], quoted=True)
                i = end + 1
            elif ch == '"':
                end = self._skip_double(i)
                self._add(self._unescape(text[i + 1:end - 1]), quoted=True)
                i = end
            elif text.startswith("$(", i) or (ch == "`" and not self.ps):
                end = self._skip_paren(i + 1) if ch == "$" else self._skip_backtick(i)
                self._add(text[i:end])
                i = end
            elif ch in " \t\r":
                self._flush()
                i += 1
            elif ch == "\n":
                self._flush()
                self.out.append(_Op("\n"))
                i = self._read_heredocs(i + 1)
            elif ch == "#" and self.word is None:
                end = text.find("\n", i)
                i = len(text) if end < 0 else end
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
        return self.out

    def _add(self, text: str, *, quoted: bool = False) -> None:
        self.word = (self.word or "") + text
        self.quoted |= quoted

    def _flush(self) -> None:
        word, quoted, redirect = self.word, self.quoted, self.redirect
        if word is None:
            return
        self.word, self.quoted, self.redirect = None, False, ""
        if redirect in ("<<", "<<-"):
            self.heredocs.append((word, redirect == "<<-"))
        elif redirect:
            if ">" in redirect:
                self.out.append(_Output(word))
        elif word in ("{", "}") and not quoted:
            self.out.append(_Op(word))
        else:
            self.out.append(word)

    def _operator(self, op: str) -> None:
        self._flush()
        self.redirect = ""
        self.out.append(_Op(op))

    def _escaped(self, i: int) -> int:
        if m := _NEWLINE.match(self.text, i + 1):
            return m.end()  # 줄 잇기: 앞뒤 글자가 그대로 붙는다
        self._add(self.text[i + 1:i + 2], quoted=True)
        return i + 2

    def _redirected(self, i: int) -> int:
        if self.word is not None and self.word.isdigit() and not self.quoted:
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
            delimiter, strip_tabs = self.heredocs.pop(0)
            lines: list[str] = []
            while i < len(self.text):
                end = self.text.find("\n", i)
                end = len(self.text) if end < 0 else end
                line = self.text[i:end].rstrip("\r")
                i = end + 1
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            try:
                self.out += _Lexer(body, self.ps).run()
            except ShellSyntaxError:
                self.out.append(body)  # 셸 문법이 아닌 글(don't …) — 통째로 한 단어. 주문이 들었는지는 호출부가 본다
            self.out.append(_Op("\n"))
        return i

    def _unescape(self, body: str) -> str:
        if self.ps:
            return body.replace("`", "")
        return re.sub(r'\\(?:(\r?\n)|([$`"\\]))', lambda m: m.group(2) or "", body)

    def _skip_double(self, i: int) -> int:
        """여는 큰따옴표 자리에서 닫는 큰따옴표 다음 자리까지."""
        i += 1
        while i < len(self.text):
            if self.text[i] == self.escape:
                i += 2
            elif self.text[i] == '"':
                return i + 1
            elif self.text.startswith("$(", i):
                i = self._skip_paren(i + 1)
            elif self.text[i] == "`" and not self.ps:
                i = self._skip_backtick(i)
            else:
                i += 1
        raise ShellSyntaxError("명령을 나눌 수 없음: 따옴표가 닫히지 않음")

    def _skip_paren(self, i: int) -> int:
        """``$(`` 의 여는 괄호 자리에서 짝이 맞는 닫는 괄호 다음 자리까지."""
        depth = 0
        while i < len(self.text):
            ch = self.text[i]
            if ch == self.escape:
                i += 2
                continue
            if ch == '"':
                i = self._skip_double(i)
                continue
            if ch == "'":
                end = self.text.find("'", i + 1)
                if end < 0:
                    break
                i = end + 1
                continue
            depth += (ch == "(") - (ch == ")")
            i += 1
            if depth == 0:
                return i
        raise ShellSyntaxError("명령을 나눌 수 없음: $( ) 가 닫히지 않음")

    def _skip_backtick(self, i: int) -> int:
        end = i + 1
        while (end := self.text.find("`", end)) >= 0:
            if self.text[end - 1] != "\\":
                return end + 1
            end += 1
        raise ShellSyntaxError("명령을 나눌 수 없음: 백틱이 닫히지 않음")
