"""Default classification claims: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.preference.certification_assignment import CertificationAssignment
from acme_data.domains.catalogops.certification.preference.primary_certification_policy import (
    classify_primary_certification_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultClassificationClaimStatus(StrEnum):
    """Where a default classification claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultClassificationClaim:
    """A default classification claim as the classification team keeps it."""

    code: str
    title: str
    visible: bool
    label: str
    budget: float
    currency: str
    bytes_scanned: int
    starts_at: int
    status: DefaultClassificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationClaimStatus) -> bool:
        match self.status:
            case DefaultClassificationClaimStatus.IDLE:
                match next_:
                    case DefaultClassificationClaimStatus.DRAINING | DefaultClassificationClaimStatus.STOPPED:
                        return True
                return False
            case DefaultClassificationClaimStatus.WARMING:
                return next_ == DefaultClassificationClaimStatus.DRAINING
            case DefaultClassificationClaimStatus.READY:
                return next_ == DefaultClassificationClaimStatus.DRAINING or next_ == DefaultClassificationClaimStatus.STOPPED
            case DefaultClassificationClaimStatus.DRAINING:
                match next_:
                    case DefaultClassificationClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultClassificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.starts_at) - float(self.bytes_scanned), 2)

    def copy(self) -> DefaultClassificationClaim:
        return DefaultClassificationClaim(
            code=self.code,
            title=self.title,
            visible=self.visible,
            label=self.label,
            budget=self.budget,
            currency=self.currency,
            bytes_scanned=self.bytes_scanned,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_classification_claim(code: str, title: str) -> DefaultClassificationClaim:
    """Starts a default classification claim in status idle."""
    return DefaultClassificationClaim(
        code=code,
        title=title,
        visible=False,
        label="",
        budget=0.0,
        currency="",
        bytes_scanned=0,
        starts_at=0,
        status=DefaultClassificationClaimStatus.IDLE,
    )


class DefaultClassificationClaimStore(Protocol):
    """Keeps default classification claims by code."""

    def find(self, code: str) -> DefaultClassificationClaim | None: ...

    def save(self, item: DefaultClassificationClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultClassificationClaim]: ...


@dataclass
class MemoryDefaultClassificationClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultClassificationClaim]
    order: list[str]

    def find(self, code: str) -> DefaultClassificationClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultClassificationClaim) -> None:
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

    def list(self) -> list[DefaultClassificationClaim]:
        out: list[DefaultClassificationClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_classification_claim_store() -> DefaultClassificationClaimStore:
    return MemoryDefaultClassificationClaimStore(items={}, order=[])


@dataclass
class CachedDefaultClassificationClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultClassificationClaimStore
    entries: dict[str, DefaultClassificationClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultClassificationClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultClassificationClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultClassificationClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultClassificationClaim]:
        return self.inner.list()


def new_cached_default_classification_claim_store(
    inner: MemoryDefaultClassificationClaimStore,
    ttl: int,
    clock: Clock,
) -> DefaultClassificationClaimStore:
    return CachedDefaultClassificationClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultClassificationClaimQuery:
    """Selects default classification claims. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultClassificationClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultClassificationClaim]) -> list[DefaultClassificationClaim]:
        matched: list[DefaultClassificationClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_classification_claims(
    store: DefaultClassificationClaimStore,
    query: DefaultClassificationClaimQuery,
) -> list[DefaultClassificationClaim]:
    return query.apply(store.list())


class DefaultClassificationClaimStep(Protocol):
    """One step of the default classification claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultClassificationClaim, value: float) -> float: ...


@dataclass
class CapDefaultClassificationClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultClassificationClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultClassificationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultClassificationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultClassificationClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultClassificationClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultClassificationClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultClassificationClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultClassificationClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultClassificationClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultClassificationClaimEngine:
    """Runs the default classification claim steps in order and keeps a trace of each."""

    steps: list[DefaultClassificationClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultClassificationClaim) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultClassificationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_classification_claim_engine(flags: Registry) -> DefaultClassificationClaimEngine:
    return DefaultClassificationClaimEngine(
        steps=[CapDefaultClassificationClaimAdjuster(cap=44443.0), FlaggedDefaultClassificationClaimAdjuster(flags=flags, flag="default-classification-claim-lenient", percent=9.8), TieredDefaultClassificationClaimAdjuster(bounds=[415.0, 1621.0, 9641.0], rates=[1.04, 1.1, 1.09]), PercentDefaultClassificationClaimAdjuster(percent=-15.8), RoundingDefaultClassificationClaimAdjuster(step=0.5)],
        trace=[],
        floor=4.3,
        ceiling=84063.0,
    )


@dataclass
class DefaultClassificationClaimView:
    """How screens and exports show a default classification claim."""

    code_text: str
    title: str
    visible: str
    label: str
    budget_text: str
    currency: str
    bytes_scanned: str
    starts_at: str
    status_label: str


def to_default_classification_claim_view(item: DefaultClassificationClaim) -> DefaultClassificationClaimView:
    return DefaultClassificationClaimView(
        code_text=item.code,
        title=truncate(item.title, 120),
        visible=f"{item.visible}",
        label=item.label,
        budget_text=format(item.budget, ".2f"),
        currency=item.currency,
        bytes_scanned=str(item.bytes_scanned),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_classification_claim_views(
    items: list[DefaultClassificationClaim],
) -> list[DefaultClassificationClaimView]:
    views: list[DefaultClassificationClaimView] = []
    for item in items:
        views.append(to_default_classification_claim_view(item))
    return views


def sum_default_classification_claim_view(view: DefaultClassificationClaimView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_starts_at = int(view.starts_at)
    return parsed_budget + float(parsed_bytes_scanned) + float(parsed_starts_at)


def classify_default_classification_claim(score: float) -> str:
    """Names the band a default classification claim score falls in."""
    if score < 18.1:
        return "minimal"
    if score < 27.4:
        return "critical"
    return "watch"


def default_classification_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_certification_assignments_for_claim(items: list[CertificationAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_classification_claims_from_assignment(
    items: list[CertificationAssignment],
) -> list[DefaultClassificationClaim]:
    out: list[DefaultClassificationClaim] = []
    for item in items:
        derived = new_default_classification_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_default_classification_claim(item: DefaultClassificationClaim) -> str:
    return classify_primary_certification_policy(item.adjusted_volume())
