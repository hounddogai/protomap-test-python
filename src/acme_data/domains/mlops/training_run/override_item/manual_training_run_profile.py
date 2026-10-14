"""Manual training run profiles: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.variance.default_deployment_agreement import (
    default_deployment_agreement_bucket,
)
from acme_data.domains.mlops.deployment.variance.fallback_deployment_schedule import FallbackDeploymentSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualTrainingRunProfileStatus(StrEnum):
    """Where a manual training run profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualTrainingRunProfile:
    """A manual training run profile. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    owner_team: str
    threshold: float
    expires_at: int
    grace_days: int
    sample_rate: float
    summary: str
    status: ManualTrainingRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTrainingRunProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualTrainingRunProfileStatus) -> bool:
        match self.status:
            case ManualTrainingRunProfileStatus.PROPOSED:
                return next_ == ManualTrainingRunProfileStatus.APPROVED
            case ManualTrainingRunProfileStatus.APPROVED:
                match next_:
                    case ManualTrainingRunProfileStatus.WITHDRAWN:
                        return True
                return False
            case ManualTrainingRunProfileStatus.REJECTED:
                return next_ == ManualTrainingRunProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualTrainingRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual training run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'manual training run profile'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.threshold - self.sample_rate, 2)

    def copy(self) -> ManualTrainingRunProfile:
        return ManualTrainingRunProfile(
            code=self.code,
            name=self.name,
            active=self.active,
            owner_team=self.owner_team,
            threshold=self.threshold,
            expires_at=self.expires_at,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_training_run_profile(code: str, name: str) -> ManualTrainingRunProfile:
    """Starts a manual training run profile in status proposed."""
    return ManualTrainingRunProfile(
        code=code,
        name=name,
        active=False,
        owner_team="",
        threshold=0.0,
        expires_at=0,
        grace_days=0,
        sample_rate=0.0,
        summary="",
        status=ManualTrainingRunProfileStatus.PROPOSED,
    )


class ManualTrainingRunProfileStore(Protocol):
    """Keeps manual training run profiles by code."""

    def find(self, code: str) -> ManualTrainingRunProfile | None: ...

    def save(self, item: ManualTrainingRunProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTrainingRunProfile]: ...


@dataclass
class MemoryManualTrainingRunProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTrainingRunProfile]
    order: list[str]

    def find(self, code: str) -> ManualTrainingRunProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTrainingRunProfile) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ManualTrainingRunProfile]:
        out: list[ManualTrainingRunProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_training_run_profile_store() -> ManualTrainingRunProfileStore:
    return MemoryManualTrainingRunProfileStore(items={}, order=[])


@dataclass
class CachedManualTrainingRunProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTrainingRunProfileStore
    entries: dict[str, ManualTrainingRunProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTrainingRunProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTrainingRunProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTrainingRunProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTrainingRunProfile]:
        return self.inner.list()


def new_cached_manual_training_run_profile_store(
    inner: MemoryManualTrainingRunProfileStore,
    ttl: int,
    clock: Clock,
) -> ManualTrainingRunProfileStore:
    return CachedManualTrainingRunProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTrainingRunProfileQuery:
    """Selects manual training run profiles. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTrainingRunProfile) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTrainingRunProfile]) -> list[ManualTrainingRunProfile]:
        matched: list[ManualTrainingRunProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_training_run_profiles(
    store: ManualTrainingRunProfileStore,
    query: ManualTrainingRunProfileQuery,
) -> list[ManualTrainingRunProfile]:
    return query.apply(store.list())


class ManualTrainingRunProfileAdjuster(Protocol):
    """One step of the manual training run profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTrainingRunProfile, value: float) -> float: ...


@dataclass
class RoundingManualTrainingRunProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualTrainingRunProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualTrainingRunProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualTrainingRunProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredManualTrainingRunProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualTrainingRunProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualTrainingRunProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualTrainingRunProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualTrainingRunProfileEngine:
    """Runs the manual training run profile steps in order and keeps a trace of each."""

    steps: list[ManualTrainingRunProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualTrainingRunProfile) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualTrainingRunProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_training_run_profile_engine(flags: Registry) -> ManualTrainingRunProfileEngine:
    return ManualTrainingRunProfileEngine(
        steps=[RoundingManualTrainingRunProfileAdjuster(step=0.25), CapManualTrainingRunProfileAdjuster(cap=5176.0), TieredManualTrainingRunProfileAdjuster(bounds=[2087.0, 5611.0, 7623.0, 8835.0], rates=[1.07, 1.03, 1.14, 1.01]), FlaggedManualTrainingRunProfileAdjuster(flags=flags, flag="manual-training-run-profile-global", percent=2.0)],
        trace=[],
        floor=1.4,
        ceiling=79883.2,
    )


def probe_manual_training_run_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-training-run-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_training_run_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46430.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46430.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_deployment_schedules_for_profile(
    items: list[FallbackDeploymentSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_manual_training_run_profiles_from_schedule(
    items: list[FallbackDeploymentSchedule],
) -> list[ManualTrainingRunProfile]:
    out: list[ManualTrainingRunProfile] = []
    for item in items:
        derived = new_manual_training_run_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_manual_training_run_profile(item: ManualTrainingRunProfile) -> str:
    return default_deployment_agreement_bucket(item.weighted_volume())
