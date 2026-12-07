#!/usr/bin/env python3
"""Ingest NCAA NET Rankings into Database (delegates to unified src/scripts/ingest_ncaa_net.py)."""

import os
import sys

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.scripts.ingest_ncaa_net import ingest_ncaa_net, main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
