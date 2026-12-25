"""exclusive_file_lock: competing processes all succeed, and only one holds the lock at a time."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from skill_tools.file_lock import exclusive_file_lock

_COUNT_UP = """
import sys
from pathlib import Path
from skill_tools.file_lock import exclusive_file_lock

lock, counter, count = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
for _ in range(count):
    with exclusive_file_lock(lock):
        counter.write_text(str(int(counter.read_text()) + 1))
"""


def test_competing_processes_never_fail_or_overlap(tmp_path: Path) -> None:
    lock, counter = tmp_path / "state.lock", tmp_path / "counter"
    counter.write_text("0")
    command = [sys.executable, "-c", _COUNT_UP, str(lock), str(counter), "50"]
    processes = [subprocess.Popen(command) for _ in range(4)]
    assert [process.wait(timeout=60) for process in processes] == [0, 0, 0, 0]

    assert counter.read_text() == "200"


def test_the_lock_file_content_is_left_alone(tmp_path: Path) -> None:
    fresh, existing = tmp_path / "fresh.lock", tmp_path / "existing.lock"
    existing.write_bytes(b"0")  # written by versions that filled an empty lock file
    for path in (fresh, existing):
        with exclusive_file_lock(path):
            pass

    assert fresh.read_bytes() == b""
    assert existing.read_bytes() == b"0"
