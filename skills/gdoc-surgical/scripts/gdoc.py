#!/usr/bin/env python3
# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""gdoc-surgical command line."""
import sys

from gdoclib.cli import main

if __name__ == "__main__":
    sys.exit(main())
