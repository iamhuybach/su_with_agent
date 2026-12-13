"""Dual pytest / zero-dependency stdlib test compatibility helpers.

Allows the entire test suite (`tests/test_*.py`) to run seamlessly under `pytest` in CI/dev
AND under `python tests/run_all.py` on air-gapped / minimal Python + PyYAML machines!
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Iterator

try:
    import pytest as _pytest  # type: ignore[import-not-found]
except ImportError:
    _pytest = None


class SimpleMonkeyPatch:
    """Minimal `monkeypatch` fixture equivalent for zero-dependency test execution."""

    def __init__(self) -> None:
        self._original: dict[str, str | None] = {}

    def setenv(self, key: str, value: str) -> None:
        if key not in self._original:
            self._original[key] = os.environ.get(key)
        os.environ[key] = value

    def undo(self) -> None:
        for key, prev in self._original.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev
        self._original.clear()


@contextlib.contextmanager
def raises(
    expected_exception: type[BaseException] | tuple[type[BaseException], ...],
    *,
    match: str | None = None,
) -> Iterator[None]:
    """Drop-in equivalent of `pytest.raises(Exc, match=...)`."""
    if _pytest is not None:
        with _pytest.raises(expected_exception, match=match):
            yield
        return

    try:
        yield
    except expected_exception as exc:
        if match is not None and not re.search(match, str(exc)):
            raise AssertionError(
                f"Exception {type(exc).__name__} message {str(exc)!r} did not match {match!r}"
            ) from exc
        return
    raise AssertionError(f"Did not raise {expected_exception!r}")
