"""가드는 명령을 셸과 똑같이 읽어야 한다 — 읽는 방식이 다르면 그 차이가 우회로가 된다."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from kiwoom_order_guard import hook, parse
from kiwoom_order_guard.shell import split

ROOT = Path(__file__).parents[1]
NOW = 1_763_700_000.0
HEAD = "kiwoomcli domestic orders buy --code 005930"
BIG = f"{HEAD} --qty 1000 --order-type limit --price 70000"
SMALL = f"{HEAD} --qty 1 --order-type limit --price 70000 --confirm"
SELL = "kiwoomcli domestic orders sell --code 005930 --qty 1 --order-type market --confirm"
CANCEL = "kiwoomcli domestic orders cancel --code 005930 --order-id 0001234 --qty 1 --confirm"
PREVIEW = "python -m kw_runtime.cli order-preview --side buy --symbol 005930"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path))
    return tmp_path


def decide(command: str, tool: str = "Bash") -> list[str]:
    return hook.decide({"tool_name": tool, "tool_input": {"command": command}}, now=NOW)


@pytest.mark.parametrize("cmd", [
    f"{BIG} 2>/dev/null --confirm",
    f"{BIG} > out.json --confirm",
    f"{BIG} &> out.json --confirm",
    f"{BIG} --profile ';' --confirm",
    f"{BIG} --con\\\nfirm",
    f"echo start # don't retry\n{BIG} --confirm\necho done # it's sent",
    f"echo hi # note \\\n{BIG} --confirm",
    f"cat <<EOF\ndon't\nEOF\n{BIG} --confirm\necho \"it's\"",
])
def test_order_is_read_the_way_the_shell_reads_it(cmd):
    assert any("금액" in r for r in decide(cmd)), decide(cmd)


@pytest.mark.parametrize("cmd", [
    f"{PREVIEW} --qty 1 --order-type limit --price 70000 2>&1 --qty 1000",         # 뒤의 --qty 가 이긴다
    f'X="--qty 1000"; {HEAD} --order-type limit --qty 1 --price 70000 $X --confirm',
    f'{HEAD} --order-type limit --qty 1 --price 70000 "${{ARGS[@]}}" --confirm',
    "A=buy; kiwoomcli domestic orders $A --code 005930 --qty 1000 --order-type limit --price 70000 --confirm",
    f"C=--confirm; {BIG} $C",
    f"{HEAD} --qty $(echo 1000) --order-type limit --price 70000 --confirm",
    f"{HEAD} --qty 1 --order-type limit --price nan --confirm",
    "python -m kw_runtime.cli order-preview --side buy --market US --symbol TSLA --qty 1000 --price 400",
    "python -m kw_runtime.cli order-preview --kind modify --order-id 1 --market US --qty 1 --price 400",
    f"echo '{SMALL}' | bash",
    f"echo {SMALL} | sudo sh -s",
    f"printf '%s' '{SMALL}' | tee /dev/null | /bin/zsh",
    "echo --confirm | xargs kiwoomcli domestic orders buy --code 005930 --qty 1 --order-type limit --price 1",
    f"echo '{SMALL}' > o.sh",
    f"cat > o.sh <<'EOF'\n{SMALL}\nEOF",
    "python3 - <<'PY'\nimport subprocess\nsubprocess.run(['kiwoomcli','domestic','orders','buy','--confirm'])\nPY",
    f"diff <({SMALL}) /dev/null",
])
def test_order_that_cannot_be_read_is_blocked(cmd):
    reasons = decide(cmd)
    assert reasons and "해석하지 못해" in reasons[0], reasons


def test_python_argument_list_in_a_script_file_is_blocked():
    body = 'subprocess.run(["kiwoomcli","domestic","orders","buy","--code","005930","--qty","9","--confirm"])'
    event = {"tool_name": "Write", "tool_input": {"file_path": "/tmp/o.py", "content": body}}
    assert "스크립트" in hook.decide(event, now=NOW)[0]


@pytest.mark.parametrize("cmd", [
    # 플러그인은 시장가의 --price 를 버리고 시장가로 낸다
    f"{PREVIEW} --qty 1000 --order-type market --price 1",
    f"{HEAD} --qty 1000 --order-type market --price 1 --confirm",
    f"{HEAD} --qty 1000 --order-type market --confirm # --price 100",
    f"{HEAD.replace(' buy ', ' credit-buy ')} --qty 1000 --order-type best-limit --price 1 --confirm",
])
def test_price_on_a_market_type_buy_is_not_trusted(cmd):
    [reason] = decide(cmd)
    assert "시장가류" in reason


def test_mcp_market_buy_with_price_and_repeated_option():
    def submit(options):
        return hook.decide({"tool_name": "mcp__kiwoom-exec__kiwoom_order_submit", "tool_input": {
            "command_path": "domestic orders buy", "options": options, "confirm": True}}, now=NOW)

    base = {"code": "005930", "qty": 1000, "price": 1}
    assert "시장가류" in submit({**base, "order_type": "market"})[0]
    assert "두 번" in submit({**base, "order_type": "market", "order-type": "limit"})[0]


@pytest.mark.parametrize("cmd", [
    f"# user's order\n{SMALL}",
    f"# 매도: don't wait\n{SELL}",
    f"{SMALL} 2>&1 | tee /tmp/order.log",
    f"{SMALL} > /tmp/order.json 2>/dev/null",
    SELL.replace(" --confirm", " --profile main --format json --confirm"),
    f"ID=0001234; {CANCEL.replace('0001234', '$ID')}",
    f"{PREVIEW} --qty 1 --order-type limit --price 70000 | jq '.ticket # id'",
    "for c in 005930 000660; do kiwoomcli domestic orders buy --code $c --qty 1 --order-type limit --price 1; done",
    "sed -n 1,40p docs/order-preview.md",
    "cp docs/order-preview.md /tmp/",
    "find . -name 'order-preview*'",
    "grep -rl order-preview . | xargs wc -l",
    "LC_ALL=C grep -rn order-preview .",
    "gh pr create --title x --body 'Fix order-preview parsing'",
])
def test_ordinary_commands_and_valid_orders_pass(cmd):
    assert decide(cmd) == []


def test_powershell_and_monitor_run_shell_commands_too():
    assert any("금액" in r for r in decide(f"{BIG} --confirm", "PowerShell"))
    assert any("금액" in r for r in decide(f"& 'C:\\kw\\kiwoomcli.exe' {BIG[10:]} `\n --con`firm", "PowerShell"))
    assert "해석하지 못해" in decide(f"1..9 | ForEach-Object {{ {SMALL} }}", "PowerShell")[0]
    assert "해석하지 못해" in decide(f"1..9 | % {{ {SMALL} }}", "PowerShell")[0]
    assert decide(SMALL, "PowerShell") == []
    # PostToolUse 가 Monitor 에는 돌지 않아 매수를 셀 수 없다. 매도는 막지 않는다
    assert "Monitor" in decide(SMALL, "Monitor")[0]
    assert decide(SELL, "Monitor") == []


def test_hooks_json_matches_every_shell_tool():
    hooks = json.loads((ROOT / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
    matched = {event: {t for group in groups for t in group["matcher"].split("|")} for event, groups in hooks.items()}
    assert parse.SHELL_TOOLS <= matched["PreToolUse"]
    for event in ("PostToolUse", "PostToolUseFailure"):
        assert parse.SHELL_TOOLS - {"Monitor"} <= matched[event], event   # Monitor 뒤에는 Post 훅이 돌지 않는다


def test_repeat_is_caught_when_only_the_spelling_differs():
    first = {"tool_name": "Bash", "tool_input": {"command": f"{PREVIEW} --qty 1 --price 70000"}}
    hook.record(first, now=NOW)
    [reason] = decide(f"{PREVIEW} --qty 1 --price 70000.0 --order-type limit")
    assert "반복" in reason


def test_prices_that_differ_after_six_digits_are_different_orders(home):
    (home / "config.toml").write_text("max_notional_krw = 10000000\n", encoding="utf-8")
    hook.record({"tool_name": "Bash", "tool_input": {"command": f"{PREVIEW} --qty 1 --price 1234000"}}, now=NOW)
    assert decide(f"{PREVIEW} --qty 1 --price 1234001") == []


def test_split_keeps_quoted_operators_and_drops_redirects():
    [a, b] = split("a ';' \"x|y\" 2>&1 >out {} | b '#c' d#e # f")
    assert (a.words, a.outputs) == (["a", ";", "x|y", "{}"], ["1", "out"])
    assert b.words == ["b", "#c", "d#e"]


ORDER = f"{BIG} --confirm"


@pytest.mark.parametrize("cmd", [
    f"line=x; echo ${{line%% #*}}; {ORDER}",
    f'echo "${{line%%"#"*}}"; {ORDER}',
    f"bash <<< '{ORDER}'",
    f"cat <<< '{ORDER}' | bash",
    f"cat <<EOF\n# result $({ORDER})\nEOF",
    f"cat <<EOF\n- a # `{ORDER}`\nEOF",
    f"echo $'don\\'t'; {ORDER} # it's",
    f"{{ echo {ORDER}; echo x; }} | bash",
    f"(echo '{ORDER}'; echo) 2>&1 | bash",
    f"for i in 1 2; do echo '{ORDER}'; done | sh",
    f"echo '{ORDER}' | (cd /tmp; bash)",
    f"echo hi \\\r\n{ORDER}",
    f"echo {'$(' * 600}{')' * 600}; {ORDER}",
])
def test_nothing_hides_an_order_that_bash_would_run(cmd):
    assert decide(cmd)


@pytest.mark.parametrize("cmd", [
    f"cat <<'EOF' > notes.md\n# result `{SMALL.replace(' --confirm', '')}`\nEOF",
    f"echo '{ORDER}'; ls | xargs wc -l",
    f"(echo '{ORDER}'; echo) | sort",
])
def test_order_text_that_is_not_run_passes(cmd):
    assert decide(cmd) == []


def _cpu(judge, text: str) -> float:
    start = time.process_time()
    judge(text)
    return time.process_time() - start


def _assert_linear(judge, build) -> None:
    """길이를 4배로 늘릴 때 CPU 시간의 비율을 본다(선형 4배, 제곱 16배). 벽시계 한도는 러너가 느리면 틀린다."""
    n = 1_000
    while _cpu(judge, build(n)) < 0.1:   # Windows 의 CPU 시계 눈금(약 16ms)보다 충분히 크게
        n *= 2
        assert n < 50_000_000, "잴 만큼 느려지지 않는다"
    ratios = []
    for _ in range(3):
        ratios.append(_cpu(judge, build(4 * n)) / max(_cpu(judge, build(n)), 0.016))
        if ratios[-1] < 8:
            return
    pytest.fail(f"길이 4배에 CPU 시간이 {min(ratios):.1f}배 — 선형이 아니다")


@pytest.mark.parametrize(("head", "unit", "tail"), [
    ("echo settings", "|echo a", ""),
    ("orders buy;", "for a;", ""),
    ("", "stop ", ""),
    ("", "claude plugin disable ", ""),
    ("", "kiwoom-o", ""),
    ("cat ~/.config/kiwoom-order-guard/config.toml; cd /a; cd /b; ", "rm a; ", ""),
    ('git commit -m "', "$(cat <<'EOF'\n", '"'),
    ("echo settings ", "a", ""),
    ("echo settings ", "a'b'", ""),
    ("cat > /tmp/a.md <<'EOF'\nsettings\n", "plain words in a long document\n", "EOF"),
], ids=["pipes", "loops", "stop", "plugin-off", "glob-name", "removes", "nested", "one-word", "quotes", "heredoc"])
def test_long_commands_are_judged_in_linear_time(head, unit, tail):
    _assert_linear(decide, lambda n: head + unit * n + tail)


def test_long_script_is_judged_in_linear_time():
    def judge(content: str) -> None:
        event = {"tool_name": "Write", "tool_input": {"file_path": "/tmp/a.py", "content": content}}
        assert hook.decide(event, now=NOW) == []
    _assert_linear(judge, lambda n: "orders buy\n" * n)
