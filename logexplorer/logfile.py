"""
Parse and tail TG2CLI's rotating tg2cli.log files.

Rotation order (newest → oldest): tg2cli.log, tg2cli.log.1, tg2cli.log.2 … tg2cli.log.5
Each line: "{datetime} {logger} {level} {message}"
ERROR entries are followed by traceback lines (no leading timestamp).
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from config import LOG_PATH, LOG_ROTATION_COUNT

_TS_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})"   # timestamp
    r"\s+(\S+)"                                           # logger name
    r"\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)"             # level
    r"\s+(.*)"                                            # message
)


@dataclass
class LogEntry:
    ts: str           # "2026-04-07 21:45:08"
    logger: str
    level: str
    message: str
    traceback: str | None = field(default=None)

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "logger": self.logger,
            "level": self.level,
            "message": self.message,
            "traceback": self.traceback,
        }


def _rotation_files() -> list[Path]:
    """Return existing log files newest-first: tg2cli.log, tg2cli.log.1 … tg2cli.log.N."""
    files = [LOG_PATH]
    for i in range(1, LOG_ROTATION_COUNT + 1):
        p = LOG_PATH.with_suffix(f".log.{i}") if LOG_PATH.suffix == "" else Path(str(LOG_PATH) + f".{i}")
        if p.exists():
            files.append(p)
    return files


def _parse_lines(lines: list[str]) -> list[LogEntry]:
    """Parse a list of raw text lines into LogEntry objects."""
    entries: list[LogEntry] = []
    current: LogEntry | None = None

    for line in lines:
        m = _TS_RE.match(line)
        if m:
            if current is not None:
                entries.append(current)
            ts_raw, logger, level, message = m.groups()
            current = LogEntry(
                ts=ts_raw[:19].replace(",", ""),  # trim milliseconds
                logger=logger,
                level=level,
                message=message,
            )
        else:
            # Continuation line (traceback) — attach to current entry
            if current is not None:
                stripped = line.rstrip()
                if stripped:
                    current.traceback = (
                        (current.traceback or "") + stripped + "\n"
                    )

    if current is not None:
        entries.append(current)

    return entries


def read_all(level: str | None = None) -> list[LogEntry]:
    """
    Read all rotation files and return entries newest-first.
    Optionally filter by level (exact match).
    """
    all_entries: list[LogEntry] = []

    for path in _rotation_files():
        try:
            lines = path.read_text(errors="replace").splitlines()
            all_entries.extend(_parse_lines(lines))
        except OSError:
            continue

    # Sort descending by ts string (ISO-like, so lexicographic sort works)
    all_entries.sort(key=lambda e: e.ts, reverse=True)

    if level:
        all_entries = [e for e in all_entries if e.level == level]

    return all_entries


def count_errors() -> int:
    """Count ERROR entries across all rotation files."""
    return sum(1 for e in read_all() if e.level == "ERROR")


# ── Live tail state ────────────────────────────────────────────────────────────

_tail_position: int = 0
_tail_buffer: str = ""


def reset_tail() -> None:
    global _tail_position, _tail_buffer
    _tail_position = 0
    _tail_buffer = ""


def tail_new_entries() -> list[LogEntry]:
    """
    Return any new LogEntry objects appended to tg2cli.log since the last call.
    Tracks seek position across calls. Thread-safe for single-async-task use.
    """
    global _tail_position, _tail_buffer

    if not LOG_PATH.exists():
        return []

    try:
        with LOG_PATH.open("r", errors="replace") as f:
            current_size = LOG_PATH.stat().st_size
            # Detect rotation (file shrank)
            if current_size < _tail_position:
                _tail_position = 0
                _tail_buffer = ""

            f.seek(_tail_position)
            new_text = f.read()
            _tail_position = f.tell()
    except OSError:
        return []

    if not new_text:
        return []

    _tail_buffer += new_text
    # Only parse complete lines (ending with \n)
    if "\n" not in _tail_buffer:
        return []

    last_newline = _tail_buffer.rfind("\n")
    to_parse = _tail_buffer[: last_newline + 1]
    _tail_buffer = _tail_buffer[last_newline + 1 :]

    return _parse_lines(to_parse.splitlines())
