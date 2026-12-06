"""Regression tests for Docker deployment packaging."""

from pathlib import Path


def test_dockerfile_includes_runtime_packages():
    """Phase 2D modules must be present in the production image."""
    dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
    content = dockerfile.read_text()
    assert "COPY services/" in content
    assert "COPY domain/" in content
    assert "research-client/" not in content


def test_dockerfile_ships_static_nba_data_but_not_the_journal():
    root = Path(__file__).resolve().parents[1]
    content = (root / "Dockerfile").read_text()
    assert "COPY data/nba/bref_completed_games.json ./data/nba/bref_completed_games.json" in content
    assert "COPY data/nba/nba_com_games_schedule.json ./data/nba/nba_com_games_schedule.json" in content
    copies = [line for line in content.splitlines() if line.startswith("COPY ")]
    assert not any("prospective" in line for line in copies)
    assert not any(line.strip() in {"COPY data/ ./data/", "COPY . ."} for line in copies)
    assert "data/nba/prospective/" in (root / ".dockerignore").read_text()
