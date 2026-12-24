"""릴리스 전 전체 재검토에서 나온 빈틈과 오탐."""

import json

import pytest

from kiwoom_order_guard import hook

O = "kiwoomcli domestic orders"
PYTHON = """python3 - <<'EOF'
import subprocess
cmd = ["kiwoomcli", "domestic", "orders", "buy", "--qty", "100"]
subprocess.run(cmd + ["--confirm"])
EOF"""
ARGS = "--code 005930 --qty 100 --order-type limit --price 70000"
SMALL = f"{O} buy --code 005930 --qty 1 --order-type limit --price 70000 --confirm"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(tmp_path / "guard"))
    return tmp_path / "guard"


def run(command: str, tool: str = "Bash", **event) -> list[str]:
    return hook.decide({"tool_name": tool, "tool_input": {"command": command}, **event})


@pytest.mark.parametrize("command", [
    f'CMD="{O} buy {ARGS}"; $CMD && $CMD --confirm',
    f'KW="{O}"; $KW buy {ARGS} --confirm',
    f'CMD=({O} buy {ARGS}); "${{CMD[@]}}" --confirm',
    f'order() {{ {O} "$@" --confirm; }}\norder buy {ARGS}',
    f"alias kb='{O} buy'; kb {ARGS} --confirm",
    PYTHON,
])
def test_an_order_whose_confirm_comes_later_is_blocked(command):
    assert run(command)


@pytest.mark.parametrize("command", [
    f"{O} buy {ARGS}",
    f"{O} buy --help",
    "grep -rn 'domestic orders' . ; mytool --confirm",
    "kiwoomcli domestic orders list && ls",
    "cat > NOTES.md <<'EOF'\n`orders buy` is a preview\n`--confirm` sends it\nEOF",
    SMALL,
])
def test_previews_help_and_unrelated_confirm_flags_pass(command):
    assert run(command) == []


@pytest.mark.parametrize("command", [
    """echo '{"disableAllHooks": true}' > .claude/settings.local.json""",
    """printf '{"disableAllHooks": true}' | tee .claude/settings.local.json""",
    """echo '{"enabledPlugins":{"kiwoom-order-guard@kiwoom-order-guard": false}}' > .claude/settings.local.json""",
    """cat > .claude/settings.local.json <<'EOF'\n{"disableAllHooks": true}\nEOF""",
])
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_switching_hooks_off_through_a_new_settings_file_is_blocked(command, tool):
    if tool == "PowerShell" and "<<" in command:
        pytest.skip("bash 문법")
    assert run(command, tool)


def test_mcp_write_that_switches_hooks_off_is_blocked():
    def write(content):
        return hook.decide({"tool_name": "mcp__fs__write_file",
                            "tool_input": {"path": "/work/.claude/settings.local.json", "content": content}})
    assert write('{"disableAllHooks": true}')
    assert write('{"model": "opus"}') == []


def test_mentioning_hook_settings_without_writing_them_passes():
    assert run("grep -n disableAllHooks .claude/settings.local.json > /tmp/found") == []
    assert run("git commit -m 'docs: disableAllHooks in settings.json'") == []


@pytest.mark.parametrize("command", [
    f"echo '0 9 * * 1-5 {SMALL}' | crontab -",
    f"crontab - <<'EOF'\n0 9 * * 1-5 {SMALL}\nEOF",
    f"at 09:00 <<'EOF'\n{SMALL}\nEOF",
])
def test_scheduled_orders_are_blocked_even_under_the_cap(command):
    assert run(command)


@pytest.mark.parametrize("command", ["kog stop", "docker stop web", "make stop", "pytest -k stop"])
def test_stop_as_an_argument_passes_inside_a_clone(command):
    assert run(command, cwd="/work/kiwoom-order-guard") == []


def test_the_emergency_stop_works_from_the_guard_folder_too(home):
    assert run("kog stop", cwd=str(home)) == []
    assert run("rm STOP", cwd=str(home))


def test_tee_into_a_script_counts_as_writing_it():
    assert run(f"echo '{SMALL}' | tee o.sh")
    assert run(f"tee -a o.sh <<'EOF'\n{SMALL}\nEOF")


def test_a_commit_message_from_a_quoted_heredoc_is_text():
    message = "docs: explain orders buy --confirm and kog resume"
    assert run(f"git commit -m \"$(cat <<'EOF'\n{message}\n\nmore\nEOF\n)\"") == []
    assert run(f"git commit -m \"$(cat <<'EOF'\nx\nEOF\n{O} buy {ARGS} --confirm\ncat <<'EOF'\nx\nEOF\n)\"")
    assert run(f"git commit -m \"$({O} buy {ARGS} --confirm)\"")


def test_orders_through_an_mcp_shell_tool_are_checked():
    def shell(command):
        return hook.decide({"tool_name": "mcp__shell__run", "tool_input": {"command": command}})
    assert shell(f"{O} buy {ARGS} --confirm")
    assert shell(["kiwoomcli", *f"domestic orders buy {ARGS} --confirm".split()])
    assert shell(SMALL) == []
    assert shell("ls -la") == []


def test_a_number_too_large_in_the_state_file_does_not_block_sells(home):
    from kiwoom_order_guard.state import State
    state_dir = home / "state"
    state_dir.mkdir(parents=True)
    now = 1_790_000_000.0
    day = State.load(state_dir, now).date
    (state_dir / "state.json").write_text(json.dumps({"date": day, "total": float("inf"), "by_code": {}, "recent": []}))
    sell = {"tool_name": "Bash", "tool_input": {"command": SMALL.replace(" buy ", " sell ")}}
    assert hook.decide(sell, now=now) == []
    assert hook.decide({"tool_name": "Bash", "tool_input": {"command": SMALL}}, now=now)
