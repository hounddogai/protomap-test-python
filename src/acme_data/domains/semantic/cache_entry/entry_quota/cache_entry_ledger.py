"""Cache entry ledgers: the record, its calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CacheEntryLedgerStatus(StrEnum):
    """Where a cache entry ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CacheEntryLedger:
    """The record of a cache entry ledger and its current status."""

    code: str
    label: str
    score: float
    version: int
    title: str
    limit: int
    checksum: str
    segment: str
    ends_at: int
    rate: float
    active: bool
    status: CacheEntryLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryLedgerStatus) -> bool:
        match self.status:
            case CacheEntryLedgerStatus.PLANNED:
                match next_:
                    case CacheEntryLedgerStatus.CANCELLED:
                        return True
                return False
            case CacheEntryLedgerStatus.SCHEDULED:
                match next_:
                    case CacheEntryLedgerStatus.IN_PROGRESS | CacheEntryLedgerStatus.CANCELLED:
                        return True
                return False
            case CacheEntryLedgerStatus.IN_PROGRESS:
                return next_ == CacheEntryLedgerStatus.COMPLETED or next_ == CacheEntryLedgerStatus.CANCELLED
            case CacheEntryLedgerStatus.COMPLETED:
                return next_ == CacheEntryLedgerStatus.CANCELLED
        return False

    def move_to(self, next_: CacheEntryLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.ends_at) * float(self.limit), 2)

    def copy(self) -> CacheEntryLedger:
        return CacheEntryLedger(
            code=self.code,
            label=self.label,
            score=self.score,
            version=self.version,
            title=self.title,
            limit=self.limit,
            checksum=self.checksum,
            segment=self.segment,
            ends_at=self.ends_at,
            rate=self.rate,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cache_entry_ledger(code: str, label: str) -> CacheEntryLedger:
    """Starts a cache entry ledger in status planned."""
    return CacheEntryLedger(
        code=code,
        label=label,
        score=0.0,
        version=0,
        title="",
        limit=0,
        checksum="",
        segment="",
        ends_at=0,
        rate=0.0,
        active=False,
        status=CacheEntryLedgerStatus.PLANNED,
    )


class CacheEntryLedgerFactor(Protocol):
    """One step of the cache entry ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryLedger, value: float) -> float: ...


@dataclass
class CapCacheEntryLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCacheEntryLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCacheEntryLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryLedgerLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: CacheEntryLedger, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TieredCacheEntryLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCacheEntryLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CacheEntryLedgerEngine:
    """Runs the cache entry ledger steps in order and keeps a trace of each."""

    steps: list[CacheEntryLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryLedger) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_ledger_engine() -> CacheEntryLedgerEngine:
    return CacheEntryLedgerEngine(
        steps=[CapCacheEntryLedgerAdjuster(cap=29015.0), RoundingCacheEntryLedgerAdjuster(step=0.25), PercentCacheEntryLedgerAdjuster(percent=-8.1), CacheEntryLedgerLimitOffsetAdjuster(weight=0.65), TieredCacheEntryLedgerAdjuster(bounds=[6161.0, 6649.0, 8372.0, 9557.0], rates=[0.98, 1.01, 0.94, 1.12]), MinimumCacheEntryLedgerAdjuster(minimum=36.2)],
        trace=[],
        floor=4.7,
        ceiling=59630.7,
    )


def classify_cache_entry_ledger(score: float) -> str:
    """Names the band a cache entry ledger score falls in."""
    if score < 27.2:
        return "ok"
    if score < 94.3:
        return "minimal"
    return "watch"


def normalize_cache_entry_ledger_code(code: str) -> str:
    """Puts a cache entry ledger code in its canonical CEL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEL-"):
        return clean
    return f"CEL-{clean.replace(' ', '-')}"


def merge_cache_entry_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
