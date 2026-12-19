"""Build or top up the MLB research dataset (src/services/mlb_dataset.py).

Usage (on the server; restartable, already-fetched games are skipped):
    docker compose exec -T -e PYTHONPATH=/app evaluation python scripts/build_mlb_dataset.py 2021 2022 2023 2024 2025 2026
"""

from __future__ import annotations

import asyncio
import sys

from src.services import mlb_dataset

if __name__ == "__main__":
    seasons = [int(s) for s in sys.argv[1:]] or [2025, 2026]
    print(asyncio.run(mlb_dataset.build(seasons)))
