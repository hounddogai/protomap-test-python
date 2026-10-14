"""Pending mapping items: the record, its calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingMappingItemStatus(StrEnum):
    """Where a pending mapping item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingMappingItem:
    """The record of a pending mapping item and its current status."""

    code: str
    name: str
    locale: str
    starts_at: int
    ends_at: int
    created_at: int
    pinned: bool
    score: float
    margin: float
    status: PendingMappingItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMappingItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingMappingItemStatus) -> bool:
        match self.status:
            case PendingMappingItemStatus.PROPOSED:
                match next_:
                    case PendingMappingItemStatus.APPROVED | PendingMappingItemStatus.WITHDRAWN:
                        return True
                return False
            case PendingMappingItemStatus.APPROVED:
                match next_:
                    case PendingMappingItemStatus.REJECTED | PendingMappingItemStatus.WITHDRAWN:
                        return True
                return False
            case PendingMappingItemStatus.REJECTED:
                return next_ == PendingMappingItemStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingMappingItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending mapping item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(float(self.created_at) - float(self.ends_at), 2)

    def copy(self) -> PendingMappingItem:
        return PendingMappingItem(
            code=self.code,
            name=self.name,
            locale=self.locale,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            created_at=self.created_at,
            pinned=self.pinned,
            score=self.score,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_mapping_item(code: str, name: str) -> PendingMappingItem:
    """Starts a pending mapping item in status proposed."""
    return PendingMappingItem(
        code=code,
        name=name,
        locale="",
        starts_at=0,
        ends_at=0,
        created_at=0,
        pinned=False,
        score=0.0,
        margin=0.0,
        status=PendingMappingItemStatus.PROPOSED,
    )


class PendingMappingItemAdjuster(Protocol):
    """One step of the pending mapping item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingMappingItem, value: float) -> float: ...


@dataclass
class MinimumPendingMappingItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingMappingItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPendingMappingItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingMappingItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingMappingItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingMappingItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingMappingItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingMappingItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPendingMappingItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingMappingItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingMappingItemEngine:
    """Runs the pending mapping item steps in order and keeps a trace of each."""

    steps: list[PendingMappingItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingMappingItem) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[PendingMappingItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_mapping_item_engine(flags: Registry) -> PendingMappingItemEngine:
    return PendingMappingItemEngine(
        steps=[MinimumPendingMappingItemAdjuster(minimum=15.5), CapPendingMappingItemAdjuster(cap=25785.0), FlaggedPendingMappingItemAdjuster(flags=flags, flag="pending-mapping-item-primary", percent=-3.8), RoundingPendingMappingItemAdjuster(step=0.5), PercentPendingMappingItemAdjuster(percent=-23.3)],
        trace=[],
        floor=1.2,
        ceiling=50923.0,
    )


def merge_pending_mapping_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_mapping_item(score: float) -> str:
    """Names the band a pending mapping item score falls in."""
    if score < 31.9:
        return "critical"
    if score < 43.9:
        return "high"
    return "low"


def pending_mapping_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_pending_mapping_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-mapping-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
