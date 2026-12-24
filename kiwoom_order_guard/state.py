"""오늘 매수 시도 횟수·최근 매수. JSON 파일 하나, 날짜(KST)가 바뀌면 횟수를 비운다.

PreToolUse 는 읽기만 하고, 실제로 실행된 호출만 PostToolUse 가 기록한다 — 사람이 권한 창에서
거부한 주문이 "반복 전송"으로 잡히지 않게.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .rules import Recent

__all__ = ["KEEP_RECENT_SEC", "STOP_FILE", "State", "StateError", "is_stopped", "kst_date", "locked", "writable"]

KST = timezone(timedelta(hours=9))  # 한국은 서머타임이 없다
STOP_FILE = "STOP"
KEEP_RECENT_SEC = 86_400  # 반복 차단 시간(duplicate_window_sec)의 최댓값이기도 하다


class StateError(ValueError):
    """상태 파일이 있는데 읽을 수 없다. 0건으로 치면 하루 상한이 말없이 풀린다."""


def is_stopped(directory: Path) -> bool:
    """비상정지 표시가 있나. 없다고 확인되지 않으면(권한 오류 등) 켜진 것으로 본다."""
    try:
        (directory / STOP_FILE).stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


def writable(directory: Path) -> bool:
    """PostToolUse 가 기록할 수 있나 — 기록이 실패할 상태면 매수를 미리 막는다."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with open(directory / ".lock", "a+b"):
            pass
    except OSError:
        return False
    return os.access(directory, os.W_OK)


def kst_date(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, KST).date().isoformat()


@contextlib.contextmanager
def locked(directory: Path) -> Iterator[None]:
    """병렬 도구 호출이 같은 상태를 동시에 고치지 않게 잠근다(가능한 플랫폼에서)."""
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / ".lock", "a+b") as fh:
        try:
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX)
        except ImportError:  # Windows
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        yield


@dataclass
class State:
    path: Path
    date: str = ""
    total: int = 0
    by_code: dict[str, int] = field(default_factory=dict)
    recent: list[Recent] = field(default_factory=list)

    @classmethod
    def load(cls, directory: Path, now: float) -> State:
        path = directory / "state.json"
        state = cls(path=path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raw = {}
        except (OSError, ValueError) as exc:
            raise StateError(f"상태 파일을 읽지 못함({exc}) — 사람이 확인하고 지운다: {path}") from exc
        today = kst_date(now)
        try:
            if raw.get("date") == today:
                state.total = int(raw.get("total", 0))
                state.by_code = {str(k): int(v) for k, v in (raw.get("by_code") or {}).items()}
            state.date = today
            recent = [Recent(str(r["key"]), float(r["at"])) for r in raw.get("recent") or []]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise StateError(f"상태 파일의 모양이 틀림({exc!r}) — 사람이 확인하고 지운다: {path}") from exc
        state.recent = [r for r in recent if abs(now - r.at) < KEEP_RECENT_SEC]
        return state

    def record(self, key: str, code: str, now: float) -> None:
        self.total += 1
        if code:
            self.by_code[code] = self.by_code.get(code, 0) + 1
        self.recent.append(Recent(key, now))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "date": self.date,
            "total": self.total,
            "by_code": self.by_code,
            "recent": [{"key": r.key, "at": r.at} for r in self.recent],
        }
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".state-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())  # 정전 뒤 빈 파일이 남지 않게
            os.replace(tmp, self.path)
        except BaseException:
            os.unlink(tmp)
            raise
