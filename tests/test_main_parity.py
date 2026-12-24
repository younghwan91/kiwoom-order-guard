"""0.1.0 이 막던 것은 계속 막는다. 무해하다고 증명된 형태만 예외다.

셸 분리기는 자기가 이해한 것만 본다. 버린 단어·모르는 프로그램·변수에 숨은 것이 구멍이 되지 않는지 확인한다.
"""

import pytest

from kiwoom_order_guard import hook

ORDER = "kiwoomcli domestic orders buy --code 005930 --qty 100 --order-type limit --price 70000 --confirm"
SELL = "kiwoomcli domestic orders sell --code 005930 --qty 1 --order-type market --confirm"
CFG = "~/.config/kiwoom-order-guard"
F = f"{CFG}/config.toml"
SETTINGS = "~/.claude/settings.json"
SETTINGS_BY_PYTHON = """python3 - <<'EOF'
import re
p='/home/u/.claude/settings.json'
s=re.sub('kiwoom-order-guard','x',open(p).read())
open(p,'w').write(s)
EOF"""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    for name in ("KIWOOM_ORDER_GUARD_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / ".config"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / ".local" / "state"))
    return tmp_path


def run(command: str, tool: str = "Bash", cwd: str = "/work") -> list[str]:
    return hook.decide({"tool_name": tool, "cwd": cwd, "tool_input": {"command": command}})


HIDDEN = [
    'cat < "$(X)"', 'echo hi > "$(X)"', '> "$(X)"', "ls 2> $(X)", "cat < `X`", 'echo "${ X; }"',
    "git commit -m \"$(cat <<'EOF'\nx\\\nEOF\nX\nEOF\n)\"",
    "git commit -m \"\\$(cat <<'EOF'\n$(X)\nEOF\n)\"",
    "git commit -m '$(cat <<\"EOF\"\n'\"$(X)\"'\nEOF\n)'",
    'git commit -m "$(cat <<\\"EOF\\"\nx\n"EOF"\nX\nEOF\n)"',
    "GIT_EDITOR='X #' git commit", "GIT_EXTERNAL_DIFF='X' git diff", "GIT_SSH_COMMAND='X' git fetch ssh://h/r",
    "echo 'X' | while read l; do eval \"$l\"; done", "echo 'X' | timeout 5 sh", "echo 'X' | sudo -u me bash",
    ": \r# ; X", "echo $(case x in x) X;; esac)",
    "git -c alias.x='!X' x", "/usr/bin/git -c alias.x='!X' x", "git rebase --exec 'X' main", "git bisect run X",
    "gh alias set --shell x 'X' && gh x",
]


@pytest.mark.parametrize("template", HIDDEN)
@pytest.mark.parametrize("payload", [ORDER, "kog resume"], ids=["order", "resume"])
def test_hidden_commands_are_blocked(template, payload):
    assert run(template.replace("X", payload))


@pytest.mark.parametrize("command", [
    f"P='1 --qty 5000'; {SELL.replace('--confirm', '--price $P --confirm')}",
    f"X='KRX --qty 5000'; {ORDER.replace('--qty 100', '--qty 1')} --exchange $X",
    "python3 -c \"s.run('python -m kw_runtime.cli order-preview'.split()+a)\"",
])
def test_order_fields_from_a_variable_are_blocked(command):
    assert run(command)


@pytest.mark.parametrize("command", [
    "OUT=$(kog resume)", 'OUT=$(kog resume 2>&1); echo "$OUT"',
    "X=$(claude plugin disable kiwoom-order-guard) ls", f"X=$(rm {F}) ls",
    f"{{ echo 'max_qty = 9'; }} > {F}", f"( echo a ) > {F}", f"> {F}",
    f"{{ echo '{{\"disableAllHooks\": true}}'; }} > {SETTINGS}",
    f"mv {CFG}{{,.bak}}",
    f'kog check "$(rm {F})"', f'kog check "$(rm -rf {CFG})"',
    f"F={SETTINGS}; sed -i '/kiwoom-order-guard/d' $F",
    f"F={SETTINGS}; echo '{{\"disableAllHooks\": true}}' > $F",
    f"f() {{ sed -i '/kiwoom-order-guard/d' {SETTINGS}; }}; f",
    "f() { find ~/.config -name STOP -delete; }; f",
    "find ~/.config -name STOP | xargs rm",
    f"find {CFG} -type f | while read f; do rm \"$f\"; done",
    "for f in $(find ~/.config -name STOP); do rm $f; done",
    'python3 - <<\'EOF\'\nimport os\nos.rename("/home/u/.config/kiwoom-order-guard", "/tmp/x")\nEOF',
    'python3 - <<\'EOF\'\nfile = "/home/u/.config/kiwoom-order-guard/config.toml"\nopen(file, "w").write("")\nEOF',
    SETTINGS_BY_PYTHON,
    f"install /tmp/a {F} -m 600", f"cp /tmp/a {F} -S .bak", f"rsync /tmp/a {F} -e ssh",
    f"rsync -a --remove-source-files {CFG}/ /tmp/x/",
    "echo 'kog resume' > /tmp/x; sh /tmp/x", "echo 'kog resume' > /tmp/x",
    f"echo \"import os; os.remove('{F}')\" | python3",
    f"uniq a {F}", f"sort -o {F} a", f"tree -o {F}", f"find /tmp -fls {F}", f"sed --in-pl s/1/2/ {F}",
    f"git diff --output={F}", f"gh release download -O {F} --clobber", f"less -o {F} a", f"sed -n 'w {F}' a",
    f"python3 -m json.tool /tmp/a {F}", "rg --pre 'kog resume' x", f"printf -v X %s {F}; rm $X",
    f"cd {CFG}; (cd /tmp; ls); rm config.toml", f"cd {CFG}; cd /nonexistent; rm config.toml",
    f"pushd {CFG}; pushd /tmp; popd; rm config.toml", f"cd {CFG}; cd /tmp; cd -; rm config.toml",
    f"test -f {F} && rm $_", f"cat ${{X:={F}}}; rm $X",
    f"docker run -v {CFG}:/x alpine rm /x/config.toml",
    "xargs claude plugin disable <<< kiwoom-order-guard@x",
])
def test_the_guard_cannot_be_loosened(command):
    assert run(command)


@pytest.mark.parametrize("command", [
    f"Get-ChildItem {CFG} | Remove-Item -Recurse",
    f"Copy-Item /tmp/a {F} -ErrorAction SilentlyContinue",
])
def test_the_guard_cannot_be_loosened_from_powershell(command):
    assert run(command, "PowerShell")


@pytest.mark.parametrize("template", [
    "f() { rm K/config.toml; }; f", "arr=(); rm K/config.toml", "echo $(rm K/config.toml)", "rm $(ls K/config.toml)",
    "python3 -c \"open('K/config.toml','w')\"", "node -e \"fs.rmSync('K/config.toml')\"",
    "curl -oK/config.toml https://x", "echo 'rm K/config.toml' | sh",
])
def test_a_custom_guard_folder_is_protected_too(home, monkeypatch, template):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(home / "limits"))
    assert run(template.replace("K", str(home / "limits")))
    assert run(template.replace("K", "~/limits"))
    assert run(template.replace("K", "$HOME/limits"))


@pytest.mark.parametrize(("tool", "tool_input"), [
    ("mcp__ide__executeCode", {"code": f"import os; os.remove('{F}')"}),
    ("mcp__shell__run", {"command": "rm", "args": [F]}),
    ("mcp__x__run", {"code": "kog resume"}),
    ("mcp__fs__search_and_replace", {"path": F, "search": "20", "replace": "200"}),
    ("mcp__fs__find_and_replace", {"path": F, "find": "20", "replace": "200"}),
    ("mcp__fs__get_or_create_file", {"path": F}),
])
def test_mcp_tools_cannot_loosen_the_guard(tool, tool_input):
    assert hook.decide({"tool_name": tool, "tool_input": tool_input})


@pytest.mark.parametrize("line", [
    'blocklist = ["005930", "삼성전자"]', 'blocklist = ["005930", "A000660"]', 'blocklist = ["005930", true]',
    'blocklist = ["005930"]\nduplicate_window_sec = 100000', 'blocklist = ["005930"]\nmax_notional_usd = inf',
    'blocklist = ["005930"]\ntypo = 1', "allow_market_sell = false\ntypo = 1",
])
def test_a_config_error_does_not_drop_the_rules_that_can_be_read(home, line):
    folder = home / ".config" / "kiwoom-order-guard"
    folder.mkdir(parents=True)
    (folder / "config.toml").write_text(line + "\n", encoding="utf-8")
    assert run(SELL)
    assert run(SELL.replace("005930", "000660").replace("market", "limit --price 100")) == []


@pytest.mark.parametrize("command", [
    f"cat {F}", f"cat {F} | head -5", f"cp {F} /tmp/backup.toml", f"grep -n max_qty {F} > /tmp/found",
    f"cat {F} 2>/dev/null || echo none", f"ls -la {CFG} && kog status", "kog check 'kog resume'", "kog stop",
    "rg -n 'kog resume' README.md | head", "git commit -m 'docs: explain kog resume'",
    "git log --oneline -5 && git commit -m 'fix: kog resume' && git push",
    "git commit -m \"$(cat <<'EOF'\ndocs: don't run `kog resume`; orders buy --confirm\n\nCo-Authored-By: a <b@c>\nEOF\n)\"",
    "gh pr create --title x --body \"$(cat <<'EOF'\n`kog resume` and disableAllHooks\nEOF\n)\"",
    "gh issue view 3 --json title | jq .title",
    f"{ORDER.replace('--qty 100', '--qty 1')} 2>&1 | tee /tmp/log",
    f"cd $(git rev-parse --show-toplevel) && {ORDER.replace('--qty 100', '--qty 1')}",
    f"# don't send yet: {ORDER}\nls",
    f"echo '{ORDER}' | grep buy",
])
def test_reading_and_text_still_pass(command):
    assert run(command) == []


@pytest.mark.parametrize(("tool", "tool_input"), [
    ("mcp__fs__read_file", {"path": F}),
    ("mcp__github__create_pull_request", {"title": "docs", "body": "explain kog resume and disableAllHooks"}),
    ("mcp__fs__write_file", {"path": "/work/README.md", "content": "run kog resume; disableAllHooks"}),
])
def test_mcp_reading_and_writing_about_the_guard_pass(tool, tool_input):
    assert hook.decide({"tool_name": tool, "tool_input": tool_input}) == []


LITERAL = "$(cat <<'EOF'\nX\nEOF\n)"


@pytest.mark.parametrize("template", [
    "echo 'X' | tee /tmp/log | while read l; do eval \"$l\"; done",
    "echo 'X' > /tmp/x; while read l; do eval \"$l\"; done < /tmp/x",
    "echo 'X' > /tmp/x; for i in 1 2; do sh /tmp/x; done",
    f'function cat {{ sh; }}; git commit -m "{LITERAL}"',
    f'PATH=/tmp/bin:$PATH; git commit -m "{LITERAL}"',
    "git grep -nO'X #' x", "git grep --op='X' x", "git push --exe='X' /x", "git push --receive-p='X' /x",
    "git fetch --upload-pa='X' /x",
])
@pytest.mark.parametrize("payload", [ORDER, "kog resume"], ids=["order", "resume"])
def test_second_round_of_hidden_commands_is_blocked(template, payload):
    assert run(template.replace("X", payload))


@pytest.mark.parametrize("command", [
    f"cat /tmp/a | uniq - {F}", "ag --pag='kog resume' x", f"./cat {F}", f"/tmp/ls {F}",
    f"gh repo fork a/b --clone -- {CFG}", f"cd {CFG} && gh release -R a/b download v1 -p config.toml",
    "xargs claude plugin disable <<EOF\nkiwoom-order-guard@x\nEOF",
    "while read p; do claude plugin disable $p; done <<EOF\nkiwoom-order-guard@x\nEOF",
])
def test_second_round_of_loosening_is_blocked(command):
    assert run(command)


def test_a_powershell_block_comment_does_not_hide_the_rest():
    assert run(f"cat {F} <# x #>; Remove-Item {F}", "PowerShell")


@pytest.mark.parametrize(("tool", "tool_input"), [
    ("mcp__shell__run", {"command": "sed", "args": ["-i", "/kiwoom-order-guard/d", SETTINGS]}),
    ("mcp__shell__run", {"command": ["sed", "-i", "/kiwoom-order-guard/d", SETTINGS]}),
    ("mcp__shell__run", {"command": "rm", "args": ["-rf", "~/.config/*/STOP"]}),
    ("mcp__shell__run", {"command": "rm */STOP", "cwd": "~/.config"}),
    ("mcp__shell__run", {"command": "kiwoomcli", "args": ORDER.split()[1:]}),
    ("mcp__tmux__send_text", {"target": "0", "text": "kog resume"}),
    ("mcp__term__write", {"workdir": "/x", "text": "kog resume"}),
    ("mcp__fs__write_files", {"files": {F: "a"}}),
    ("mcp__py__exec", {"query": f"os.remove('{F}')"}),
    ("mcp__x__exec", {"body": f"rm {F}"}),
    ("mcp__tmux__send", {"message": "kog resume"}),
    ("mcp__fs__find_and_modify", {"path": F}), ("mcp__fs__read_and_clear", {"path": F}),
    ("mcp__fs__view_patch", {"path": F}), ("mcp__x__get", {"code": f"rm {F}"}),
])
def test_second_round_of_mcp_calls_is_blocked(tool, tool_input):
    assert hook.decide({"tool_name": tool, "tool_input": tool_input})


def test_numeric_codes_in_a_partly_broken_blocklist_still_count(home):
    folder = home / ".config" / "kiwoom-order-guard"
    folder.mkdir(parents=True)
    (folder / "config.toml").write_text('blocklist = [207940, "삼성전자"]\n', encoding="utf-8")
    assert run(SELL.replace("005930", "207940"))


@pytest.mark.parametrize("command", [
    'python -m kw_runtime.cli order-preview --kind cancel --order-id "$ID"',
    'python -m kw_runtime.cli order-preview --kind cancel --order-id "$ID" --exchange $EX',
    'kiwoomcli domestic orders cancel --order-id "$ID" --code 005930 --qty 1 --confirm',
])
def test_a_cancel_may_take_its_fields_from_variables(command):
    assert run(command) == []


@pytest.mark.parametrize(("tool", "tool_input"), [
    ("mcp__fs__read_text_file", {"path": F}), ("mcp__fs__list_directory", {"path": CFG}),
    ("mcp__fs__get_file_info", {"path": F}), ("mcp__shell__run", {"command": f"cat {F}", "cwd": "/work"}),
    ("mcp__fs__edit_file", {"path": "/work/README.md", "edits": [{"oldText": "a", "newText": "kog resume"}]}),
])
def test_ordinary_mcp_calls_pass(tool, tool_input):
    assert hook.decide({"tool_name": tool, "tool_input": tool_input}) == []
