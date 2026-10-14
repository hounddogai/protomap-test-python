"""Strict deployment summaries: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class StrictDeploymentSummaryStatus(StrEnum):
    """Where a strict deployment summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictDeploymentSummary:
    """The record of a strict deployment summary and its current status."""

    code: str
    name: str
    archived: bool
    rate: float
    contact_email: str
    dataset_id: str
    feature_name: str
    updated_at: int
    capacity: int
    phone: str
    drift: float
    status: StrictDeploymentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeploymentSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictDeploymentSummaryStatus) -> bool:
        match self.status:
            case StrictDeploymentSummaryStatus.NEW:
                return next_ == StrictDeploymentSummaryStatus.DONE or next_ == StrictDeploymentSummaryStatus.FAILED
            case StrictDeploymentSummaryStatus.QUEUED:
                match next_:
                    case StrictDeploymentSummaryStatus.DONE:
                        return True
                return False
            case StrictDeploymentSummaryStatus.RUNNING:
                return next_ == StrictDeploymentSummaryStatus.DONE or next_ == StrictDeploymentSummaryStatus.FAILED
            case StrictDeploymentSummaryStatus.DONE:
                match next_:
                    case StrictDeploymentSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDeploymentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict deployment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'strict deployment summary'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.drift * self.rate, 2)

    def copy(self) -> StrictDeploymentSummary:
        return StrictDeploymentSummary(
            code=self.code,
            name=self.name,
            archived=self.archived,
            rate=self.rate,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            updated_at=self.updated_at,
            capacity=self.capacity,
            phone=self.phone,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_deployment_summary(code: str, name: str) -> StrictDeploymentSummary:
    """Starts a strict deployment summary in status new."""
    return StrictDeploymentSummary(
        code=code,
        name=name,
        archived=False,
        rate=0.0,
        contact_email="",
        dataset_id="",
        feature_name="",
        updated_at=0,
        capacity=0,
        phone="",
        drift=0.0,
        status=StrictDeploymentSummaryStatus.NEW,
    )


class StrictDeploymentSummaryRule(Protocol):
    """A rule a strict deployment summary must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeploymentSummary) -> list[str]: ...


@dataclass
class StrictDeploymentSummaryRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictDeploymentSummary) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class StrictDeploymentSummaryAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: StrictDeploymentSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is unknown"]
        return []


@dataclass
class StrictDeploymentSummaryRequiredContactEmailRule:
    message: str

    def check(self, item: StrictDeploymentSummary) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeploymentSummaryValidator:
    """Runs every rule of a strict deployment summary."""

    rules: list[StrictDeploymentSummaryRule]

    def validate(self, item: StrictDeploymentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDeploymentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeploymentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_deployment_summary_validator() -> StrictDeploymentSummaryValidator:
    return StrictDeploymentSummaryValidator(
        rules=[StrictDeploymentSummaryRateRangeRule(min=6.4, max=4691.6), StrictDeploymentSummaryAllowedDatasetIdRule(allowed=["legacy", "capped", "adaptive"]), StrictDeploymentSummaryRequiredContactEmailRule(message="strict deployment summary needs this field")],
    )


class StrictDeploymentSummaryStore(Protocol):
    """Keeps strict deployment summaries by code."""

    def find(self, code: str) -> StrictDeploymentSummary | None: ...

    def save(self, item: StrictDeploymentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDeploymentSummary]: ...


@dataclass
class MemoryStrictDeploymentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDeploymentSummary]
    order: list[str]

    def find(self, code: str) -> StrictDeploymentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDeploymentSummary) -> None:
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

    def list(self) -> list[StrictDeploymentSummary]:
        out: list[StrictDeploymentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_deployment_summary_store() -> StrictDeploymentSummaryStore:
    return MemoryStrictDeploymentSummaryStore(items={}, order=[])


@dataclass
class CachedStrictDeploymentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDeploymentSummaryStore
    entries: dict[str, StrictDeploymentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDeploymentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDeploymentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDeploymentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDeploymentSummary]:
        return self.inner.list()


def new_cached_strict_deployment_summary_store(
    inner: MemoryStrictDeploymentSummaryStore,
    ttl: int,
    clock: Clock,
) -> StrictDeploymentSummaryStore:
    return CachedStrictDeploymentSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDeploymentSummaryQuery:
    """Selects strict deployment summaries. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDeploymentSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDeploymentSummary]) -> list[StrictDeploymentSummary]:
        matched: list[StrictDeploymentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_deployment_summaries(
    store: StrictDeploymentSummaryStore,
    query: StrictDeploymentSummaryQuery,
) -> list[StrictDeploymentSummary]:
    return query.apply(store.list())


@dataclass
class StrictDeploymentSummaryView:
    """How screens and exports show a strict deployment summary."""

    code: str
    name: str
    archived: str
    rate: str
    contact_email: str
    dataset_id_text: str
    feature_name_text: str
    updated_at_text: str
    capacity: str
    phone: str
    drift: str
    status_label: str


def to_strict_deployment_summary_view(item: StrictDeploymentSummary) -> StrictDeploymentSummaryView:
    return StrictDeploymentSummaryView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 80),
        archived=f"{item.archived}",
        rate=format(item.rate, ".2f"),
        contact_email=item.contact_email,
        dataset_id_text=item.dataset_id,
        feature_name_text=item.feature_name,
        updated_at_text=str(item.updated_at),
        capacity=str(item.capacity),
        phone=truncate(item.phone, 120),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_deployment_summary_views(items: list[StrictDeploymentSummary]) -> list[StrictDeploymentSummaryView]:
    views: list[StrictDeploymentSummaryView] = []
    for item in items:
        views.append(to_strict_deployment_summary_view(item))
    return views


def sum_strict_deployment_summary_view(view: StrictDeploymentSummaryView) -> float:
    parsed_rate = float(view.rate)
    parsed_updated_at = int(view.updated_at_text)
    parsed_capacity = int(view.capacity)
    return parsed_rate + float(parsed_updated_at) + float(parsed_capacity)


def strict_deployment_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_strict_deployment_summary_code(code: str) -> str:
    """Puts a strict deployment summary code in its canonical SDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDS-"):
        return clean
    return f"SDS-{clean.replace(' ', '-')}"


def classify_strict_deployment_summary(score: float) -> str:
    """Names the band a strict deployment summary score falls in."""
    if score < 28.0:
        return "high"
    if score < 78.9:
        return "medium"
    if score < 86.4:
        return "critical"
    if score < 88.9:
        return "minimal"
    return "watch"
