"""Refresh missing finals and one current NBA moneyline slate. Does not retry the odds request."""

from __future__ import annotations

import json

from services.nba.refresh import refresh_slate


def main() -> int:
    summary = refresh_slate()
    print(json.dumps(summary.model_dump(mode="json"), indent=2))
    return 0 if summary.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
