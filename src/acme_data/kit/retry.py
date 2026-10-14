"""Retry policies with pluggable backoff."""

from __future__ import annotations

import zlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class Backoff(Protocol):
    """Backoff says how many milliseconds to wait before the next attempt."""

    def delay(self, attempt: int) -> int: ...


@dataclass
class ConstantBackoff:
    millis: int

    def delay(self, attempt: int) -> int:
        return self.millis


@dataclass
class LinearBackoff:
    step: int
    cap: int

    def delay(self, attempt: int) -> int:
        return min(self.step * (attempt + 1), self.cap)


@dataclass
class ExponentialBackoff:
    base: int
    factor: float
    cap: int

    def delay(self, attempt: int) -> int:
        delay = float(self.base)
        for _ in range(attempt):
            delay = delay * self.factor
        return min(int(delay), self.cap)


@dataclass
class JitterBackoff:
    """JitterBackoff spreads another backoff's delays by a stable pseudo-random amount."""

    inner: Backoff
    spread: int
    salt: str

    def delay(self, attempt: int) -> int:
        base = self.inner.delay(attempt)
        if self.spread <= 0:
            return base
        noise = zlib.crc32(f"{self.salt}:{attempt}".encode()) % self.spread
        return base + noise


@dataclass
class Policy:
    """Policy retries an operation up to attempts times."""

    attempts: int
    backoff: Backoff

    def run(self, op: Callable[[int], bool]) -> int:
        """Calls op until it succeeds and returns how many attempts it took."""
        waited = 0
        for attempt in range(self.attempts):
            if op(attempt):
                return attempt + 1
            waited += self.backoff.delay(attempt)
        raise ValueError(f"gave up after {self.attempts} attempts and {waited} ms")

    def total_delay(self) -> int:
        total = 0
        for attempt in range(self.attempts):
            total += self.backoff.delay(attempt)
        return total


def default_policy(salt: str) -> Policy:
    return Policy(
        attempts=5,
        backoff=JitterBackoff(inner=ExponentialBackoff(base=100, factor=2.0, cap=5000), spread=50, salt=salt),
    )
