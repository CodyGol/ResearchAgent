"""Print the chronological NBA probability report for the recorded results extract."""

from pathlib import Path

from services.nba.evaluate import evaluate_models
from services.nba.results import load_result_file


def main() -> None:
    path = Path(__file__).resolve().parents[1] / "data" / "nba" / "bref_completed_games.json"
    parsed = load_result_file(path)
    if parsed.rejections:
        raise SystemExit(f"{len(parsed.rejections)} result rows failed validation")
    print(evaluate_models(parsed.games).model_dump_json(indent=2))


if __name__ == "__main__":
    main()
