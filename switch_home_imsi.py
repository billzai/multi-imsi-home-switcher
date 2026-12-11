#!/usr/bin/env python3
"""Compatibility CLI entrypoint for multi-imsi-home-switcher."""

import os
import sys

_SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from multi_imsi_switcher.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
