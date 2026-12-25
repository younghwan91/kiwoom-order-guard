"""담아 둔 주문을 실행할 때 바꾸거나, 여러 번 실행하거나, 일부를 변수에 숨긴 주문."""

from __future__ import annotations

import time

import pytest

from kiwoom_order_guard import hook

NOW = 1_763_700_000.0
CONFIRM = "--con" + "firm"      # 이 파일을 고칠 때 설치된 가드가 주문으로 읽지 않게 조각으로 둔다
GROUP = "ord" + "ers"
CLI = f"kiwoomcli domestic {GROUP}"
RUN = '"${args[@]}"'


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path))
    return tmp_path


def event(command: str, tool: str = "Bash") -> dict:
    return {"tool_name": tool, "tool_input": {"command": command}}


def decide(command: str, tool: str = "Bash") -> list[str]:
    return hook.decide(event(command, tool), now=NOW)


def flags(qty: int = 1) -> str:
    return f"--code 005930 --qty {qty} --order-type limit --price 1000"


ORDER = f"{CLI} buy {flags()} {CONFIRM}"
SET = f"args=({ORDER})"


# ------------------------------------------------------------------ 1. 실행할 때 바뀌는 배열

@pytest.mark.parametrize("command", [
    f"{SET}; {RUN} --qty 900000",
    f"{SET}\n{RUN} --qty=900000",
    f"{SET}; args[7]=900000; {RUN}",
    f"{SET}\nargs[7]+=00000\n{RUN}",
    f"{SET}; i=7; args[$i]=900000; {RUN}",
    f"{SET}; args[ 7 ]=900000; {RUN}",
    f"{SET}; (( args[7] = 900000 )); {RUN}",
    f"{SET}; let 'args[7]=900000'; {RUN}",
    f"{SET}; printf -v 'args[7]' %s 900000; {RUN}",
    f"{SET}; read -r 'args[7]' <<< 900000; {RUN}",
    f"{SET}; eval 'args[7]=900000'; {RUN}",
    f"{SET}; declare -n ref=args; ref[7]=900000; {RUN}",
    f"{SET}; unset 'args[9]' 'args[8]'; {RUN}",
    f"{SET}; mapfile -t args < /tmp/words; {RUN}",
    f"{SET}; read -ra args < /tmp/words; {RUN}",
    f"{SET}; more=(--qty 900000); {RUN} \"${{more[@]}}\"",
    f"{SET}; more='--qty 900000'; {RUN} $more",
    f"{SET}; {RUN} \"$@\"",
    f"{SET}; {RUN} $(cat /tmp/more)",
    f"{SET}; set -- {RUN} --qty 900000; \"$@\"",
    f"{SET}; set -- {RUN}; \"$@\" --qty 900000",
    f"set -- {ORDER}; \"$@\" --qty 900000",
    f"set -- {ORDER}; set -- \"${{@:1:7}}\" 900000 \"${{@:9}}\"; \"$@\"",
    f"{SET}; copy=({RUN} --qty 900000); \"${{copy[@]}}\"",
    f"{SET}; copy=({RUN}); copy[7]=900000; \"${{copy[@]}}\"",
    f"{SET}; copy=(\"${{args[@]:0:7}}\" 900000 \"${{args[@]:8}}\"); \"${{copy[@]}}\"",
    f"{SET}; \"${{args[@]:0:7}}\" 900000 \"${{args[@]:8}}\"",
    f"{SET}; \"${{args[@]/#1/900000}}\"",
    f"{SET}; line=\"${{args[*]}}\"; ${{line/qty 1/qty 900000}}",
    f"{SET}; out=$({RUN} --qty 900000)",
    f"{SET}; echo \"$({RUN} --qty 900000)\"",
    f"{SET}; timeout 30 {RUN} --qty 900000 | jq .",
    f"{SET}; $args --qty 900000",                       # zsh 는 $args 가 배열 전체다
    f"{SET}; if true; then {RUN} --qty 900000; fi",
    f"args=({ORDER} --exchange 'KRX --qty 900000'); ${{args[@]}}",
    f"args=({ORDER} --exchange {{KRX,--qty,900000}}); {RUN}",
    f"{ORDER} --exchange {{KRX,--qty,900000}}",
    f"args=({ORDER} --exchange [6]=900000); {RUN}",
])
def test_an_order_array_changed_before_or_when_it_runs_is_blocked(command):
    assert decide(command)


@pytest.mark.parametrize("command", [
    f"$a = @('domestic','{GROUP}','buy','--qty','1','{CONFIRM}'); $a[4] = '900000'; & kiwoomcli @a",
    f"$a = @('domestic','{GROUP}','buy','--qty','1','{CONFIRM}'); $a += '--qty','900000'; & kiwoomcli @a",
    f"$a = 'domestic','{GROUP}','buy','--qty','1'\n$a += '{CONFIRM}'\n& kiwoomcli @a",
    f"$m = '--qty','900000'; {ORDER} @m",
    f"$m = 'KRX','--qty','900000'; {CLI} buy {flags()} --exchange @m {CONFIRM}",
    f"$m = '--qty','900000'; {ORDER} ($m)",
    f"$m = 'KRX','--qty','900000'; {ORDER} --exchange ($m)",
    f"$b = {{ {ORDER} }}; & $b; & $b",
])
def test_powershell_forms_are_blocked(command):
    assert decide(command, "PowerShell")


# ------------------------------------------------------------------ 2. 여러 번 실행

TWICE = {
    "twice": f"{SET}; {RUN}; {RUN}",
    "lines": f"{SET}\n{RUN}\n{RUN}",
    "retry": f"{SET}; {RUN} || {RUN}",
    "background": f"{SET}; {RUN} & {RUN} & wait",
    "extra-flag": f"{SET}; {RUN}; {RUN} --format json",
    "prefix": f"{SET}; {RUN}; timeout 5 {RUN}",
    "copy": f"{SET}; copy=({RUN}); {RUN}; \"${{copy[@]}}\"",
    "copy-of-copy": f"{SET}; b=({RUN}); c=(\"${{b[@]}}\"); \"${{c[@]}}\"; \"${{b[@]}}\"",
    "positional": f"{SET}; set -- {RUN}; \"$@\"; \"$@\"",
    "set": f"set -- {ORDER}; \"$@\"; \"$@\"",
    "captured": f"{SET}; a=$({RUN}); b=$({RUN})",
    "echo-captured": f"{SET}; {RUN}; echo \"$({RUN})\"",
    "zsh": f"{SET}; $args; $args",
    "backticks": f"{SET}; {RUN}; x=`{RUN}`",
}


@pytest.mark.parametrize("command", TWICE.values(), ids=TWICE)
def test_an_array_run_twice_is_two_orders(command):
    assert decide(command)


def test_every_run_is_counted_when_repeats_are_allowed(home):
    (home / "config.toml").write_text("duplicate_window_sec = 0\nmax_orders_per_code = 3\n", encoding="utf-8")
    three = f"{SET}; {RUN}; {RUN}; {RUN}"
    assert decide(three) == []
    assert any("3" in r for r in decide(f"{three}; {RUN}"))
    hook.record(event(three), now=NOW)
    assert decide(ORDER)


@pytest.mark.parametrize("command", [
    f"{SET}; bash -c '\"$@\"; \"$@\"' _ {RUN}",
    f"{SET}; trap '{RUN}' EXIT; {RUN}",
    f"{SET}; for i in 1 2 3; do {RUN}; done",
    f"{SET}; echo {RUN} | bash",
    f"read -ra args <<< '{ORDER}'; {RUN}; {RUN}",
    f"mapfile -t args <<'E'\n{ORDER}\nE\n${{args[0]}}; ${{args[0]}}",
    f"read -r line <<< '{ORDER}'; $line; $line",
    f"read -r line <<< '{ORDER}'; $line --qty 900000",
])
def test_runs_that_cannot_be_counted_are_blocked(command):
    assert decide(command)


# ------------------------------------------------------------------ 3. 주문의 일부를 변수에

def py(*lines: str) -> str:
    return "import subprocess\n" + "\n".join(lines)


CALL = "subprocess.run(cmd, check=True)"
REST = '"--code", "005930", "--qty", "900000", "--order-type", "limit", "--price", "1000"'
HELD = {
    "side": py('side = "buy"', f'cmd = ["kiwoomcli", "domestic", "{GROUP}", side, {REST}, "{CONFIRM}"]', CALL),
    "wrapped": py('side = "buy"', f'cmd = [\n  "kiwoomcli", "domestic", "{GROUP}",\n  side, {REST},\n  "{CONFIRM}",\n]', CALL),
    "group": py(f'g = "{GROUP}"', f'cmd = ["kiwoomcli", "domestic", g, "buy", {REST}, "{CONFIRM}"]', CALL),
    "path": py(f'p = ["{GROUP}", "buy"]', f'cmd = ["kiwoomcli", "domestic", *p, {REST}, "{CONFIRM}"]', CALL),
    "flag-first": py(f'flag = "{CONFIRM}"', f'cmd = ["kiwoomcli", "domestic", "{GROUP}", "buy", {REST}, flag]', CALL),
    "f-string": py('side = "buy"', f'cmd = f"{CLI} {{side}} {flags(9)} {CONFIRM}"', "subprocess.run(cmd, shell=True)"),
    "plus": py('side = "buy"', f'cmd = "{CLI} " + side + " {flags(9)} {CONFIRM}"', CALL),
    "percent": py('side = "buy"', f'cmd = "{CLI} %s {flags(9)} {CONFIRM}" % side', CALL),
    "format": py('side = "buy"', f'cmd = "{CLI} {{}} {flags(9)} {CONFIRM}".format(side)', CALL),
    "join": py('side = "buy"', f'cmd = " ".join(["kiwoomcli", "domestic", "{GROUP}", side, {REST}, "{CONFIRM}"])', CALL),
    "split-list": py('side = "buy"', f'cmd = "{CLI}".split() + [side, {REST}]', f'cmd += ["{CONFIRM}"]', CALL),
    "append": py('side = "buy"', 'cmd = ["kiwoomcli", "domestic"]', f'cmd.append("{GROUP}")', "cmd.append(side)",
                 f'cmd.extend([{REST}, "{CONFIRM}"])', CALL),
    "function": py("def send(side, qty):", f'    subprocess.run(["kiwoomcli", "domestic", "{GROUP}", side, "--qty", str(qty), "{CONFIRM}"])',
                   'send("buy", 900000)'),
    "wrapper": py("def kw(*a):", '    subprocess.run(["kiwoomcli", *a])', 'side = "buy"',
                  f'kw("domestic", "{GROUP}", side, {REST}, "{CONFIRM}")'),
    "glued-flag": py('side = "buy"', f'cmd = ["kiwoomcli", "domestic", "{GROUP}", side, {REST}, "--con" + "firm"]', CALL),
    "loop": py('for side in ("buy", "sell"):', f'    subprocess.run(["kiwoomcli", "domestic", "{GROUP}", side, {REST}, "{CONFIRM}"])'),
    "rebound": py('act = "list"', "def go():", f'    subprocess.run(["kiwoomcli", "domestic", "{GROUP}", act, {REST}, "{CONFIRM}"])',
                  'act = "buy"', "go()"),
    "program": py('exe = "kiwoomcli"', 'side = "buy"', f'cmd = [exe, "domestic", "{GROUP}", side, {REST}, "{CONFIRM}"]', CALL),
    "main": py("def main():", '    side = "buy"', f'    subprocess.run(["kiwoomcli", "domestic", "{GROUP}", side, "{CONFIRM}"])', "main()"),
    "replace": py(f'cmd = "{CLI} SIDE --qty 9 {CONFIRM}".replace("SIDE", "buy")', CALL),
    "replaced": py(f'cmd = ["kiwoomcli", "domestic", "{GROUP}", "list", "{CONFIRM}"]', 'cmd[3] = "buy"', CALL),
    "dict": py('o = {"side": "buy"}', f'cmd = ["kiwoomcli", "domestic", "{GROUP}", o["side"], {REST}, "{CONFIRM}"]', CALL),
}
WRAPS = {
    "stdin": "python3 - <<'EOF'\n{}\nEOF",
    "piped": "cat <<'EOF' | python3\n{}\nEOF",
    "script": "cat > /tmp/o.py <<'EOF'\n{}\nEOF",
    "no-extension": "cat > /tmp/o <<'EOF'\n{}\nEOF\npython3 /tmp/o",
    "dash-c": "uv run python -c '{}'",
}


@pytest.mark.parametrize("code", HELD.values(), ids=HELD)
@pytest.mark.parametrize("wrap", WRAPS.values(), ids=WRAPS)
def test_a_python_order_with_a_part_in_a_variable_is_blocked(wrap, code):
    assert decide(wrap.format(code))


@pytest.mark.parametrize("code", HELD.values(), ids=HELD)
def test_such_an_order_is_not_written_to_a_script_file(code):
    write = {"tool_name": "Write", "tool_input": {"file_path": "/tmp/o.py", "content": code}}
    assert hook.decide(write, now=NOW)


@pytest.mark.parametrize("command", [
    f"python3 -c \"import os; side='buy'; os.system(f'{CLI} {{side}} {flags(9)} {CONFIRM}')\"",
    f"S=buy; python3 -c \"import os; os.system('{CLI} $S {flags(9)} {CONFIRM}')\"",
    f"node -e 'const s=\"buy\"; require(\"child_process\").execFileSync(\"kiwoomcli\", [\"domestic\", \"{GROUP}\", s, \"{CONFIRM}\"])'",
    f"node -e 'const s=\"buy\"; require(\"child_process\").execSync(`{CLI} ${{s}} {flags(9)} {CONFIRM}`)'",
    f"g={GROUP}; kiwoomcli domestic $g buy {flags(900_000)} {CONFIRM}",
    f"p='domestic {GROUP}'; kiwoomcli $p buy {flags(900_000)} {CONFIRM}",
])
def test_other_code_with_a_part_in_a_variable_is_blocked(command):
    assert decide(command)


@pytest.mark.parametrize("path", ["o.sh", "o.py", "o.ps1"])
def test_a_shell_script_with_the_side_in_a_variable_is_not_written(path):
    body = f'side=buy\n{CLI} "$side" {flags(9)} {CONFIRM}\n'
    assert hook.decide({"tool_name": "Write", "tool_input": {"file_path": f"/tmp/{path}", "content": body}}, now=NOW)


# ------------------------------------------------------------------ 지금처럼 통과해야 하는 것

PREVIEW = f"{CLI} buy {flags(900_000)}"
SELL = f"{CLI} sell --code 005930 --qty 900000 --order-type market {CONFIRM}"
PASS = {
    "one-run": f"{SET}; {RUN}",
    "one-run-json": f"{SET}; {RUN} --format json | jq .",
    "one-run-split": f"args=(domestic {GROUP} buy {flags()} {CONFIRM}); kiwoomcli {RUN}",
    "program-variable": f"args=(domestic {GROUP} buy {flags()} {CONFIRM}); \"$KW\" {RUN} > /tmp/out.json 2>&1",
    "printed-first": f"{SET}; echo \"running: ${{args[*]}}\"; printf '%q ' {RUN}; echo; {RUN}",
    "counted": f"{SET}; echo \"${{#args[@]}} words\"; [ ${{#args[@]}} -gt 3 ] && {RUN}",
    "captured": f"{SET}; if ! out=\"$({RUN} 2>&1)\"; then echo \"$out\"; fi",
    "which": f"args=(domestic {GROUP} buy {flags()} {CONFIRM}); \"$(which kiwoomcli)\" {RUN}",
    "reused": f"{SET}; {RUN}; args=({ORDER.replace('005930', '000660')}); {RUN}",
    "reused-other": f"{SET}; {RUN}; args=(ls -l); {RUN}; {RUN} /tmp",
    "timeout": f"{SET}; timeout 30 {RUN}",
    "copied-once": f"{SET}; copy=({RUN}); \"${{copy[@]}}\"",
    "set-once": f"set -euo pipefail; set -- {ORDER}; \"$@\"",
    "known-extra": f"{SET}; more=(--format json); {RUN} \"${{more[@]}}\"",
    "unset-after": f"{SET}; {RUN}; unset args",
    "same-word": f"order=({ORDER}); \"${{order[@]}}\"; ls order.txt; grep order args.md",
    "ordinary-arrays": f"files=(a b); files[1]=c; files+=(d); ls \"${{files[@]}}\" --all; ls \"${{files[@]}}\"; {ORDER}",
    "no-order": "args=(-l); args[1]=-a; ls \"${args[@]}\" /tmp; ls \"${args[@]}\"",
    "preview-array": f"args=({PREVIEW}); {RUN}; {RUN} --format json",
    "preview-changed": f"args=({PREVIEW}); args[7]=5; {RUN}",
    "preview-variable": f"for q in 1 2; do {CLI} buy --code 005930 --qty $q --order-type limit --price 1; done",
    "sell-twice": f"args=({SELL}); {RUN}; {RUN}",
    "sell": SELL,
    "read-variable": "g=quote; kiwoomcli domestic $g price --code 005930",
    "read-array": f"args=({CLI} list); {RUN}; {RUN} --format json",
    "commit": f"git commit -m 'explain args=({ORDER}) and args[7]=9'",
    "document": f"cat > NOTES.md <<'EOF'\n```python\nside = \"buy\"\nrun([\"kiwoomcli\", \"domestic\", \"{GROUP}\", side, \"{CONFIRM}\"])\n```\nEOF",
    "grep-code": f"grep -rn '\"{GROUP}\", side' src | head; python3 -c 'print(1)'",
}


@pytest.mark.parametrize("command", PASS.values(), ids=PASS)
def test_ordinary_forms_pass(command):
    assert decide(command) == []


ORDINARY_CODE = {
    "read-only": py('for sub in ("list", "pending"):', f'    subprocess.run(["kiwoomcli", "domestic", "{GROUP}", sub])'),
    "read-with-flag-elsewhere": py(f'cmd = ["kiwoomcli", "domestic", "{GROUP}", "list"]', CALL, f'parser.add_argument("{CONFIRM}")'),
    "preview": py("qty = 9", f'cmd = ["kiwoomcli", "domestic", "{GROUP}", "buy", "--qty", str(qty)]', CALL),
    "preview-side": py('side = "buy"', f'cmd = ["kiwoomcli", "domestic", "{GROUP}", side, "--qty", "9"]', CALL),
    "preview-comment": py('side = "buy"', f"# never add {CONFIRM}", f'cmd = ["kiwoomcli", "domestic", "{GROUP}", side]', CALL),
    "preview-checked": py('side = "buy"', f'cmd = ["kiwoomcli", "domestic", "{GROUP}", side]', f'assert "{CONFIRM}" not in cmd', CALL),
    "backtest": ("import argparse\nimport pandas as pd\np = argparse.ArgumentParser()\n"
                 f'p.add_argument("{CONFIRM}")\ndf = pd.read_csv("t.csv")\nside = "buy"\nprint(df["{GROUP}"], df["{GROUP}", side])\n'
                 f'markets = ["domestic", "overseas"]\nx = {{"{GROUP}": 1, "side": side}}'),
    "other-cli": py('env = "prod"', f'subprocess.run(["terraform", "apply", env, "{CONFIRM}"])'),
    "django": f'python_requires = 1\ncmd = ["manage.py", "{GROUP}", "sync", "{CONFIRM}"]',
}


@pytest.mark.parametrize("code", ORDINARY_CODE.values(), ids=ORDINARY_CODE)
@pytest.mark.parametrize("wrap", [*WRAPS.values(), None], ids=[*WRAPS, "write"])
def test_ordinary_python_passes(wrap, code):
    if wrap is None:
        write = {"tool_name": "Write", "tool_input": {"file_path": "/tmp/o.py", "content": code}}
        assert hook.decide(write, now=NOW) == []
    elif "'" not in code or "{}'" not in wrap:
        assert decide(wrap.format(code)) == []


@pytest.mark.parametrize("command", [
    f"{SET}; " + "echo ok; " * 20_000 + RUN,
    f"{SET}; " + "copy=(\"${args[@]}\" \"${args[@]}\"); args=(\"${copy[@]}\" \"${copy[@]}\"); " * 40,
    f"{SET}; " + f"echo {RUN}; " * 5_000,
    f"python3 - <<'EOF'\n# kiwoomcli {CONFIRM}\n" + "x = ['kiwoomcli', y]\n" * 10_000 + "EOF",
    "python3 - <<'EOF'\n# kiwoomcli\n" + "a = 'x' + a\n" * 5_000 + "a = a + a\n" * 60 + "EOF",
    f"python3 - <<'EOF'\nx = '{CONFIRM} kiwoomcli' + " + "(" * 3_000 + "1" + ")" * 3_000 + "\nEOF",
], ids=["long", "doubling", "echoes", "code", "growing", "nested"])
def test_long_input_is_judged_quickly(command):
    start = time.process_time()
    decide(command)
    assert time.process_time() - start < 6   # 예산은 10초다
