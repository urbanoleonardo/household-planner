"""Tests for the parallel test runner."""

from pathlib import Path

import pytest

from tests import run_parallel


def test_split_covers_every_test_file_once() -> None:
    """Check that the groups together hold each test file exactly once."""
    files = run_parallel.find_test_files()
    groups = run_parallel.split(files, 4)

    assert Path(__file__).resolve() in files
    assert len(groups) == 4
    assert sorted(path for group in groups for path in group) == files


def test_split_skips_empty_groups_and_rejects_none() -> None:
    """Check that no group is empty and that at least one group is needed."""
    assert run_parallel.split([Path("test_a.py")], 4) == [[Path("test_a.py")]]
    with pytest.raises(ValueError, match="at least one group"):
        run_parallel.split([], 0)


@pytest.mark.parametrize(("codes", "expected"), [([0, 0], 0), ([0, 1], 1), ([2, 0], 1)])
def test_main_fails_when_any_group_fails(
    monkeypatch: pytest.MonkeyPatch, codes: list[int], expected: int
) -> None:
    """Check that one failing group fails the whole run."""
    monkeypatch.setattr(run_parallel, "split", lambda files, groups: [[], []])
    remaining = iter(codes)
    monkeypatch.setattr(run_parallel, "_run_group", lambda files, options: (next(remaining), ""))

    assert run_parallel.main([]) == expected
