"""Sync run profiles: the record, its calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class SyncRunProfileStatus(StrEnum):
    """Where a sync run profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunProfile:
    """A sync run profile. Its code is unique within a tenant."""

    code: str
    label: str
    attributes: dict[str, str]
    freshness_hours: int
    priority: int
    ends_at: int
    source: str
    maximum: float
    amount: float
    model_id: str
    status: SyncRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunProfileStatus) -> bool:
        match self.status:
            case SyncRunProfileStatus.PROPOSED:
                return next_ == SyncRunProfileStatus.REJECTED or next_ == SyncRunProfileStatus.WITHDRAWN
            case SyncRunProfileStatus.APPROVED:
                return next_ == SyncRunProfileStatus.WITHDRAWN
            case SyncRunProfileStatus.REJECTED:
                return next_ == SyncRunProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'sync run profile'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.amount * float(self.priority), 2)

    def copy(self) -> SyncRunProfile:
        return SyncRunProfile(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            ends_at=self.ends_at,
            source=self.source,
            maximum=self.maximum,
            amount=self.amount,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_sync_run_profile(code: str, label: str) -> SyncRunProfile:
    """Starts a sync run profile in status proposed."""
    return SyncRunProfile(
        code=code,
        label=label,
        attributes={},
        freshness_hours=0,
        priority=0,
        ends_at=0,
        source="",
        maximum=0.0,
        amount=0.0,
        model_id="",
        status=SyncRunProfileStatus.PROPOSED,
    )


class SyncRunProfileAdjuster(Protocol):
    """One step of the sync run profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunProfile, value: float) -> float: ...


@dataclass
class TieredSyncRunProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSyncRunProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceSyncRunProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SyncRunProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunProfileEngine:
    """Runs the sync run profile steps in order and keeps a trace of each."""

    steps: list[SyncRunProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SyncRunProfile) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_sync_run_profile_engine(flags: Registry) -> SyncRunProfileEngine:
    return SyncRunProfileEngine(
        steps=[TieredSyncRunProfileAdjuster(bounds=[2239.0, 3452.0, 9345.0], rates=[0.86, 1.11, 1.2]), FlaggedSyncRunProfileAdjuster(flags=flags, flag="sync-run-profile-default", percent=-4.8), CapSyncRunProfileAdjuster(cap=14668.0), SourceSyncRunProfileAdjuster(factors={"online": 1.27, "central": 1.34})],
        trace=[],
        floor=3.5,
        ceiling=24528.5,
    )


def normalize_sync_run_profile_code(code: str) -> str:
    """Puts a sync run profile code in its canonical SRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRP-"):
        return clean
    return f"SRP-{clean.replace(' ', '-')}"


def sync_run_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
