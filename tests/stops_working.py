"""Collects what Home Assistant logs about a homaic call that will stop working.

Some are logged while homaic is imported, before any test, so the lines are collected from here on and conftest.py
fails the whole run on them.
"""

from __future__ import annotations

import logging
import re

# the two wordings: homeassistant/helpers/frame.py, then homeassistant/helpers/deprecation.py
NAMES_HOMAIC = re.compile(r"Detected .*\bintegration 'homaic'|The deprecated .* from homaic\b", re.DOTALL)

lines: list[str] = []


class _Collect(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        line = record.getMessage()
        if NAMES_HOMAIC.search(line):
            lines.append(line)


logging.getLogger().addHandler(_Collect(logging.WARNING))
