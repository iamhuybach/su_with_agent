"""Zero-dependency test runner for environments where `pytest` is not installed."""

from __future__ import annotations

import importlib
import inspect
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from tests._compat import SimpleMonkeyPatch  # noqa: E402


def main() -> int:
    tests_dir = ROOT / "tests"
    test_modules = sorted(
        f"tests.{p.stem}" for p in tests_dir.glob("test_*.py") if p.is_file()
    )
    passed = 0
    failed = 0

    for mod_name in test_modules:
        mod = importlib.import_module(mod_name)
        for attr_name, fn in inspect.getmembers(mod, inspect.isfunction):
            if not attr_name.startswith("test_"):
                continue
            sig = inspect.signature(fn)
            mp = SimpleMonkeyPatch()
            try:
                with tempfile.TemporaryDirectory(prefix="ak-test-") as tmp:
                    kwargs = {}
                    if "tmp_path" in sig.parameters:
                        kwargs["tmp_path"] = Path(tmp)
                    if "monkeypatch" in sig.parameters:
                        kwargs["monkeypatch"] = mp
                    fn(**kwargs)
                print(f"[PASS] {mod_name}::{attr_name}")
                passed += 1
            except Exception as exc:
                print(f"[FAIL] {mod_name}::{attr_name} -> {type(exc).__name__}: {exc}", file=sys.stderr)
                failed += 1
            finally:
                mp.undo()

    print(f"\nSummary: {passed} passed, {failed} failed.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
