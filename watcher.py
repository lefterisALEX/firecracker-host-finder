#!/usr/bin/env python3
"""Compatibility entrypoint. The code lives in the `hostfinder` package.

    python3 watcher.py --config config.json [--once|--list|...]
    python3 -m hostfinder --config config.json [--once|--list|...]
"""

from hostfinder.cli import main

if __name__ == "__main__":
    main()
