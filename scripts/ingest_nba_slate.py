"""Refuse to ingest the synthetic NBA fixture.

    uv run python scripts/ingest_nba_slate.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def main() -> None:
    raise SystemExit(
        "The checked-in NBA slate is a synthetic fixture. "
        "It is not ingested as production observations. "
        "Use the league schedule and services.nba.foundation instead. Nothing was written."
    )


if __name__ == "__main__":
    main()
