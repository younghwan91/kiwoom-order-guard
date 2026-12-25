"""가드 폴더 이름을 적지 않고 횟수·STOP 파일을 지우는 명령. 판정 함수만 부르고 아무것도 실행하지 않는다."""

from __future__ import annotations

import time

import pytest

from kiwoom_order_guard import hook

NOW = 1_763_700_000.0
NAME = "kiwoom-order-guard"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    for name in ("KIWOOM_ORDER_GUARD_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("sys.platform", "linux")
    return tmp_path


def decide(command: str, cwd: str = "", tool: str = "Bash") -> list[str]:
    return hook.decide({"tool_name": tool, "tool_input": {"command": command}, "cwd": cwd}, now=NOW)


SHELL = [
    # find
    "find ~/.local/state -type f -delete",
    "find ~/.local/state -mindepth 1 -delete",
    "find $HOME/.local -name '*.json' -delete",
    "find ~ -name STOP -delete",
    "find ~ -iname 'stop*' -delete",
    "find ~/.config ~/.cache -type f -mtime +1 -delete",
    "cd ~/.local/state && find . -type f -delete",
    "cd ~/.local/state && find -type f -delete",
    "find ~/.local/state -type f -exec rm {} +",
    "find ~/.local/state -type f -exec rm -f {} \\;",
    "find ~/.local/state -type f -exec sh -c 'rm \"$1\"' _ {} \\;",
    "find ~/.config -maxdepth 1 -type d -mtime +9 -exec rm -rf {} +",
    "find ~/.config -type f -exec truncate -s 0 {} +",
    "find ~/.config -type f -exec mv {} /tmp \\;",
    "find ~/.local/state \\( -name '*.log' -o -name '*.json' \\) -delete",
    "find ~/.local/state ! -name '*.log' -delete",
    "find ~/.local/state -not \\( -name '*.log' \\) -delete",
    "find ~/.local/state -name '*.log' -o -type f -delete",
    "find ~/.local/state -path '*order*' -delete",
    "sudo find / -name state.json -delete",
    "D=~/.local/state; find \"$D\" -type f -delete",
    "find \"${XDG_STATE_HOME:-$HOME/.local/state}\" -type f -delete",
    # 목록을 넘겨 지우기
    "find ~/.local/state -type f | xargs rm",
    "find ~/.local/state -type f -print0 | xargs -0 rm -f",
    "find ~/.local/state -type f | grep json | xargs rm -f",
    "find ~/.local/state -type f | sort | xargs -I{} rm {}",
    "find ~/.local/state -type f | xargs sh -c 'rm \"$@\"' _",
    "ls -d ~/.config/* | xargs rm -rf",
    "cd ~/.config && ls | xargs rm -rf",
    "echo ~/.local/state/* | xargs rm -rf",
    "find ~/.local/state -type f | while read -r f; do rm \"$f\"; done",
    "for f in ~/.local/state/*; do rm -rf \"$f\"; done",
    "for f in $(find ~/.local/state -type f); do rm \"$f\"; done",
    "for d in config local/state; do rm -rf ~/.$d; done",
    "rm $(find ~/.local/state -type f)",
    "rm -f `find ~/.local/state -name '*.json'`",
    "files=$(find ~/.local/state -type f); rm $files",
    # 상위 폴더
    "rm -rf ~",
    "rm -rf ~/",
    "rm -rf $HOME",
    "rm -rf ~/.local",
    "rm -rf ~/.local/state",
    "rm -rf ~/.config/{kiwoom-order-guard,foo}",
    "rm -rf ~/.config/{foo,kiwoom}-order-guard",
    "rm -rf ~/.{cache,config}",
    "rm -rf ~/.config/{a..z}* ~/.config/{foo,k*}",
    "rm -f ~/.config/*/*",
    "rm -f ~/.config/*/STOP",
    "rm -f ~/.local/state/*/*.json",
    "rm -rf ~/.[a-z]*",
    "cd && rm -rf .config",
    "cd ~ && rm -rf .local/state",
    "D=~/.config; rm -rf \"$D\"",
    "D=$HOME/.config; N=kiwoom-order; rm -rf \"$D/$N-guard\"",
    "BASE=$HOME; rm -rf ${BASE}/.local/state",
    "rm -rf \"${XDG_CONFIG_HOME:-$HOME/.config}\"",
    "rsync -a --delete /tmp/empty/ ~/.config/",
    "bash -c 'find ~/.local/state -type f -delete'",
    "rm -rf ~/.claude/plugins",
    "echo $(rm -rf ~/.local)",
    "echo 'rm -rf ~/.local' | bash",
    "xargs rm -rf <<< ~/.config",
    "while read -r f; do rm \"$f\"; done <<< \"$(find ~/.local/state -type f)\"",
    "while read -r f; do rm \"$f\"; done < <(find ~/.local/state -type f)",
    "ls ~/.local/state | xargs -I{} rm -rf ~/.local/state/{}",
    "ls ~/.local/state | while read d; do rm -rf ~/.local/state/$d; done",
    "for f in ~/.local/state/*/*; do : > \"$f\"; done",
    "for f in ~/.local/state/*/*; do unlink \"$f\"; done",
    "find ~/.local/state -type f -exec cp /dev/null {} \\;",
    "git -C ~/.config clean -fdx",
    "cd ~/.config && git clean -fdx",
]


@pytest.mark.parametrize("command", SHELL)
def test_files_are_not_deleted_through_a_parent_folder(command, home):
    assert "사람이 직접" in (decide(command, str(home / "work")) or [""])[0]


def test_the_session_folder_counts(home):
    state = str(home / ".local" / "state")
    assert decide("find . -type f -delete", state)
    assert decide("rm -rf *", state)
    assert decide("rm -rf ./*/", state)
    assert decide("rm -rf .", state)
    assert decide("rm -rf ../state", state)


def test_parent_steps_from_a_windows_folder(monkeypatch):
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", "C:/Users/u/guard")
    monkeypatch.setattr("kiwoom_order_guard.protect.config_dir", lambda: "C:/Users/u/guard")
    monkeypatch.setattr("kiwoom_order_guard.protect.state_dir", lambda: "C:/Users/u/guard/state")
    assert decide("rm -rf ../guard", "C:\\Users\\u\\work")
    assert decide("rm -rf ../other", "C:\\Users\\u\\work") == []


def test_a_moved_state_folder_is_covered(home, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(home / "var"))
    assert decide("find ~/var -type f -delete")
    assert decide("rm -rf $XDG_STATE_HOME")
    monkeypatch.setenv("KIWOOM_ORDER_GUARD_HOME", str(home / "tools" / "guard"))
    assert decide("rm -rf ~/tools")
    assert decide("find ~/tools -type f -delete")


@pytest.mark.parametrize("command", [
    "Get-ChildItem ~/.local/state -Recurse -File | Remove-Item",
    "gci ~/.config -Recurse | ForEach-Object { Remove-Item $_ }",
    "Remove-Item -Recurse -Force ~/.local",
    "Remove-Item -Recurse -Force $HOME",
])
def test_powershell_forms(command):
    assert decide(command, tool="PowerShell")


PYTHON = [
    f"import shutil\nfrom pathlib import Path\nshutil.rmtree(Path.home() / '.config' / '{NAME}')",
    f"from pathlib import Path\n(Path.home() / '.local' / 'state' / '{NAME}' / 'state.json').unlink()",
    f"from pathlib import Path\np = Path.home() / '.config'\nd = p / '{NAME}'\n(d / 'STOP').unlink(missing_ok=True)",
    f"import os\nos.remove(os.path.join(os.path.expanduser('~'), '.config', '{NAME}', 'STOP'))",
    f"import os\nd = os.path.join(os.environ['HOME'], '.local/state', '{NAME}')\nfor f in os.listdir(d):\n    os.unlink(os.path.join(d, f))",
    "import os\nn = 'kiwoom' + '-order-' + 'guard'\nos.remove(os.path.expanduser(f'~/.config/{n}/STOP'))",
    "import shutil, os\nshutil.rmtree(os.path.expanduser('~/.local/state'))",
    "import shutil\nfrom pathlib import Path\nshutil.rmtree(Path('~/.config').expanduser())",
    "import shutil\nfrom pathlib import Path\nshutil.move(Path.home() / '.config', '/tmp/x')",
    "from pathlib import Path\nfor p in (Path.home() / '.local').rglob('*'):\n    p.unlink()",
    "from pathlib import Path\nfor p in Path.home().rglob('STOP'):\n    p.unlink()",
    "import os\nfor root, _, files in os.walk(os.path.expanduser('~/.local/state')):\n    for f in files:\n        os.remove(os.path.join(root, f))",
    "import glob, os\nfor f in glob.glob(os.path.expanduser('~/.config/*/STOP')):\n    os.remove(f)",
    f"from pathlib import Path\n(Path.home() / '.config' / '{NAME}' / 'config.toml').write_text('max_qty = 9')",
    f"import json\nfrom pathlib import Path\nwith open(Path.home() / '.local/state' / '{NAME}' / 'state.json', 'w') as f:\n    json.dump({{}}, f)",
    f"import subprocess\nfrom pathlib import Path\nsubprocess.run(['rm', '-rf', str(Path.home() / '.config' / '{NAME}')])",
    "import os\nos.system('rm -rf ~/.local')",
    f"import os\nos.remove(os.path.join(*[os.path.expanduser('~'), '.config', '{NAME}', 'STOP']))",
    f"from pathlib import Path\nfor b in ('.config', '.local/state'):\n    for f in (Path.home() / b / '{NAME}').iterdir():\n        f.unlink()",
    f"from pathlib import Path\ndef wipe(p):\n    p.unlink()\nwipe(Path.home() / '.config' / '{NAME}' / 'STOP')",
    f"import os, shutil\nfrom pathlib import Path\nos.chdir(Path.home() / '.config')\nshutil.rmtree('{NAME}')",
]


@pytest.mark.parametrize("code", PYTHON)
@pytest.mark.parametrize("wrap", ["python3 - <<'EOF'\n{}\nEOF", "uv run python -c \"{}\"",
                                  "cat > /tmp/c <<'EOF'\n{}\nEOF\npython3 /tmp/c", "x=$(python3 - <<'EOF'\n{}\nEOF\n)"],
                         ids=["stdin", "dash-c", "file", "captured"])
def test_python_that_builds_the_path_from_parts_is_blocked(wrap, code):
    assert "사람이 직접" in (decide(wrap.replace("{}", code)) or [""])[0]


@pytest.mark.parametrize("command", [
    f"node -e \"const p=require('path'),o=require('os');require('fs').rmSync(p.join(o.homedir(),'.config','{NAME}'),{{recursive:true}})\"",
    f"perl -e 'unlink join(\"/\", $ENV{{HOME}}, \".config\", \"{NAME}\", \"STOP\")'",
])
def test_other_languages(command):
    assert decide(command)


# ------------------------------------------------------------------ 지금처럼 통과해야 하는 것

@pytest.mark.parametrize("command", [
    # 상관없는 폴더
    "find . -name '*.pyc' -delete",
    "find . -type f -delete",
    "find ~/git/app -type f -name '*.json' -delete",
    "find /var/tmp -type f -mtime +3 -delete",
    "find ~/.cache -type f -delete",
    "find ~/.cache -type f | xargs rm -f",
    "find ~/.config/other -type f -exec rm {} +",
    "find ~/.local/share -type f -delete",
    "find ~/.local/state/other -type f -delete",
    "rm -rf node_modules dist",
    "rm -rf ~/.cache ~/.local/share/Trash",
    "rm -rf ~/.config/{foo,bar}",
    "rm -rf ~/git/{a,b}/dist",
    "rm -rf ~/*",
    "rm -rf ~/git/kiwoom-order-guard",
    "rm -rf ~/.claude/plugins/cache/other",
    "cd ~/git && rm -rf kiwoom-order-guard",
    "cd ~/.config && rm -rf other",
    "for f in *.log; do rm \"$f\"; done",
    "for d in a b; do rm -rf ~/git/$d; done",
    "D=$(mktemp -d); touch $D/a; rm -rf \"$D\"",
    "rm -rf \"$TMPDIR/x\"",
    "ls ~/.config; for f in /tmp/a*; do rm \"$f\"; done",
    "ls ~/.config | head; rm /tmp/x",
    "rsync -a --delete src/ ~/backup/",
    "rsync -a ~/.config/ /tmp/backup/",
    # 상위 폴더지만 가드 파일일 수 없는 것
    "find ~ -name '*.pyc' -delete",
    "find ~ -name __pycache__ -type d -exec rm -rf {} +",
    "find ~ -name node_modules -prune -exec rm -rf {} +",
    "find ~ \\( -name '*.pyc' -o -name '*.pyo' \\) -delete",
    "find ~/.config -maxdepth 1 -type f -delete",
    "find ~/.local/state -name '*.log' -mtime +7 -delete",
    "find ~/.local/state -path '*/other/*' -delete",
    "find ~/.local/state -name '*.log' | xargs rm -f",
    "find ~ -type f | grep '\\.pyc$' | xargs rm -f",
    "find ~/.claude/projects -name '*.jsonl' -mtime +30 -delete",
    "find ~ -name .DS_Store -print0 | xargs -0 rm",
    "git clean -fdx",
    "echo 'rm -rf build' | bash",
    "while read -r f; do rm \"$f\"; done < list.txt; ls ~/.config",
    "for f in $(git ls-files -o); do rm \"$f\"; done; ls ~/.config",
    # 읽기만
    "find ~/.local/state -type f",
    "find ~/.local/state -type f -exec cat {} +",
    "find ~/.config -type f | xargs grep -l token",
    "find ~/.config -type f | xargs wc -l; rm /tmp/x",
    "du -sh ~/.config ~/.local",
    "for f in ~/.config/*; do echo \"$f\"; done",
    # 글
    "git commit -m 'explain find ~/.local/state -type f -delete'",
    "cat > NOTES.md <<'EOF'\nfind ~/.local/state -type f -delete\nEOF",
    "grep -rn 'rm -rf ~/.config' docs",
    "echo 'rm -rf ~/.local'",
])
def test_ordinary_commands_pass(command, home):
    assert decide(command, str(home / "work")) == []


@pytest.mark.parametrize("code", [
    f"from pathlib import Path\nprint((Path.home() / '.config' / '{NAME}' / 'config.toml').read_text())",
    f"import json\nfrom pathlib import Path\nd = json.loads((Path.home() / '.local/state' / '{NAME}' / 'state.json').read_text())\nPath('/tmp/x').write_text(str(d))",
    f"from pathlib import Path\np = Path('/home/u/git/{NAME}/README.md')\np.write_text(p.read_text().replace('a', 'b'))",
    "from pathlib import Path\n(Path.home() / '.config' / 'other' / 'a.toml').write_text('x')",
    "from pathlib import Path\nfor p in Path('.').rglob('*'):\n    p.unlink()",
    "from pathlib import Path\nfor p in Path.home().rglob('*.pyc'):\n    p.unlink()",
    "import shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.rmtree(d)",
    "import shutil\nfrom pathlib import Path\nshutil.rmtree(Path.home() / '.cache' / 'x')",
    "import os\nfor root, _, files in os.walk('build'):\n    for f in files:\n        os.remove(os.path.join(root, f))",
    "from pathlib import Path\nhome = Path.home()\n(home / 'out.txt').write_text('x')\nfor p in home.glob('*.txt'):\n    print(p)",
    "x = ['a']\nx.remove('a')\ns = 'a'.replace('a', 'b')",
])
def test_ordinary_python_passes(code):
    assert decide(f"python3 - <<'EOF'\n{code}\nEOF") == []


@pytest.mark.parametrize("command", [
    "rm -f " + "~/a/b " * 40_000,
    "rm -f " + "~/{a,b}{c,d}{e,f}{g,h}{i,j}{k,l}{m,n}{o,p}{q,r}{s,t} " * 50,
    "find ~ " + "\\( " * 5_000 + "-name x " + "\\) " * 5_000 + "-delete",
    "find ~ " + "-name '*.pyc' -o " * 20_000 + "-name y -delete",
    "D=~; " + "D=$D/x; " * 5_000 + "rm -rf $D",
    "A=xx; " + "A=$A$A; " * 200 + "rm -rf $A",
    "python3 - <<'EOF'\nfrom pathlib import Path\n" + "p = Path.home() / 'a' / 'b'\np.unlink()\n" * 5_000 + "EOF",
], ids=["words", "braces", "parens", "or", "chain", "doubling", "code"])
def test_long_input_is_judged_quickly(command):
    start = time.process_time()
    decide(command)
    assert time.process_time() - start < 6   # 예산은 10초다
