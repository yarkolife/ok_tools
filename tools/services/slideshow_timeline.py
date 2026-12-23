"""When each slide of a slideshow is shown, and how long the video is.

The render, the length shown in the editor and the player in the browser all
use this one calculation, so they cannot disagree.
"""

from dataclasses import dataclass
from typing import Optional
from typing import Sequence


# Keeps rounding errors from adding a slide at the end.
_TOLERANCE = 0.001


@dataclass(frozen=True)
class Shown:
    """One appearance of a slide; ``index`` is its place in the slideshow."""

    index: int
    start: float
    seconds: float
    transition: float  # seconds it overlaps with the slide before it

    @property
    def end(self) -> float:
        """Second at which the slide is gone."""
        return self.start + self.seconds


@dataclass(frozen=True)
class Timeline:
    """All appearances in order and the length of the video."""

    items: tuple[Shown, ...]
    seconds: float

    def part(self, index: int, limit: float) -> Optional['Timeline']:
        """At most ``limit`` seconds from the first appearance of a slide.

        The slide starts without its transition. None if it is never shown.
        """
        first = next((n for n, item in enumerate(self.items) if item.index == index), None)
        if first is None:
            return None
        offset = self.items[first].start
        seconds = min(limit, self.seconds - offset)
        items = []
        for number, item in enumerate(self.items[first:]):
            start = item.start - offset
            if number and start >= seconds - _TOLERANCE:
                break
            items.append(Shown(
                item.index, start, min(item.seconds, seconds - start), item.transition if number else 0.0))
        return Timeline(tuple(items), seconds)

    def start_of(self, index: int) -> Optional[float]:
        """Second at which a slide appears first."""
        return next((item.start for item in self.items if item.index == index), None)


def build_timeline(
        durations: Sequence[float], transition: float, until: Optional[float] = None) -> Timeline:
    """Place slides one after the other.

    Neighbouring slides overlap during a transition, which is at most half as
    long as the shorter of the two. Without ``until`` every slide is shown
    once. With it (the length of the music) the slides repeat until it is
    reached, and the last one ends exactly there.
    """
    if not durations:
        return Timeline((), 0.0)
    items = []
    end = 0.0
    number = 0
    while number < len(durations) if until is None else not items or end < until - _TOLERANCE:
        index = number % len(durations)
        seconds = float(durations[index])
        overlap = 0.0
        if items:
            overlap = max(0.0, min(float(transition), seconds / 2, items[-1].seconds / 2))
        items.append(Shown(index, end - overlap, seconds, overlap))
        end = items[-1].end
        number += 1
    if until is not None:
        last = items[-1]
        items[-1] = Shown(last.index, last.start, max(0.0, until - last.start), last.transition)
        end = until
    return Timeline(tuple(items), end)
