"""Walk-forward splits by whole season, so rows from one game never land on both sides."""

from collections.abc import Iterable
from dataclasses import dataclass

MIN_TRAIN_SEASONS = 2


@dataclass(frozen=True)
class Split:
    """Fit on ``train``, calibrate on the season after it, and predict the one after that."""

    train: tuple[int, ...]
    calibrate: int
    test: int


def split_for(seasons: Iterable[int], test: int) -> Split:
    """Return the split that predicts ``test`` using only the ``seasons`` before it."""
    earlier = sorted({s for s in seasons if s < test})
    if len(earlier) <= MIN_TRAIN_SEASONS or earlier[-1] != test - 1:
        raise ValueError(
            f"predicting {test} needs the season before it and at least "
            f"{MIN_TRAIN_SEASONS} more; found {earlier}"
        )
    return Split(tuple(earlier[:-1]), earlier[-1], test)


def walk_forward(seasons: Iterable[int]) -> list[Split]:
    """Return one split per season that has enough earlier seasons."""
    ordered = sorted(set(seasons))
    return [split_for(ordered, test) for test in ordered[MIN_TRAIN_SEASONS + 1 :]]
