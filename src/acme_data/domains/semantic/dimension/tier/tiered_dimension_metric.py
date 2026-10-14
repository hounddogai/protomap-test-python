"""Tiered dimension metrics: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredDimensionMetricStatus(StrEnum):
    """Where a tiered dimension metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredDimensionMetric:
    """A tiered dimension metric as the dimension team keeps it."""

    code: str
    label: str
    created_at: int
    priority: int
    sample_rate: float
    ceiling: float
    external_ref: str
    description: str
    rate: float
    attributes: dict[str, str]
    status: TieredDimensionMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDimensionMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredDimensionMetricStatus) -> bool:
        match self.status:
            case TieredDimensionMetricStatus.REQUESTED:
                match next_:
                    case TieredDimensionMetricStatus.REVOKED | TieredDimensionMetricStatus.EXPIRED:
                        return True
                return False
            case TieredDimensionMetricStatus.GRANTED:
                return next_ == TieredDimensionMetricStatus.REVOKED or next_ == TieredDimensionMetricStatus.EXPIRED
            case TieredDimensionMetricStatus.REVOKED:
                match next_:
                    case TieredDimensionMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDimensionMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered dimension metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered dimension metric'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.sample_rate - float(self.created_at), 2)

    def copy(self) -> TieredDimensionMetric:
        return TieredDimensionMetric(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            priority=self.priority,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            external_ref=self.external_ref,
            description=self.description,
            rate=self.rate,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_dimension_metric(code: str, label: str) -> TieredDimensionMetric:
    """Starts a tiered dimension metric in status requested."""
    return TieredDimensionMetric(
        code=code,
        label=label,
        created_at=0,
        priority=0,
        sample_rate=0.0,
        ceiling=0.0,
        external_ref="",
        description="",
        rate=0.0,
        attributes={},
        status=TieredDimensionMetricStatus.REQUESTED,
    )


class TieredDimensionMetricRule(Protocol):
    """A rule a tiered dimension metric must pass. Check returns its problems, or none."""

    def check(self, item: TieredDimensionMetric) -> list[str]: ...


@dataclass
class TieredDimensionMetricLabelLengthRule:
    max_length: int

    def check(self, item: TieredDimensionMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionMetricCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredDimensionMetric) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class TieredDimensionMetricDescriptionLengthRule:
    max_length: int

    def check(self, item: TieredDimensionMetric) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionMetricRequiredDescriptionRule:
    message: str

    def check(self, item: TieredDimensionMetric) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDimensionMetricValidator:
    """Runs every rule of a tiered dimension metric."""

    rules: list[TieredDimensionMetricRule]

    def validate(self, item: TieredDimensionMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDimensionMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDimensionMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_dimension_metric_validator() -> TieredDimensionMetricValidator:
    return TieredDimensionMetricValidator(
        rules=[TieredDimensionMetricLabelLengthRule(max_length=3600), TieredDimensionMetricCreatedAtRangeRule(min=16, max=32), TieredDimensionMetricDescriptionLengthRule(max_length=86400), TieredDimensionMetricRequiredDescriptionRule(message="tiered dimension metric needs an entry")],
    )


class TieredDimensionMetricStore(Protocol):
    """Keeps tiered dimension metrics by code."""

    def find(self, code: str) -> TieredDimensionMetric | None: ...

    def save(self, item: TieredDimensionMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDimensionMetric]: ...


@dataclass
class MemoryTieredDimensionMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDimensionMetric]
    order: list[str]

    def find(self, code: str) -> TieredDimensionMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDimensionMetric) -> None:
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

    def list(self) -> list[TieredDimensionMetric]:
        out: list[TieredDimensionMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_dimension_metric_store() -> TieredDimensionMetricStore:
    return MemoryTieredDimensionMetricStore(items={}, order=[])


@dataclass
class CachedTieredDimensionMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDimensionMetricStore
    entries: dict[str, TieredDimensionMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDimensionMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDimensionMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDimensionMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDimensionMetric]:
        return self.inner.list()


def new_cached_tiered_dimension_metric_store(
    inner: MemoryTieredDimensionMetricStore,
    ttl: int,
    clock: Clock,
) -> TieredDimensionMetricStore:
    return CachedTieredDimensionMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDimensionMetricQuery:
    """Selects tiered dimension metrics. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDimensionMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDimensionMetric]) -> list[TieredDimensionMetric]:
        matched: list[TieredDimensionMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_dimension_metrics(
    store: TieredDimensionMetricStore,
    query: TieredDimensionMetricQuery,
) -> list[TieredDimensionMetric]:
    return query.apply(store.list())


@dataclass
class TieredDimensionMetricView:
    """How screens and exports show a tiered dimension metric."""

    code: str
    label_text: str
    created_at: str
    priority: str
    sample_rate: str
    ceiling_text: str
    external_ref: str
    description: str
    rate: str
    status_label: str


def to_tiered_dimension_metric_view(item: TieredDimensionMetric) -> TieredDimensionMetricView:
    return TieredDimensionMetricView(
        code=item.code,
        label_text=item.label,
        created_at=str(item.created_at),
        priority=str(item.priority),
        sample_rate=format(item.sample_rate, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        external_ref=truncate(item.external_ref, 40),
        description=truncate(item.description, 40),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_dimension_metric_views(items: list[TieredDimensionMetric]) -> list[TieredDimensionMetricView]:
    views: list[TieredDimensionMetricView] = []
    for item in items:
        views.append(to_tiered_dimension_metric_view(item))
    return views


def sum_tiered_dimension_metric_view(view: TieredDimensionMetricView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_priority = int(view.priority)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_created_at) + float(parsed_priority) + parsed_sample_rate


def probe_tiered_dimension_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-dimension-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_dimension_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_dimension_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def tiered_dimension_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
