<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/wordmark-dark.svg">
  <img alt="kiwoom-order-guard" src="docs/images/brand/wordmark-light.svg" height="52">
</picture>

# kiwoom-order-guard

**A Claude Code hook that inspects the *contents* of orders submitted by AI agents via Kiwoom's official MCP and plugin before transmission**

Official tools check *whether a human confirmed*. This hook checks *whether the order is worth confirming*.

[![CI](https://github.com/younghwan91/kiwoom-order-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/kiwoom-order-guard/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/github/license/younghwan91/kiwoom-order-guard)](LICENSE)

[Quick Start](#quick-start) · [Detailed Guide](docs/guide.en.md) · [kiwoom-client](https://github.com/younghwan91/kiwoom-client) · [한국어](README.md)

</div>

<p align="center">
  <img alt="Terminal output of kiwoom-order-guard blocking a simulated 7,000,000 KRW buy order over the 1,000,000 KRW cap" src="docs/images/demo-block.svg" width="760">
</p>

<p align="center"><sub><b>Simulated order</b> (no keys, no account, nothing sent) — real hook output blocking a 7,000,000 KRW buy over the 1,000,000 KRW per-order cap. Input: <code>tests/fixtures/simulated_buy_over_cap.json</code>.</sub></p>

## Quick Start

Requires [uv](https://docs.astral.sh/uv/). Without it the hook cannot start and orders pass unchecked.
Install the plugin in Claude Code:

```text
/plugin marketplace add younghwan91/kiwoom-order-guard
/plugin install kiwoom-order-guard@kiwoom-order-guard
/reload-plugins
```

Initialize limits **directly as a human** in your terminal:

```bash
uv tool install git+https://github.com/younghwan91/kiwoom-order-guard
kog init
```

If `kog` is not found, run `uv tool update-shell` and reopen the terminal.

Finally, ask Claude Code to run `kog init`. If you see `kiwoom-order-guard 차단:` ("blocked"), the hook is working.

- **Config path**: Created at `~/.config/kiwoom-order-guard/config.toml` (Windows: `%APPDATA%\kiwoom-order-guard\config.toml`); run `kog config` to inspect it.
- **Fail-closed on errors**: Unknown keys, malformed values, or a missing config file after `kog init` block buy and modify orders automatically.

## Key Features

- **Direct order inspection**: Checks per-order amount and quantity caps, market-buy blocks, 120-second duplicate-buy cooldowns, and daily/per-ticker limits before submission.
- **Anti-bypass structural parsing**: Parses command structure (`orders … --confirm`, `order-preview`, MCP `kiwoom_order_submit`) instead of executable names, blocking unparseable orders using variables, loops, or script writes.
- **Zero dependencies · 45ms startup**: Uses only the Python 3.11+ standard library and runs as a `uv` hook in ~90ms per Bash/MCP call (pre + post hooks).
- **Human-only control**: You change limits by editing `config.toml` yourself; agent edits to it, `kog init` and `kog resume` (clearing an emergency stop) are blocked.

## Inspection Rules & Defaults

- **Amount & quantity caps**: New buys and domestic modifies are capped at 1,000,000 KRW (`$1,000` overseas) and 1,000 shares per order.
- **Market & duplicate blocks**: Market-type buys (unknown upfront cost) and identical repeat buys within 120 seconds are blocked.
- **Daily & per-ticker limits**: New buys are capped at 20 per day and 5 per ticker, with optional allowlists and blocklists.
- **Emergency stop & tamper guard**: `kog stop` halts buys and modifies; overseas modifies, FX exchanges, and agent config tampering are all blocked.

See [Inspection Rule Details](docs/guide.en.md#inspection-rule-details) for the full 10-rule table, sell/cancel exemptions, and `PostToolUse` counting.

## Limitations

This hook is a seatbelt, not a vault.

- **Calls bypassing hooks**: Existing script runs (`bash o.sh`), direct Python REST calls, direct runtime HTTP `POST` requests, and manual Trading Surface UI orders are not seen.
- **Outside Claude Code & startup failures**: MCP calls from Claude Desktop, Codex, or Cursor pass through, as do orders when `uv` is missing and the hook cannot start.
- **No market-price or disclosure checks**: Previous close, price-limit bands, and halted/managed/rights-offering/CB-disclosure filtering are not yet supported.
- **Tampering & config errors**: String-matching protections can be worked around by a determined agent; on config errors or missing files, buys and modifies are blocked while cancels and sells pass through.

See [Limitations in Detail](docs/guide.en.md#limitations-in-detail) for the full list and false-positive exceptions.

## Companion Repo

To let an agent call Kiwoom REST directly from Python, use **[kiwoom-client](https://github.com/younghwan91/kiwoom-client)** by the same author. This guard inspects orders leaving Claude Code, while `kiwoom-client` handles quotes, balances, and order calls.

## Documentation

| Doc | Contents |
|---|---|
| [Detailed Guide](docs/guide.en.md) | Background, full rule table, inspected order paths, `kog` CLI, and development |
| [Contributing Guide](CONTRIBUTING.md) | Dev setup, tests, and commit/PR conventions (Korean) |
| [kiwoom-client](https://github.com/younghwan91/kiwoom-client) | Kiwoom REST Python library by the same author |

## License

Not investment advice. Order responsibility rests with the account owner. [MIT](LICENSE) — **Younghwan Chae (채영환)** · [GitHub @younghwan91](https://github.com/younghwan91)
