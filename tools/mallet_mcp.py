#!/usr/bin/env python3
"""Executable entrypoint for the zero-dependency Mallet MCP stdio server."""

from __future__ import annotations

import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.mcp_server import main

if __name__ == "__main__":
    raise SystemExit(main())
