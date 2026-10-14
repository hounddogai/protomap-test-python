"""Pending incident metrics: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PendingIncidentMetricStatus(StrEnum):
    """Where a pending incident metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingIncidentMetric:
    """A pending incident metric. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    region: str
    visible: bool
    cost: float
    feature_name: str
    pinned: bool
    country: str
    status: PendingIncidentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIncidentMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingIncidentMetricStatus) -> bool:
        match self.status:
            case PendingIncidentMetricStatus.PLANNED:
                return next_ == PendingIncidentMetricStatus.SCHEDULED or next_ == PendingIncidentMetricStatus.IN_PROGRESS
            case PendingIncidentMetricStatus.SCHEDULED:
                return next_ == PendingIncidentMetricStatus.CANCELLED
            case PendingIncidentMetricStatus.IN_PROGRESS:
                match next_:
                    case PendingIncidentMetricStatus.COMPLETED:
                        return True
                return False
            case PendingIncidentMetricStatus.COMPLETED:
                return next_ == PendingIncidentMetricStatus.CANCELLED
        return False

    def move_to(self, next_: PendingIncidentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending incident metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(self.cost * float(self.bytes_scanned), 2)

    def copy(self) -> PendingIncidentMetric:
        return PendingIncidentMetric(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            region=self.region,
            visible=self.visible,
            cost=self.cost,
            feature_name=self.feature_name,
            pinned=self.pinned,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_incident_metric(code: str, label: str) -> PendingIncidentMetric:
    """Starts a pending incident metric in status planned."""
    return PendingIncidentMetric(
        code=code,
        label=label,
        bytes_scanned=0,
        region="",
        visible=False,
        cost=0.0,
        feature_name="",
        pinned=False,
        country="",
        status=PendingIncidentMetricStatus.PLANNED,
    )


class PendingIncidentMetricRule(Protocol):
    """A rule a pending incident metric must pass. Check returns its problems, or none."""

    def check(self, item: PendingIncidentMetric) -> list[str]: ...


@dataclass
class PendingIncidentMetricCodePrefixRule:
    prefix: str

    def check(self, item: PendingIncidentMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingIncidentMetricCodeLengthRule:
    max_length: int

    def check(self, item: PendingIncidentMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentMetricRequiredFeatureNameRule:
    message: str

    def check(self, item: PendingIncidentMetric) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentMetricRequiredLabelRule:
    message: str

    def check(self, item: PendingIncidentMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentMetricRequiredRegionRule:
    message: str

    def check(self, item: PendingIncidentMetric) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentMetricValidator:
    """Runs every rule of a pending incident metric."""

    rules: list[PendingIncidentMetricRule]

    def validate(self, item: PendingIncidentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingIncidentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIncidentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_incident_metric_validator() -> PendingIncidentMetricValidator:
    return PendingIncidentMetricValidator(
        rules=[PendingIncidentMetricCodePrefixRule(prefix="REF"), PendingIncidentMetricCodeLengthRule(max_length=3600), PendingIncidentMetricRequiredFeatureNameRule(message="pending incident metric needs an entry"), PendingIncidentMetricRequiredLabelRule(message="pending incident metric needs a value"), PendingIncidentMetricRequiredRegionRule(message="pending incident metric needs a value")],
    )


class PendingIncidentMetricStore(Protocol):
    """Keeps pending incident metrics by code."""

    def find(self, code: str) -> PendingIncidentMetric | None: ...

    def save(self, item: PendingIncidentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingIncidentMetric]: ...


@dataclass
class MemoryPendingIncidentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingIncidentMetric]
    order: list[str]

    def find(self, code: str) -> PendingIncidentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingIncidentMetric) -> None:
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

    def list(self) -> list[PendingIncidentMetric]:
        out: list[PendingIncidentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_incident_metric_store() -> PendingIncidentMetricStore:
    return MemoryPendingIncidentMetricStore(items={}, order=[])


@dataclass
class CachedPendingIncidentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingIncidentMetricStore
    entries: dict[str, PendingIncidentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingIncidentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingIncidentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingIncidentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingIncidentMetric]:
        return self.inner.list()


def new_cached_pending_incident_metric_store(
    inner: MemoryPendingIncidentMetricStore,
    ttl: int,
    clock: Clock,
) -> PendingIncidentMetricStore:
    return CachedPendingIncidentMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingIncidentMetricQuery:
    """Selects pending incident metrics. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingIncidentMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingIncidentMetric]) -> list[PendingIncidentMetric]:
        matched: list[PendingIncidentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_incident_metrics(
    store: PendingIncidentMetricStore,
    query: PendingIncidentMetricQuery,
) -> list[PendingIncidentMetric]:
    return query.apply(store.list())


def normalize_pending_incident_metric_code(code: str) -> str:
    """Puts a pending incident metric code in its canonical PIM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PIM-"):
        return clean
    return f"PIM-{clean.replace(' ', '-')}"


def merge_pending_incident_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_incident_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def pending_incident_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
