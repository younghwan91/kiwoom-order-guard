"""여러 줄로 나눠 적은 주문은 한 줄로 적은 주문과 똑같이 판정하고 똑같이 센다."""

from __future__ import annotations

import pytest

from kiwoom_order_guard import hook

NOW = 1_763_700_000.0
CONFIRM = "--con" + "firm"      # 이 파일을 고칠 때 설치된 가드가 주문으로 읽지 않게 조각으로 둔다
CLI = "kiwoomcli domestic " + "orders"
RUN = '"${args[@]}"'


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path))
    return tmp_path


def event(command: str, tool: str = "Bash") -> dict:
    return {"tool_name": tool, "tool_input": {"command": command}}


def decide(command: str, tool: str = "Bash") -> list[str]:
    return hook.decide(event(command, tool), now=NOW)


def flags(qty: int) -> str:
    return f"--code 005930 --qty {qty} --order-type limit --price 1000"


def one_line(qty: int) -> str:
    return f"args=({CLI} buy {flags(qty)} {CONFIRM}); {RUN}"


# 한 줄 배열과 같은 뜻인 여러 줄 배열
ARRAYS = {
    "two-breaks": lambda q: f"args=({CLI} buy\n  {flags(q)}\n  {CONFIRM})\n{RUN}",
    "closing-line": lambda q: f"args=(\n  {CLI} buy\n  {flags(q)}\n  {CONFIRM}\n)\n{RUN}",
    "word-per-line": lambda q: "args=(\n" + "\n".join(f"{CLI} buy {flags(q)} {CONFIRM}".split()) + f"\n)\n{RUN}",
    "comments": lambda q: ("args=(\n  kiwoomcli\n  domestic  # market\n  orders  # don't (split)\n  buy  # side\n\n"
                           f"  {flags(q)}\n  # sends it\n  {CONFIRM}\n)\n{RUN}"),
    "quoted": lambda q: f"args=('kiwoomcli' \"domestic\" 'orders' \"buy\"\n  {flags(q)}\n  '{CONFIRM}')\n{RUN}",
    "declare": lambda q: f"set -e\ndeclare -a args=({CLI} buy\n  {flags(q)}\n  {CONFIRM})\n{RUN} | jq .",
    "append-all": lambda q: f"unset args\nargs+=({CLI} buy\n  {flags(q)}\n  {CONFIRM})\n{RUN}",
    "bash-heredoc": lambda q: f"bash <<'EOF'\nargs=({CLI} buy\n  {flags(q)}\n  {CONFIRM})\n{RUN}\nEOF",
    "break-before-flag": lambda q: f"args=({CLI} buy {flags(q)}\n{CONFIRM})\n{RUN}",
}


@pytest.mark.parametrize("build", [one_line, *ARRAYS.values()], ids=["one-line", *ARRAYS])
def test_an_array_over_several_lines_is_judged_and_counted_like_one_line(build, home):
    assert any("금액" in r for r in decide(build(900_000)))

    assert decide(build(1)) == []
    hook.record(event(build(1)), now=NOW)
    assert any("반복" in r for r in decide(one_line(1)))     # 센 주문은 한 줄 주문과 같은 주문이다
    assert any("반복" in r for r in decide(build(1)))

    (home / "STOP").touch()
    assert decide(build(2))


def items(*words: str) -> str:
    return ", ".join(f'"{w}"' for w in words)


HEAD = ("kiwoomcli", "domestic", "orders", "buy")
REST = ("--code", "005930", "--qty", "1", "--order-type", "limit", "--price", "1000")
PY_WRAPPED = f"import subprocess\nsubprocess.run([{items(*HEAD)},\n    {items(*REST)},\n    \"{CONFIRM}\"], check=True)"
PY_ONE_EACH = ("import subprocess\nsubprocess.run([\n" + "".join(f'    "{w}",\n' for w in (*HEAD, *REST, CONFIRM)) + "])")
PY_COMMENTS = ("import subprocess\nsubprocess.run([\n    \"kiwoomcli\",\n    \"domestic\",  # market\n"
               f"    \"orders\",  # group\n    \"buy\",  # side\n    {items(*REST)},\n    \"{CONFIRM}\",\n])")
PY_APPEND = f"import subprocess\ncmd = [{items(*HEAD, *REST)}]\ncmd.append(\"{CONFIRM}\")\nsubprocess.run(cmd)"
PY_TUPLE = f"import subprocess\nsubprocess.run((\n    {items(*HEAD)},\n    {items(*REST)},\n    \"{CONFIRM}\",\n))"
PY_STRING = f"import os\nos.system(\"{CLI} buy \"\n    \"{flags(1)} \"\n    \"{CONFIRM}\")"
PYTHON = {"wrapped": PY_WRAPPED, "one-each": PY_ONE_EACH, "comments": PY_COMMENTS, "append": PY_APPEND,
          "tuple": PY_TUPLE, "string": PY_STRING}
PY_ONE_LINE = f"import subprocess\nsubprocess.run([{items(*HEAD, *REST, CONFIRM)}])"


@pytest.mark.parametrize("body", [PY_ONE_LINE, *PYTHON.values()], ids=["one-line", *PYTHON])
@pytest.mark.parametrize("wrap", [
    "python3 - <<'EOF'\n{}\nEOF",
    "python3 <<EOF\n{}\nEOF",
    "cat <<'EOF' | python3\n{}\nEOF",
    "cat > /tmp/o.py <<'EOF'\n{}\nEOF\npython3 /tmp/o.py",
    "cat <<'EOF' | tee /tmp/o.py\n{}\nEOF",
    "cat > /tmp/o <<'EOF'\n{}\nEOF\npython3 /tmp/o",
], ids=["stdin", "unquoted", "piped", "script", "tee", "no-extension"])
def test_a_python_order_is_blocked_however_it_is_wrapped(wrap, body):
    """한 줄 목록은 수량과 관계없이 막는다(파이썬은 해석하지 않는다) — 줄을 나눠도 같다."""
    assert decide(wrap.format(body))


@pytest.mark.parametrize("command", [
    f"args=({CLI} buy {flags(1)}); args+=({CONFIRM}); {RUN}",
    f"args=({CLI} buy {flags(1)})\nargs+=({CONFIRM})\n{RUN}",
    f"args=(\n  {CLI} buy\n  {flags(1)}\n)\nargs+=(\n  {CONFIRM}\n)\n{RUN}",
    f"args=({CLI} buy {flags(1)})\nif true; then\n  args+=({CONFIRM})\nfi\n{RUN}",
    f"args=({CLI} buy {flags(1)})\nargs+=({CONFIRM} --format json)\n{RUN}",
    f"args=({CLI})\nargs+=(buy)\nargs+=({flags(1)})\nargs+=({CONFIRM})\n{RUN}",
    f"args=({CLI} buy {flags(1)})\nC={CONFIRM}\nargs+=($C)\n{RUN}",
    f"cat > /tmp/o <<'EOF'\nargs=({CLI} buy {flags(1)})\nargs+=({CONFIRM})\n{RUN}\nEOF\nbash /tmp/o",
    f"cat > /tmp/o.sh <<'EOF'\nargs=({CLI} buy {flags(1)})\nargs+=({CONFIRM})\n{RUN}\nEOF",
    f"cat > /tmp/o <<'EOF'\ncmd = [{items(*HEAD)}]\ncmd.extend([\n    \"{CONFIRM}\"])\nEOF\npython3 /tmp/o",
    f"args=({CLI} buy {flags(1)} {CONFIRM}); args+=(--qty 900000); {RUN}",      # 뒤의 --qty 가 이긴다
    f"args=({CLI} buy\n  {flags(1)}\n  {CONFIRM})\nargs+=(\n  --qty 900000\n)\n{RUN}",
    f"mapfile -t args <<'EOF'\nkiwoomcli\ndomestic\norders\nbuy\n{CONFIRM}\nEOF\n{RUN}",
])
def test_an_order_put_together_from_pieces_is_blocked(command):
    assert decide(command)


@pytest.mark.parametrize("command", [
    f"$a = @('domestic', 'orders', 'buy',\n  '--qty', '1',\n  '{CONFIRM}')\n& kiwoomcli @a",
    f"$a = @(\n  'domestic'\n  'orders'\n  'buy'\n  '--qty'\n  '1'\n  '{CONFIRM}'\n)\n& kiwoomcli @a",
])
def test_a_powershell_array_over_several_lines_is_blocked(command):
    assert decide(command, "PowerShell")


def test_appending_to_another_array_does_not_block_the_order():
    assert decide(f"logs=(a)\nargs=({CLI} buy\n  {flags(1)}\n  {CONFIRM})\nlogs+=(b)\n{RUN}") == []


PROSE = {
    "code-first": f"`orders buy` is a preview\n`{CONFIRM}` sends it",
    "bullets": f"- `orders buy`: preview\n- `{CONFIRM}`: sends it",
    "bare-flag": f"orders buy is a preview\n{CONFIRM} sends it",
    "parens": f"`orders buy` is a preview (`{CONFIRM}` sends it)",
    "korean-parens": f"`orders buy` 는 미리보기\n전송({CONFIRM})은 따로",
    "link": f"[`orders buy`](cli.md) is a preview\n- [ ] explain\n`{CONFIRM}` sends it",
}


@pytest.mark.parametrize("prose", PROSE.values(), ids=PROSE)
@pytest.mark.parametrize("wrap", [
    "cat > NOTES.md <<'EOF'\n{}\nEOF",
    "cat <<'EOF' >> NOTES.md\n{}\nEOF\ngit add NOTES.md",
    "tee NOTES.md <<'EOF'\n{}\nEOF",
    "cat <<'EOF' | tee NOTES.md\n{}\nEOF",
    "git commit -F - <<'EOF'\n{}\nEOF",
    "gh pr create --title x --body-file - <<'EOF'\n{}\nEOF",
    "cat > NOTES.md <<'EOF'\n{}\nEOF\ncat > run.sh <<'EOF'\nls\nEOF",
], ids=["cat", "append", "tee", "cat-tee", "commit", "pr", "with-script"])
def test_documents_that_explain_the_flag_still_pass(wrap, prose):
    assert decide(wrap.format(prose)) == []


@pytest.mark.parametrize("command", [
    f"args=({CLI} buy\n  {flags(900_000)})\n{RUN}",                 # 미전송 프리뷰
    f"files=(\n  a.txt\n  b.txt\n)\n{CLI} list\nls \"${{files[@]}}\"",
    f"python3 - <<'EOF'\nimport subprocess\nsubprocess.run([\n    {items(*HEAD)},\n    {items(*REST)},\n])\nEOF",
])
def test_previews_over_several_lines_pass(command):
    assert decide(command) == []
