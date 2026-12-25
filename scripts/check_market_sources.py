#!/usr/bin/env python3
"""Standalone public-data comparison, independent of a workspace."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from open_wealth_os.market_sources import main

if __name__ == "__main__":
    sys.exit(main())
