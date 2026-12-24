"""Outside sources that the pipeline uses. Tests and the mock replace them."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass

from jobhelper.worker.sources.boards import BoardSearcher


def _polite_pause() -> float:
    return random.uniform(3, 6)  # noqa: S311 - not used for security


@dataclass
class Services:
    boards: BoardSearcher
    board_pause: Callable[[], float] = _polite_pause
