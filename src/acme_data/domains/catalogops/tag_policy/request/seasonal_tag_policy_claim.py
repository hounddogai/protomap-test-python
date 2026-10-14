"""Seasonal tag policy claims: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.steward_quota.scheduled_steward_threshold import (
    ScheduledStewardThreshold,
    scheduled_steward_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalTagPolicyClaimStatus(StrEnum):
    """Where a seasonal tag policy claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalTagPolicyClaim:
    """One seasonal tag policy claim, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    drift: float
    partition: str
    source: str
    model_id: str
    description: str
    status: SeasonalTagPolicyClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTagPolicyClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTagPolicyClaimStatus) -> bool:
        match self.status:
            case SeasonalTagPolicyClaimStatus.IDLE:
                return next_ == SeasonalTagPolicyClaimStatus.STOPPED
            case SeasonalTagPolicyClaimStatus.WARMING:
                return next_ == SeasonalTagPolicyClaimStatus.READY or next_ == SeasonalTagPolicyClaimStatus.STOPPED
            case SeasonalTagPolicyClaimStatus.READY:
                return next_ == SeasonalTagPolicyClaimStatus.DRAINING or next_ == SeasonalTagPolicyClaimStatus.STOPPED
            case SeasonalTagPolicyClaimStatus.DRAINING:
                return next_ == SeasonalTagPolicyClaimStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalTagPolicyClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal tag policy claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> SeasonalTagPolicyClaim:
        return SeasonalTagPolicyClaim(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            drift=self.drift,
            partition=self.partition,
            source=self.source,
            model_id=self.model_id,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_tag_policy_claim(code: str, name: str) -> SeasonalTagPolicyClaim:
    """Starts a seasonal tag policy claim in status idle."""
    return SeasonalTagPolicyClaim(
        code=code,
        name=name,
        dataset_id="",
        drift=0.0,
        partition="",
        source="",
        model_id="",
        description="",
        status=SeasonalTagPolicyClaimStatus.IDLE,
    )


class SeasonalTagPolicyClaimStore(Protocol):
    """Keeps seasonal tag policy claims by code."""

    def find(self, code: str) -> SeasonalTagPolicyClaim | None: ...

    def save(self, item: SeasonalTagPolicyClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTagPolicyClaim]: ...


@dataclass
class MemorySeasonalTagPolicyClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTagPolicyClaim]
    order: list[str]

    def find(self, code: str) -> SeasonalTagPolicyClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTagPolicyClaim) -> None:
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

    def list(self) -> list[SeasonalTagPolicyClaim]:
        out: list[SeasonalTagPolicyClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_tag_policy_claim_store() -> SeasonalTagPolicyClaimStore:
    return MemorySeasonalTagPolicyClaimStore(items={}, order=[])


@dataclass
class CachedSeasonalTagPolicyClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTagPolicyClaimStore
    entries: dict[str, SeasonalTagPolicyClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTagPolicyClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTagPolicyClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTagPolicyClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTagPolicyClaim]:
        return self.inner.list()


def new_cached_seasonal_tag_policy_claim_store(
    inner: MemorySeasonalTagPolicyClaimStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTagPolicyClaimStore:
    return CachedSeasonalTagPolicyClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalTagPolicyClaimQuery:
    """Selects seasonal tag policy claims. Empty fields match all."""

    source: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTagPolicyClaim) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTagPolicyClaim]) -> list[SeasonalTagPolicyClaim]:
        matched: list[SeasonalTagPolicyClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_tag_policy_claims(
    store: SeasonalTagPolicyClaimStore,
    query: SeasonalTagPolicyClaimQuery,
) -> list[SeasonalTagPolicyClaim]:
    return query.apply(store.list())


class SeasonalTagPolicyClaimAdjuster(Protocol):
    """One step of the seasonal tag policy claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTagPolicyClaim, value: float) -> float: ...


@dataclass
class CapSeasonalTagPolicyClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalTagPolicyClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalTagPolicyClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalTagPolicyClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalTagPolicyClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalTagPolicyClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalTagPolicyClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalTagPolicyClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalTagPolicyClaimEngine:
    """Runs the seasonal tag policy claim steps in order and keeps a trace of each."""

    steps: list[SeasonalTagPolicyClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalTagPolicyClaim) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SeasonalTagPolicyClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_tag_policy_claim_engine(flags: Registry) -> SeasonalTagPolicyClaimEngine:
    return SeasonalTagPolicyClaimEngine(
        steps=[CapSeasonalTagPolicyClaimAdjuster(cap=17287.0), TieredSeasonalTagPolicyClaimAdjuster(bounds=[2637.0, 4174.0], rates=[1.06, 0.97]), RoundingSeasonalTagPolicyClaimAdjuster(step=5.0), FlaggedSeasonalTagPolicyClaimAdjuster(flags=flags, flag="seasonal-tag-policy-claim-seasonal", percent=-9.0)],
        trace=[],
        floor=1.5,
        ceiling=56805.8,
    )


@dataclass
class SeasonalTagPolicyClaimView:
    """How screens and exports show a seasonal tag policy claim."""

    code: str
    name_text: str
    dataset_id: str
    drift: str
    partition_text: str
    source_text: str
    model_id: str
    description: str
    status_label: str


def to_seasonal_tag_policy_claim_view(item: SeasonalTagPolicyClaim) -> SeasonalTagPolicyClaimView:
    return SeasonalTagPolicyClaimView(
        code=truncate(item.code, 120),
        name_text=item.name,
        dataset_id=item.dataset_id,
        drift=format(item.drift, ".2f"),
        partition_text=item.partition,
        source_text=item.source,
        model_id=item.model_id,
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_tag_policy_claim_views(items: list[SeasonalTagPolicyClaim]) -> list[SeasonalTagPolicyClaimView]:
    views: list[SeasonalTagPolicyClaimView] = []
    for item in items:
        views.append(to_seasonal_tag_policy_claim_view(item))
    return views


def sum_seasonal_tag_policy_claim_view(view: SeasonalTagPolicyClaimView) -> float:
    parsed_drift = float(view.drift)
    return parsed_drift


def seasonal_tag_policy_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def seasonal_tag_policy_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48272.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48272.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_tag_policy_claim_code(code: str) -> str:
    """Puts a seasonal tag policy claim code in its canonical STPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STPC-"):
        return clean
    return f"STPC-{clean.replace(' ', '-')}"


def summarize_scheduled_steward_thresholds_for_claim(items: list[ScheduledStewardThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_tag_policy_claims_from_threshold(
    items: list[ScheduledStewardThreshold],
) -> list[SeasonalTagPolicyClaim]:
    out: list[SeasonalTagPolicyClaim] = []
    for item in items:
        derived = new_seasonal_tag_policy_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_seasonal_tag_policy_claim(item: SeasonalTagPolicyClaim) -> float:
    return scheduled_steward_threshold_weight(2, True)
