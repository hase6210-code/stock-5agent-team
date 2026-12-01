#!/usr/bin/env python3
"""Entrypoint for the 5-Agent Stock Analysis & Paper Trading Team."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orchestrator.pipeline import main

if __name__ == "__main__":
    main()
