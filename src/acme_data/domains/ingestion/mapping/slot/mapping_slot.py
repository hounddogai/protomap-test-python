"""Mapping slots: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.adjustment.batched_throttle_variance import BatchedThrottleVariance
from acme_data.domains.ingestion.throttle.adjustment.throttle_adjustment import classify_throttle_adjustment
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MappingSlotStatus(StrEnum):
    """Where a mapping slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MappingSlot:
    """One mapping slot, with what the planners need to act on it."""

    code: str
    title: str
    active: bool
    expires_at: int
    category: str
    weight: float
    rate: float
    reviewer: str
    country: str
    pinned: bool
    status: MappingSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MappingSlotStatus) -> bool:
        match self.status:
            case MappingSlotStatus.NEW:
                return next_ == MappingSlotStatus.QUEUED
            case MappingSlotStatus.QUEUED:
                return next_ == MappingSlotStatus.DONE
            case MappingSlotStatus.RUNNING:
                match next_:
                    case MappingSlotStatus.DONE | MappingSlotStatus.FAILED:
                        return True
                return False
            case MappingSlotStatus.DONE:
                match next_:
                    case MappingSlotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'mapping slot'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.expires_at) - self.weight, 2)

    def copy(self) -> MappingSlot:
        return MappingSlot(
            code=self.code,
            title=self.title,
            active=self.active,
            expires_at=self.expires_at,
            category=self.category,
            weight=self.weight,
            rate=self.rate,
            reviewer=self.reviewer,
            country=self.country,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_mapping_slot(code: str, title: str) -> MappingSlot:
    """Starts a mapping slot in status new."""
    return MappingSlot(
        code=code,
        title=title,
        active=False,
        expires_at=0,
        category="",
        weight=0.0,
        rate=0.0,
        reviewer="",
        country="",
        pinned=False,
        status=MappingSlotStatus.NEW,
    )


class MappingSlotModifier(Protocol):
    """One step of the mapping slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingSlot, value: float) -> float: ...


@dataclass
class CapMappingSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredMappingSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMappingSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMappingSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryMappingSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: MappingSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MappingSlotEngine:
    """Runs the mapping slot steps in order and keeps a trace of each."""

    steps: list[MappingSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MappingSlot) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_mapping_slot_engine() -> MappingSlotEngine:
    return MappingSlotEngine(
        steps=[CapMappingSlotAdjuster(cap=46392.0), TieredMappingSlotAdjuster(bounds=[2385.0, 8654.0], rates=[1.03, 1.07]), RoundingMappingSlotAdjuster(step=0.5), MinimumMappingSlotAdjuster(minimum=32.3), CategoryMappingSlotAdjuster(factors={"central": 1.06})],
        trace=[],
        floor=4.8,
        ceiling=65390.6,
    )


def mapping_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_mapping_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_mapping_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_throttle_variances_for_slot(items: list[BatchedThrottleVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_mapping_slots_from_variance(items: list[BatchedThrottleVariance]) -> list[MappingSlot]:
    out: list[MappingSlot] = []
    for item in items:
        derived = new_mapping_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_mapping_slot(item: MappingSlot) -> str:
    return classify_throttle_adjustment(item.projected_total())
