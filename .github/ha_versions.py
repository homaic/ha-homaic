"""Which Home Assistant versions to test on, from PyPI's list, as GitHub Actions outputs.

newest   version= and python= of the newest release
recent   versions=, a list for a job matrix: the newest release, the newest beta when it is newer, and every version
         published in the last RECENT days
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime, timedelta
from urllib.request import urlopen

INDEX = "https://pypi.org/pypi/homeassistant/json"
# a run comes once a day; each version is tested for three days, so a run GitHub skips misses none
RECENT = timedelta(days=3)


def published(index: dict) -> list[dict]:
    """Every version since Home Assistant's own test kit came out (2026.11), oldest first."""
    found = []
    for version, files in index["releases"].items():
        m = re.fullmatch(r"(\d{4})\.(\d+)\.(\d+)(?:b(\d+))?", version)
        if not m or not files or files[0]["yanked"]:
            continue
        year, month, patch = int(m[1]), int(m[2]), int(m[3])
        if (year, month) < (2026, 11):
            continue
        beta = None if m[4] is None else int(m[4])
        found.append(
            {
                "version": version,
                # ">=3.14.2" is tested on 3.14, the Python Home Assistant ships with
                "python": re.search(r">=\s*(\d+\.\d+)", files[0]["requires_python"])[1],
                "beta": beta is not None,
                "at": datetime.fromisoformat(files[0]["upload_time_iso_8601"]),
                "order": (year, month, patch, beta is None, beta or 0),
            }
        )
    return sorted(found, key=lambda v: v["order"])


def main(which: str) -> None:
    with urlopen(INDEX, timeout=60) as answer:
        every = published(json.load(answer))
    newest = [v for v in every if not v["beta"]][-1]
    if which == "newest":
        print(f"version={newest['version']}\npython={newest['python']}")
        return
    since = datetime.now(UTC) - RECENT
    test = [v for v in every if v["at"] > since or v is newest or v is every[-1]]
    print("versions=" + json.dumps([{"version": v["version"], "python": v["python"]} for v in test]))


if __name__ == "__main__":
    main(sys.argv[1])
