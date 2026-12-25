# kiwoom-order-guard Detailed Guide

[← Back to README](../README.en.md)

## Contents

- [Why It Exists](#why-it-exists)
- [Inspection Rule Details](#inspection-rule-details)
- [Inspected Order Paths](#inspected-order-paths)
- [Limitations in Detail](#limitations-in-detail)
- [CLI Commands (`kog`)](#cli-commands-kog)
- [Development](#development)

## Why It Exists

In Aug–Sep 2026, Kiwoom released an official MCP server (`Kiwoom-REST-API/mcp_exec`) and Claude Code plugin (`Kiwoom-Plugin`).
Both guard the order **path**: order tools are disabled by default, follow preview → human confirmation → submit, and require explicit approval for live accounts.
Neither inspects the order **contents**. As noted in the official server code:

> confirm can be set by the caller (an AI included). Human approval relies on the client's
> tool-execution approval or a future plugin hook.
> — `mcp_exec/src/kiwoom_exec_mcp/server.py`

When an agent proposes orders and a human repeatedly clicks "Approve", confirmation becomes a habit.
This hook catches the orders that habit misses.

```mermaid
flowchart LR
    Agent["AI Agent\n(Claude Code)"] -->|"Bash / MCP call"| Pre["PreToolUse Hook\nParse command · Check limits/rules"]
    Pre -->|"Violation / Unparseable / Config tampering"| Block["Block (return reason)"]
    Pre -->|"Pass"| Exec["kiwoomcli / order-preview\n/ kiwoom_order_submit"]
    Exec -->|"Execution complete"| Post["PostToolUse Hook\nRecord daily/ticker counts · Duplicate cooldown"]
```

## Inspection Rule Details

See the [README](../README.en.md#inspection-rules--defaults) for a quick summary. The full table of rules and defaults is below:

| Check | Default | Scope |
|---|---|---|
| Per-order amount cap | Domestic 1,000,000 KRW / Overseas $1,000 | New buys, domestic modifies |
| Per-order quantity cap | 1,000 shares | New buys, domestic modifies |
| Market-type buys (unknown upfront amount) | Blocked | New buys |
| Repeated identical buy (agent retry loop) | Blocked for 120s | New buys |
| Daily / per-ticker buy attempts | 20 / 5 | New buys |
| Allowlist (when non-empty) | Disabled | New buys |
| Blocklist | Empty | Both buys and sells |
| Emergency stop (`kog stop`) | Off | Buys, modifies |
| Overseas modifies, FX exchange (guard cannot measure amount) | Blocked | — |
| Agent attempts to modify guard config or disable the guard | Blocked | All tools |

- **Sells** are exempt from amount/quantity caps, count limits, and duplicate checks so liquidation during sharp drops is never blocked. Set `apply_caps_to_sell` to cap sells as well.
  **Cancels** reduce risk and pass through.
- **Orders are matched by command structure, not executable name.** After unquoting, it looks for `orders <write-cmd> … --confirm` and `order-preview`, so `$KW`, `ki''woomcli`, and `python -m kiwoom_cli` all undergo the same inspection.
- **Unparseable orders are blocked**, including:
  - Orders using stock names or variables (`$C`), abbreviated flags (`--mark`), or leftover arguments that are not `--flag value` (`$ARGS`)
  - Orders inside loops, functions, `xargs`, `watch`, or `find -exec`
  - Orders changed after they were put in an array (`args+=(…)`, `args[7]=…`, `"${args[@]}" --qty …`, slices, `set -- "${args[@]}" …`). Splitting an order over several lines does not change the decision
  - Orders built by code such as Python, even when the side or a flag comes from a variable, an f-string, `+`, `join` or `append`. Previews without `--confirm` and read-only commands are not blocked
  - Orders wrapped in `bash -c "…"`, `$( )`, or quotes, or piped into a shell (`echo … | bash`)
  The agent receives a reason instructing it to run with explicit ticker codes, one order at a time.
  Writing script files containing orders (`.sh`, `.py`, `.ps1`, etc.) is also blocked.
- **A price only counts for limit-type orders.** The plugin drops `--price` on market orders and sends them at market, so a market buy is blocked even when a price is given.
- **Counts only track executed calls.** Recording happens in `PostToolUse` and `PostToolUseFailure`, so orders rejected by the human at the permission prompt are not counted.
  With the plugin, the preview is what counts, so a preview you never submit still uses one attempt.
  Calls that time out or fail are counted, because the order may already have been sent.
  If a single call contains multiple orders, each earlier order is counted before evaluating the next. An array holding an order (or a copy of it) counts once each time it runs.

## Inspected Order Paths

Input shapes are taken directly from official specifications. Shell commands are inspected in Claude Code's `Bash`, `PowerShell` and `Monitor` tools alike.
Buys sent through `Monitor` are blocked: no hook runs after it, so they could not be counted.

| Path | When Inspected | Source |
|---|---|---|
| Plugin `python -m kw_runtime.cli order-preview …` | When creating the order preview (submission only accepts preview ID) | `Kiwoom-Plugin` `skills/kiwoom-order/SKILL.md`, `kw_runtime/cli.py` |
| `kiwoomcli domestic\|overseas orders <buy\|sell\|modify\|cancel\|credit-*\|gold-*> … --confirm`, `overseas exchange request --confirm` | When `--confirm` is present | kwcli 1.0.3 `maps/arguments.csv`, `api_commands.csv` (17 `order_write` types) |
| MCP `kiwoom_order_submit(command_path, options, confirm)` | When `confirm` is not falsy | `mcp_exec/.../server.py` |

When the official plugin is installed, direct `kiwoomcli … --confirm` calls are already blocked by the official `prod_guard`.
Inspection on that path matters when using only the MCP server or kwcli without the plugin.

## Limitations in Detail

This hook is a seatbelt, not a vault.

- **Calls bypassing hooks.** The following are not seen:
  - Running a script file (`bash o.sh`) — only writing orders into `.sh`, `.bash`, `.zsh`, `.py`, `.ps1`, `.bat` or `.cmd` files is blocked. For MCP shell tools only the `command`, `cmd` and `script` fields are read
  - Agent calling REST APIs directly from Python
  - Orders that only show up through values from outside the code: `--confirm` or the command name read from a file, an environment variable or encoded text. In languages other than Python (`node`, `perl`, …) only a variable right after `orders` is noticed
  - Direct `POST` requests to the plugin runtime HTTP endpoint
  - Manual orders clicked by a human in the Trading Surface UI
- **Outside Claude Code.** Hooks only run in Claude Code; MCP calls from Claude Desktop, Codex, or Cursor pass through.
  The official plugin docs note the same limitation.
- **When the hook fails to start.** Without `uv`, or when the hook times out (600 seconds by default), Claude Code lets the call through. The official plugin behaves the same way.
  So that a slow verdict never gets that far, the guard blocks any command it cannot finish judging within 10 seconds of CPU time (or 30 seconds of real time).
  If `uv` is present but Python 3.13 cannot be found or downloaded (offline), every tool the hook covers is blocked; run `uv python install 3.13`.
- **Orders sent at the same moment.** Counts and repeats are recorded after execution. Buys sent simultaneously by two sessions or subagents
  do not see each other, and an order interrupted with Esc is not recorded.
- **Cannot guarantee prevention of guard tampering.** Writing or deleting the config/state directories or the installed plugin copy, `kog resume`, disabling the plugin, and `disableAllHooks` are blocked,
  but string matching can be worked around by a determined agent. Account-level limits remain the true last line of defense.
  Commands that delete those files without naming the guard's folder are blocked too: removing a parent folder (`rm -rf ~/.config`, `~/.config/{a,b}`), `find ~/.local/state -type f -delete`, passing such a list to `xargs rm`, `while read` or `for`, and Python that builds the path from parts. A `find` whose tests cannot match a guard file (`-name '*.pyc'`) is not blocked.
  Still missed: a variable set outside the command (`rm -rf "$DIR"`), existing script files, other programs such as `chmod` or `tar --remove-files`, and paths assembled in languages other than Python.
  Simple read commands such as `cat` and `grep` are allowed; a command that mentions the guard along with variables, `$( )`, loops or unknown programs is blocked. A `settings.json` that enables this plugin can only be changed with the Edit and Write tools, not from the shell.
- **No market-price checks.** Previous close, price-limit bands, and deviation from current price are not in v0.1;
  they will not be added until quote response fields are verified against the live server.
- **No risky-disclosure filtering.** Blocking halted, managed, or same-day rights-offering/CB-disclosure stocks is planned for the next release.
- **When config cannot be read.** If the config file has a typo or is missing, buys and modifies are blocked, while cancels and sells pass through.
  The blocklist and sell rules still apply as far as they can be read (none can if the TOML syntax is broken). A corrupted state file (the counts) also blocks buys only; `kog status` prints its path.
- **Fail-safe false positives.** Order examples written inside heredoc documents are parsed and inspected as orders.
  Text-only commands such as `grep`, `echo`, `cat`, and `git` are exempted.
- **Untested on real Windows hardware.** Only UTF-8 stdin reading has been verified in tests (simulating a cp949 locale).

## CLI Commands (`kog`)

| Command | Description |
|---|---|
| `kog init` / `kog config` | Create default config / Show config path and contents |
| `kog status` | Today's buy attempt count and emergency stop state |
| `kog stop` / `kog resume` | Enable / clear emergency stop (`resume` cannot be run by an agent) |
| `kog check '<cmd>'` | Dry run of a single Bash command with the same verdict as the hook (no recording) |

Install and update `kog`:

```bash
uv tool install git+https://github.com/younghwan91/kiwoom-order-guard
uv tool upgrade kiwoom-order-guard
```

The installed plugin only updates when its version changes. To get a new version:

```bash
claude plugin marketplace update kiwoom-order-guard
claude plugin update kiwoom-order-guard@kiwoom-order-guard
```

## Development

```bash
uv sync
uv run pytest -q
```

Reproduce the README demo screen (`docs/images/demo-block.svg`, from the repo root):

```bash
uv run --no-project --python 3.13 --with rich python scripts/demo.py
```
