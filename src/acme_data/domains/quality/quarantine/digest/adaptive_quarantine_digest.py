"""Adaptive quarantine digests: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveQuarantineDigestStatus(StrEnum):
    """Where a adaptive quarantine digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveQuarantineDigest:
    """A adaptive quarantine digest. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    active: bool
    name: str
    status: AdaptiveQuarantineDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQuarantineDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQuarantineDigestStatus) -> bool:
        match self.status:
            case AdaptiveQuarantineDigestStatus.OPEN:
                return next_ == AdaptiveQuarantineDigestStatus.REOPENED or next_ == AdaptiveQuarantineDigestStatus.ARCHIVED
            case AdaptiveQuarantineDigestStatus.IN_REVIEW:
                match next_:
                    case AdaptiveQuarantineDigestStatus.RESOLVED | AdaptiveQuarantineDigestStatus.REOPENED:
                        return True
                return False
            case AdaptiveQuarantineDigestStatus.RESOLVED:
                match next_:
                    case AdaptiveQuarantineDigestStatus.REOPENED | AdaptiveQuarantineDigestStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveQuarantineDigestStatus.REOPENED:
                match next_:
                    case AdaptiveQuarantineDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveQuarantineDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive quarantine digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> AdaptiveQuarantineDigest:
        return AdaptiveQuarantineDigest(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            active=self.active,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_quarantine_digest(code: str, title: str) -> AdaptiveQuarantineDigest:
    """Starts a adaptive quarantine digest in status open."""
    return AdaptiveQuarantineDigest(
        code=code,
        title=title,
        threshold=0.0,
        active=False,
        name="",
        status=AdaptiveQuarantineDigestStatus.OPEN,
    )


class AdaptiveQuarantineDigestStore(Protocol):
    """Keeps adaptive quarantine digests by code."""

    def find(self, code: str) -> AdaptiveQuarantineDigest | None: ...

    def save(self, item: AdaptiveQuarantineDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQuarantineDigest]: ...


@dataclass
class MemoryAdaptiveQuarantineDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQuarantineDigest]
    order: list[str]

    def find(self, code: str) -> AdaptiveQuarantineDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQuarantineDigest) -> None:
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

    def list(self) -> list[AdaptiveQuarantineDigest]:
        out: list[AdaptiveQuarantineDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_quarantine_digest_store() -> AdaptiveQuarantineDigestStore:
    return MemoryAdaptiveQuarantineDigestStore(items={}, order=[])


@dataclass
class CachedAdaptiveQuarantineDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQuarantineDigestStore
    entries: dict[str, AdaptiveQuarantineDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQuarantineDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQuarantineDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQuarantineDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQuarantineDigest]:
        return self.inner.list()


def new_cached_adaptive_quarantine_digest_store(
    inner: MemoryAdaptiveQuarantineDigestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQuarantineDigestStore:
    return CachedAdaptiveQuarantineDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQuarantineDigestQuery:
    """Selects adaptive quarantine digests. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQuarantineDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQuarantineDigest]) -> list[AdaptiveQuarantineDigest]:
        matched: list[AdaptiveQuarantineDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_quarantine_digests(
    store: AdaptiveQuarantineDigestStore,
    query: AdaptiveQuarantineDigestQuery,
) -> list[AdaptiveQuarantineDigest]:
    return query.apply(store.list())


class AdaptiveQuarantineDigestFactor(Protocol):
    """One step of the adaptive quarantine digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQuarantineDigest, value: float) -> float: ...


@dataclass
class TieredAdaptiveQuarantineDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveQuarantineDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleAdaptiveQuarantineDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveQuarantineDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveQuarantineDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveQuarantineDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveQuarantineDigestEngine:
    """Runs the adaptive quarantine digest steps in order and keeps a trace of each."""

    steps: list[AdaptiveQuarantineDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveQuarantineDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveQuarantineDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_quarantine_digest_engine() -> AdaptiveQuarantineDigestEngine:
    return AdaptiveQuarantineDigestEngine(
        steps=[TieredAdaptiveQuarantineDigestAdjuster(bounds=[2509.0, 5114.0, 5927.0, 9711.0], rates=[1.02, 1.17, 1.03, 0.89]), TitleAdaptiveQuarantineDigestAdjuster(factors={"east": 1.39, "north": 0.87}), PercentAdaptiveQuarantineDigestAdjuster(percent=-13.1)],
        trace=[],
        floor=0.1,
        ceiling=25757.8,
    )


@dataclass
class AdaptiveQuarantineDigestView:
    """How screens and exports show a adaptive quarantine digest."""

    code: str
    title_text: str
    threshold: str
    active_text: str
    name: str
    status_label: str


def to_adaptive_quarantine_digest_view(item: AdaptiveQuarantineDigest) -> AdaptiveQuarantineDigestView:
    return AdaptiveQuarantineDigestView(
        code=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        active_text=f"{item.active}",
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_quarantine_digest_views(
    items: list[AdaptiveQuarantineDigest],
) -> list[AdaptiveQuarantineDigestView]:
    views: list[AdaptiveQuarantineDigestView] = []
    for item in items:
        views.append(to_adaptive_quarantine_digest_view(item))
    return views


def sum_adaptive_quarantine_digest_view(view: AdaptiveQuarantineDigestView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


def probe_adaptive_quarantine_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-quarantine-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_quarantine_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71491.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71491.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_adaptive_quarantine_digest_code(code: str) -> str:
    """Puts a adaptive quarantine digest code in its canonical AQD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AQD-"):
        return clean
    return f"AQD-{clean.replace(' ', '-')}"


def adaptive_quarantine_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
