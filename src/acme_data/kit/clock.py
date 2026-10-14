"""Clocks, so code that reads the time can be tested."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol


class Clock(Protocol):
    """Clock tells the current time in Unix seconds."""

    def now(self) -> int: ...


@dataclass
class SystemClock:
    """SystemClock reads the wall clock."""

    def now(self) -> int:
        return int(time.time())


@dataclass
class FixedClock:
    """FixedClock always tells the same time."""

    at: int

    def now(self) -> int:
        return self.at


@dataclass
class OffsetClock:
    """OffsetClock runs ahead of (or behind) another clock by a fixed number of seconds."""

    base: Clock
    offset: int

    def now(self) -> int:
        return self.base.now() + self.offset


@dataclass
class StepClock:
    """StepClock advances by step seconds every time it is read."""

    current: int
    step: int

    def now(self) -> int:
        at = self.current
        self.current = self.current + self.step
        return at


def system() -> Clock:
    return SystemClock()
