<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/wordmark-dark.svg">
  <img alt="kiwoom-order-guard" src="docs/images/brand/wordmark-light.svg" height="52">
</picture>

# kiwoom-order-guard

**AI 에이전트가 키움 공식 MCP·플러그인으로 내는 주문의 *내용*을 전송 전에 검사하는 Claude Code 훅**

공식 도구는 "사람이 확인했나"를 봅니다. 이 훅은 "확인할 만한 주문인가"를 봅니다.

[![CI](https://github.com/younghwan91/kiwoom-order-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/kiwoom-order-guard/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/github/license/younghwan91/kiwoom-order-guard)](LICENSE)

[빠른 시작](#빠른-시작) · [상세 가이드](docs/guide.md) · [kiwoom-client](https://github.com/younghwan91/kiwoom-client) · [English](README.en.md)

</div>

<p align="center">
  <img alt="100만원 상한을 넘는 700만원 시뮬레이션 매수 주문을 kiwoom-order-guard가 차단하는 터미널 화면" src="docs/images/demo-block.svg" width="760">
</p>

<p align="center"><sub><b>시뮬레이션 주문</b>(키·계좌·전송 없음) — 1건 상한 100만원을 넘는 700만원 매수를 훅이 실제로 막은 출력입니다. 입력: <code>tests/fixtures/simulated_buy_over_cap.json</code>.</sub></p>

## 빠른 시작

[uv](https://docs.astral.sh/uv/)가 필요합니다. 없으면 훅이 뜨지 않아 주문이 검사 없이 통과합니다.
Claude Code에서 플러그인을 설치합니다.

```text
/plugin marketplace add younghwan91/kiwoom-order-guard
/plugin install kiwoom-order-guard@kiwoom-order-guard
/reload-plugins
```

한도는 **사용자가 직접** 터미널에서 초기화합니다.

```bash
uv tool install git+https://github.com/younghwan91/kiwoom-order-guard
kog init
```

`kog`를 찾지 못하면 `uv tool update-shell`을 실행하고 터미널을 다시 엽니다.

마지막으로 Claude Code에 "`kog init`을 실행해 줘"라고 요청합니다. `kiwoom-order-guard 차단:`이 나오면 훅이 동작하는 것입니다.

- **설정 위치**: Linux·macOS `~/.config/kiwoom-order-guard/config.toml`, Windows `%APPDATA%\kiwoom-order-guard\config.toml`에 만들어지며 `kog config`로 확인할 수 있습니다.
- **오타·누락 방어**: 모르는 키나 형식이 틀린 값이 있거나 `kog init` 이후 설정 파일이 사라지면 매수·정정 주문을 자동으로 막습니다.

## 주요 기능

- **주문 내용 직접 검사**: 전송 전에 1건 금액·수량 상한, 시장가 매수 차단, 120초 중복 매수 차단, 일일·종목별 횟수 제한을 확인합니다.
- **우회 방지 구조 파싱**: 실행 파일 이름이 아니라 명령 구조(`orders … --confirm`, `order-preview`, MCP `kiwoom_order_submit`)를 파싱하며, 변수·반복문·스크립트 작성 등 해석할 수 없는 주문은 막습니다.
- **외부 의존성 없음 · 45ms 기동**: Python 3.11+ 표준 라이브러리만 사용하며, `uv` 기반 훅으로 Bash·MCP 호출당 약 90ms(전·후 훅)로 동작합니다.
- **사람만 바꾸는 통제**: 한도는 사용자가 `config.toml`을 직접 고쳐 바꿉니다. 에이전트의 설정 변경과 `kog init`·`kog resume`(비상정지 해제) 실행은 차단합니다.

## 검사 규칙과 기본값

- **금액·수량 상한**: 신규 매수와 국내 정정은 1건당 국내 100만원(해외 `$1,000`), 1,000주까지 허용합니다.
- **시장가·반복 차단**: 금액을 미리 알 수 없는 시장가 매수와 120초 이내 동일 매수 반복을 막습니다.
- **일일·종목 횟수 제한**: 신규 매수는 하루 20건, 종목당 5건까지 허용하며, 허용·차단 목록도 설정할 수 있습니다.
- **비상정지·변조 방어**: `kog stop`을 실행하면 매수·정정이 멈춥니다. 금액을 잴 수 없는 해외 정정·환전과 에이전트의 설정 변경 시도도 막습니다.

10가지 기본값 전체 표와 매도·취소 예외, `PostToolUse` 횟수 기록 방식은 [검사 규칙 세부 사항](docs/guide.md#검사-규칙-세부-사항)에서 확인할 수 있습니다.

## 못 막는 것

이 훅은 안전벨트지 금고가 아닙니다.

- **훅을 거치지 않는 호출**: 이미 있는 스크립트 실행(`bash o.sh`), 파이썬 REST 직접 호출, 런타임 HTTP 직접 `POST`, Trading Surface 수동 주문은 보지 않습니다.
- **Claude Code 밖과 기동 실패**: Claude Desktop·Codex·Cursor의 MCP 호출과 `uv`가 없어 훅이 뜨지 않는 경우는 통과합니다.
- **시세·위험 공시 미지원**: 전일 종가·가격제한폭 괴리, 거래정지·관리종목·유상증자·CB 공시 종목 필터링은 아직 없습니다.
- **가드 우회와 설정 오류**: 문자열 검사 기반의 설정 보호는 의도적인 우회를 완전히 막지 못하며, 설정 파일 오류·누락 시에는 매수·정정만 막고 취소·매도는 통과시킵니다.

자세한 한계와 오탐 예외는 [못 막는 것 상세](docs/guide.md#못-막는-것-상세)에서 확인할 수 있습니다.

## 함께 쓰는 레포

에이전트가 키움 REST를 파이썬으로 직접 호출하려면 같은 저자의 **[kiwoom-client](https://github.com/younghwan91/kiwoom-client)** 를 함께 사용할 수 있습니다. 이 가드는 Claude Code 안에서 나가는 주문을 검사하고, `kiwoom-client`는 시세·잔고·주문 호출을 맡습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [상세 가이드](docs/guide.md) | 도입 배경, 전체 검사 규칙·기본값, 주문 경로, `kog` 명령어, 개발·테스트 |
| [기여 가이드](CONTRIBUTING.md) | 개발 환경, 테스트, 커밋·PR 규칙 |
| [kiwoom-client](https://github.com/younghwan91/kiwoom-client) | 같은 저자의 키움 REST 파이썬 라이브러리 |

## 라이선스

투자 권유가 아닙니다. 주문의 책임은 계좌 주인에게 있습니다. [MIT](LICENSE) — **채영환 (Younghwan Chae)** · [GitHub @younghwan91](https://github.com/younghwan91)
