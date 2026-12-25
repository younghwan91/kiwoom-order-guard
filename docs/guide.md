# kiwoom-order-guard 상세 가이드

[← README로 돌아가기](../README.md)

## 목차

- [왜 필요한가](#왜-필요한가)
- [검사 규칙 세부 사항](#검사-규칙-세부-사항)
- [검사하는 주문 경로](#검사하는-주문-경로)
- [못 막는 것 상세](#못-막는-것-상세)
- [명령 (`kog`)](#명령-kog)
- [개발](#개발)

## 왜 필요한가

키움은 2026-08~09 에 공식 MCP 서버(`Kiwoom-REST-API/mcp_exec`)와 Claude Code 플러그인(`Kiwoom-Plugin`)을 냈다.
둘 다 주문 **경로**를 지킨다: 주문 도구는 기본으로 꺼져 있고, 프리뷰 → 사람 확인 → 전송 순서를 거치며, 실전 계좌는 명시적으로 승인해야 한다.
주문 **내용**을 보는 곳은 없다. 공식 서버 코드의 주석 그대로:

> confirm can be set by the caller (an AI included). Human approval relies on the client's
> tool-execution approval or a future plugin hook.
> — `mcp_exec/src/kiwoom_exec_mcp/server.py`

에이전트가 주문을 제안하고 사람이 "확인"을 누르는 일이 반복되면 확인은 습관이 된다.
이 훅은 그 습관이 놓치는 주문을 잡는다.

```mermaid
flowchart LR
    Agent["AI Agent\n(Claude Code)"] -->|"Bash / MCP 호출"| Pre["PreToolUse Hook\n명령 파싱 · 한도/규칙 검사"]
    Pre -->|"위반 / 해석 불가 / 설정 변조"| Block["차단 (사유 반환)"]
    Pre -->|"통과"| Exec["kiwoomcli / order-preview\n/ kiwoom_order_submit"]
    Exec -->|"실행 완료"| Post["PostToolUse Hook\n일일/종목 횟수 · 중복 쿨다운 기록"]
```

## 검사 규칙 세부 사항

요약은 [README](../README.md#검사-규칙과-기본값)에 있다. 전체 규칙과 기본값은 다음과 같다.

| 검사 | 기본값 | 대상 |
|---|---|---|
| 1건 금액 상한 | 국내 100만원 / 해외 $1,000 | 신규 매수, 국내 정정 |
| 1건 수량 상한 | 1,000주 | 신규 매수, 국내 정정 |
| 시장가류 매수 (금액을 미리 모름) | 차단 | 신규 매수 |
| 같은 매수 반복 (에이전트 재시도 루프) | 120초 동안 차단 | 신규 매수 |
| 하루 / 종목당 매수 시도 | 20건 / 5건 | 신규 매수 |
| 허용 목록 (비어 있지 않을 때) | 꺼짐 | 신규 매수 |
| 차단 목록 | 비어 있음 | 매수와 매도 둘 다 |
| 비상정지 (`kog stop`) | 꺼짐 | 매수, 정정 |
| 해외 정정, 환전 (가드가 금액을 못 잼) | 차단 | — |
| 에이전트가 가드 설정을 바꾸거나 가드를 끄려는 시도 | 차단 | 모든 도구 |

- **매도**는 급락 때 청산을 막지 않도록 금액·수량 상한, 횟수, 반복 검사에서 뺀다. 상한까지 걸려면 `apply_caps_to_sell`.
  **취소**는 위험을 줄이므로 통과한다.
- **주문은 실행 파일 이름이 아니라 명령 구조로 찾는다.** 따옴표를 푼 뒤 `orders <쓰기명령> … --confirm`·`order-preview` 를 찾으므로
  `$KW`, `ki''woomcli`, `python -m kiwoom_cli` 로 불러도 같은 검사를 받는다.
- **해석 못 하는 주문은 막는다.** 다음 주문이 그렇다:
  - 종목을 이름이나 변수(`$C`)로 쓴 주문, 줄임 플래그(`--mark`)를 쓴 주문, `--플래그 값` 이 아닌 인자(`$ARGS`)가 남는 주문
  - 반복문·함수·`xargs`·`watch`·`find -exec` 안의 주문
  - 배열에 담은 뒤 바꾼 주문(`args+=(…)`, `args[7]=…`, `"${args[@]}" --qty …`, 잘라 쓰기, `set -- "${args[@]}" …`). 여러 줄로 나눠도 한 줄로 쓴 것과 똑같이 판정한다
  - 파이썬 같은 코드가 만드는 주문. 매수·매도 구분이나 플래그를 변수·f-string·`+`·`join`·`append` 로 이어 붙여도 막는다. `--confirm` 이 없는 프리뷰와 조회는 막지 않는다
  - `bash -c "…"`·`$( )`·따옴표 안에 감싼 주문, `echo … | bash` 로 넘기는 주문
  에이전트에게는 "코드로, 한 건씩, 그대로 실행하라"는 사유가 돌아간다.
  주문이 든 스크립트 파일(`.sh`·`.py`·`.ps1` 등)을 쓰는 것도 막는다.
- **단가는 지정가류에서만 믿는다.** 플러그인은 시장가 주문의 `--price` 를 버리고 시장가로 내므로, 단가를 적어도 시장가 매수로 보고 막는다.
- **횟수는 실제로 실행된 호출만 센다.** 기록은 PostToolUse·PostToolUseFailure 에서 한다. 권한 창에서 사람이 거부한 주문은 세지 않는다.
  단, 플러그인은 주문표를 만들 때 세므로 전송하지 않은 주문표도 1건이다.
  시간 초과나 오류로 끝난 호출은 주문이 이미 나갔을 수 있어 센다.
  한 호출에 주문이 여럿이면 앞 주문을 센 뒤 다음 주문을 판정한다. 주문을 담은 배열(복사본 포함)은 실행할 때마다 한 건이다.

## 검사하는 주문 경로

입력 모양은 공식 자료에서 그대로 가져왔다. 셸 명령은 Claude Code 의 `Bash`·`PowerShell`·`Monitor` 도구에서 모두 검사한다.
`Monitor` 로 낸 매수는 실행 뒤 기록할 훅이 없어 횟수를 셀 수 없으므로 막는다.

| 경로 | 언제 검사하나 | 출처 |
|---|---|---|
| 플러그인 `python -m kw_runtime.cli order-preview …` | 주문표를 만들 때 (전송은 주문표 ID 만 받는다) | `Kiwoom-Plugin` `skills/kiwoom-order/SKILL.md`, `kw_runtime/cli.py` |
| `kiwoomcli domestic\|overseas orders <buy\|sell\|modify\|cancel\|credit-*\|gold-*> … --confirm`, `overseas exchange request --confirm` | `--confirm` 이 있을 때 | kwcli 1.0.3 `maps/arguments.csv`, `api_commands.csv` (order_write 17종) |
| MCP `kiwoom_order_submit(command_path, options, confirm)` | `confirm` 이 거짓이 아닐 때 | `mcp_exec/.../server.py` |

공식 플러그인이 깔려 있으면 `kiwoomcli … --confirm` 직접 전송은 공식 `prod_guard` 가 이미 막는다.
그 경로의 검사가 의미 있는 것은 MCP 서버만 쓰거나 플러그인 없이 kwcli 를 쓸 때다.

## 못 막는 것 상세

이 훅은 안전벨트지 금고가 아니다.

- **훅을 거치지 않는 호출.** 다음 주문은 보지 않는다.
  - 스크립트 파일을 실행하는 주문(`bash o.sh`) — `.sh`·`.bash`·`.zsh`·`.py`·`.ps1`·`.bat`·`.cmd` 파일에 새로 쓸 때만 막는다. MCP 셸 도구는 `command`·`cmd`·`script` 필드만 본다
  - 에이전트가 파이썬으로 REST 를 직접 부르는 주문
  - 코드 밖에서 온 값으로만 드러나는 주문: `--confirm` 이나 명령 이름을 파일·환경 변수·인코딩한 글에서 읽는 코드. 파이썬이 아닌 언어(`node`·`perl` 등)는 `orders` 바로 뒤의 변수까지만 본다
  - 플러그인 런타임 HTTP 에 직접 `POST` 하는 주문
  - 사람이 Trading Surface 화면에서 직접 누른 주문
- **Claude Code 밖.** 훅은 Claude Code 에서만 돈다. Claude Desktop·Codex·Cursor 의 MCP 호출은 지나간다.
  공식 플러그인 문서도 같은 한계를 적어 두었다.
- **훅이 아예 못 뜰 때.** `uv` 가 없거나 훅이 시간 초과하면(기본 600초) Claude Code 는 막지 않고 통과시킨다. 공식 플러그인도 같다.
  판정이 길어져 시간 초과하는 일은 없게, CPU 10초(또는 실제 30초) 안에 판정을 끝내지 못한 명령은 가드가 막는다.
  반대로 `uv` 는 있는데 Python 3.13 을 구하지 못하면(오프라인) 훅이 도는 도구가 모두 막힌다. `uv python install 3.13` 으로 푼다.
- **동시에 나가는 주문.** 횟수와 반복은 실행이 끝난 뒤 기록한다. 두 세션이나 서브에이전트가 같은 순간에 낸 매수는
  서로를 보지 못하고, 실행 중에 Esc 로 끊은 주문은 기록되지 않는다.
- **가드 끄기를 끝까지 막지는 못한다.** 설정·상태 폴더와 설치된 플러그인 사본을 쓰거나 지우는 것, `kog resume`, 플러그인 비활성화, `disableAllHooks` 는 막는다.
  `cat`·`grep` 같은 단순한 읽기 명령은 막지 않는다. 가드 이야기가 변수·`$( )`·반복문·모르는 프로그램과 함께 나오면 막는다. 이 플러그인이 켜져 있는 `settings.json` 은 셸 대신 Edit·Write 도구로만 고칠 수 있다.
  가드 폴더를 이름으로 적지 않아도 그 파일이 지워지는 명령은 막는다: 상위 폴더 삭제(`rm -rf ~/.config`, `~/.config/{a,b}`), `find ~/.local/state -type f -delete`, 그 목록을 `xargs rm`·`while read`·`for` 로 넘기는 것, 경로를 조각으로 만드는 파이썬. `find` 조건이 가드 파일과 맞을 수 없으면(`-name '*.pyc'`) 막지 않는다.
  명령 밖에서 정한 변수(`rm -rf "$DIR"`), 이미 있는 스크립트 파일, `chmod`·`tar --remove-files` 같은 다른 프로그램, 파이썬이 아닌 코드의 조립한 경로는 놓칠 수 있다.
  글자 맞추기라서 마음먹은 에이전트는 돌아갈 수 있다. 진짜 마지막 줄은 계좌 쪽 한도다.
- **시세 기준 검사가 없다.** 전일 종가·가격제한폭·현재가 대비 괴리는 v0.1 에 없다.
  시세 응답 필드를 실서버에서 확인하기 전에는 코드에 넣지 않는다.
- **위험 공시 종목을 걸러내지 않는다.** 거래정지·관리종목·당일 유상증자·CB 공시 종목 차단은 다음 판에서 한다.
- **설정을 못 읽을 때.** 설정 파일에 오타가 있거나 파일이 사라지면 매수·정정은 막지만, 취소·매도는 통과시킨다.
  이때도 차단 목록·매도 규칙은 읽히는 항목만큼 적용한다(TOML 문법이 깨지면 하나도 못 읽는다). 횟수를 적는 상태 파일이 깨졌을 때도 매수만 막는다. `kog status` 가 파일 위치를 알려 준다.
- **안전한 쪽으로 틀리는 오탐.** heredoc 으로 쓰는 문서 안의 주문 예시도 주문으로 해석해 검사한다.
  `grep`·`echo`·`cat`·`git` 같은 글자만 다루는 명령은 예외다.
- **Windows 는 실기에서 돌려 보지 않았다.** stdin 을 UTF-8 로 읽는 것만 테스트로 확인했다(cp949 로케일 흉내).

## 명령 (`kog`)

| 명령 | 하는 일 |
|---|---|
| `kog init` / `kog config` | 기본 설정 만들기 / 위치·내용 보기 |
| `kog status` | 오늘 매수 시도 횟수, 비상정지 여부 |
| `kog stop` / `kog resume` | 비상정지 켜기 / 풀기 (`resume` 은 에이전트가 못 한다) |
| `kog check '<명령>'` | Bash 명령 하나를 훅과 똑같이 판정만 해 본다(기록 안 함) |

`kog` 설치와 업데이트:

```bash
uv tool install git+https://github.com/younghwan91/kiwoom-order-guard
uv tool upgrade kiwoom-order-guard
```

설치한 플러그인은 버전이 바뀔 때만 갱신된다. 새 버전 받기:

```bash
claude plugin marketplace update kiwoom-order-guard
claude plugin update kiwoom-order-guard@kiwoom-order-guard
```

## 개발

```bash
uv sync
uv run pytest -q
```

README 데모 화면(`docs/images/demo-block.svg`)을 직접 다시 만드는 명령(레포 루트에서):

```bash
uv run --no-project --python 3.13 --with rich python scripts/demo.py
```
