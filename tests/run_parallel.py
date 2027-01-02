"""Run the whole test suite in several pytest processes at once.

Usage: `python -m tests.run_parallel [pytest options]`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_FOLDER = ROOT / "tests"
# pytest's default file patterns.
PATTERNS = ("test_*.py", "*_test.py")


def find_test_files(folder: Path = TEST_FOLDER) -> list[Path]:
    """Return every test file under `folder` in sorted order."""
    return sorted({path for pattern in PATTERNS for path in folder.rglob(pattern)})


def split(files: list[Path], groups: int) -> list[list[Path]]:
    """Deal the files out in turn, so each folder's files spread over every group."""
    if groups < 1:
        raise ValueError(f"Need at least one group, got {groups}.")
    return [files[start::groups] for start in range(min(groups, len(files)))]


def _run_group(files: list[Path], options: list[str]) -> tuple[int, str]:
    """Run pytest on some files and return its exit code and output."""
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *options]
    result = subprocess.run(
        [*command, *map(str, files)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout


def main(options: list[str]) -> int:
    """Run every test file across one process per CPU and return 1 if any group fails."""
    groups = split(find_test_files(), os.cpu_count() or 1)
    failed = False
    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        results = pool.map(lambda files: _run_group(files, options), groups)
        for number, (code, output) in enumerate(results, start=1):
            print(f"--- Test group {number} of {len(groups)} ---", flush=True)
            print(output, flush=True)
            failed = failed or code != 0
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
