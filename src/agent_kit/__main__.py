"""CLI entry point for `python -m agent_kit`."""

from __future__ import annotations

import sys

from agent_kit.cli import main

if __name__ == "__main__":
    sys.exit(main())
