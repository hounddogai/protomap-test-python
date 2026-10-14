"""Primary chargeback metrics: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.digest.scheduled_storage_tier_preference import (
    ScheduledStorageTierPreference,
    normalize_scheduled_storage_tier_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PrimaryChargebackMetricStatus(StrEnum):
    """Where a primary chargeback metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryChargebackMetric:
    """A primary chargeback metric. Its code is unique within a tenant."""

    code: str
    name: str
    floor_value: float
    updated_at: int
    schema_version: int
    version: int
    batch_size: int
    quantity: int
    cost: float
    watermark: int
    status: PrimaryChargebackMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryChargebackMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryChargebackMetricStatus) -> bool:
        match self.status:
            case PrimaryChargebackMetricStatus.PLANNED:
                match next_:
                    case PrimaryChargebackMetricStatus.IN_PROGRESS | PrimaryChargebackMetricStatus.CANCELLED:
                        return True
                return False
            case PrimaryChargebackMetricStatus.SCHEDULED:
                match next_:
                    case PrimaryChargebackMetricStatus.IN_PROGRESS | PrimaryChargebackMetricStatus.COMPLETED:
                        return True
                return False
            case PrimaryChargebackMetricStatus.IN_PROGRESS:
                match next_:
                    case PrimaryChargebackMetricStatus.COMPLETED | PrimaryChargebackMetricStatus.CANCELLED:
                        return True
                return False
            case PrimaryChargebackMetricStatus.COMPLETED:
                match next_:
                    case PrimaryChargebackMetricStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryChargebackMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary chargeback metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(float(self.version) - float(self.batch_size), 2)

    def copy(self) -> PrimaryChargebackMetric:
        return PrimaryChargebackMetric(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            version=self.version,
            batch_size=self.batch_size,
            quantity=self.quantity,
            cost=self.cost,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_chargeback_metric(code: str, name: str) -> PrimaryChargebackMetric:
    """Starts a primary chargeback metric in status planned."""
    return PrimaryChargebackMetric(
        code=code,
        name=name,
        floor_value=0.0,
        updated_at=0,
        schema_version=0,
        version=0,
        batch_size=0,
        quantity=0,
        cost=0.0,
        watermark=0,
        status=PrimaryChargebackMetricStatus.PLANNED,
    )


class PrimaryChargebackMetricRule(Protocol):
    """A rule a primary chargeback metric must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryChargebackMetric) -> list[str]: ...


@dataclass
class PrimaryChargebackMetricNameLengthRule:
    max_length: int

    def check(self, item: PrimaryChargebackMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryChargebackMetricFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryChargebackMetric) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryChargebackMetricVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryChargebackMetric) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryChargebackMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryChargebackMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class PrimaryChargebackMetricRequiredNameRule:
    message: str

    def check(self, item: PrimaryChargebackMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryChargebackMetricSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryChargebackMetric) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryChargebackMetricValidator:
    """Runs every rule of a primary chargeback metric."""

    rules: list[PrimaryChargebackMetricRule]

    def validate(self, item: PrimaryChargebackMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryChargebackMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryChargebackMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_chargeback_metric_validator() -> PrimaryChargebackMetricValidator:
    return PrimaryChargebackMetricValidator(
        rules=[PrimaryChargebackMetricNameLengthRule(max_length=80), PrimaryChargebackMetricFloorValueRangeRule(min=1.5, max=2697.7), PrimaryChargebackMetricVersionRangeRule(min=64, max=255), PrimaryChargebackMetricAllowedCodeRule(allowed=[]), PrimaryChargebackMetricRequiredNameRule(message="primary chargeback metric needs an entry"), PrimaryChargebackMetricSchemaVersionRangeRule(min=80, max=255)],
    )


class PrimaryChargebackMetricStore(Protocol):
    """Keeps primary chargeback metrics by code."""

    def find(self, code: str) -> PrimaryChargebackMetric | None: ...

    def save(self, item: PrimaryChargebackMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryChargebackMetric]: ...


@dataclass
class MemoryPrimaryChargebackMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryChargebackMetric]
    order: list[str]

    def find(self, code: str) -> PrimaryChargebackMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryChargebackMetric) -> None:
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

    def list(self) -> list[PrimaryChargebackMetric]:
        out: list[PrimaryChargebackMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_chargeback_metric_store() -> PrimaryChargebackMetricStore:
    return MemoryPrimaryChargebackMetricStore(items={}, order=[])


@dataclass
class CachedPrimaryChargebackMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryChargebackMetricStore
    entries: dict[str, PrimaryChargebackMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryChargebackMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryChargebackMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryChargebackMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryChargebackMetric]:
        return self.inner.list()


def new_cached_primary_chargeback_metric_store(
    inner: MemoryPrimaryChargebackMetricStore,
    ttl: int,
    clock: Clock,
) -> PrimaryChargebackMetricStore:
    return CachedPrimaryChargebackMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryChargebackMetricQuery:
    """Selects primary chargeback metrics. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryChargebackMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryChargebackMetric]) -> list[PrimaryChargebackMetric]:
        matched: list[PrimaryChargebackMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_chargeback_metrics(
    store: PrimaryChargebackMetricStore,
    query: PrimaryChargebackMetricQuery,
) -> list[PrimaryChargebackMetric]:
    return query.apply(store.list())


@dataclass
class PrimaryChargebackMetricView:
    """How screens and exports show a primary chargeback metric."""

    code: str
    name: str
    floor_value: str
    updated_at_text: str
    schema_version_text: str
    version: str
    batch_size: str
    quantity: str
    cost: str
    watermark: str
    status_label: str


def to_primary_chargeback_metric_view(item: PrimaryChargebackMetric) -> PrimaryChargebackMetricView:
    return PrimaryChargebackMetricView(
        code=item.code,
        name=item.name,
        floor_value=format(item.floor_value, ".2f"),
        updated_at_text=str(item.updated_at),
        schema_version_text=str(item.schema_version),
        version=str(item.version),
        batch_size=str(item.batch_size),
        quantity=str(item.quantity),
        cost=format(item.cost, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_primary_chargeback_metric_views(items: list[PrimaryChargebackMetric]) -> list[PrimaryChargebackMetricView]:
    views: list[PrimaryChargebackMetricView] = []
    for item in items:
        views.append(to_primary_chargeback_metric_view(item))
    return views


def sum_primary_chargeback_metric_view(view: PrimaryChargebackMetricView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_updated_at = int(view.updated_at_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_floor_value + float(parsed_updated_at) + float(parsed_schema_version)


@dataclass
class PrimaryChargebackMetricWorkflow:
    """Moves primary chargeback metrics through their life cycle and keeps a journal of what it did."""

    store: PrimaryChargebackMetricStore
    validator: PrimaryChargebackMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary chargeback metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryChargebackMetricStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary chargeback metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryChargebackMetricStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_chargeback_metric_workflow(
    store: PrimaryChargebackMetricStore,
    clock: Clock,
) -> PrimaryChargebackMetricWorkflow:
    return PrimaryChargebackMetricWorkflow(
        store=store,
        validator=default_primary_chargeback_metric_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_chargeback_metric_code(code: str) -> str:
    """Puts a primary chargeback metric code in its canonical PCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCM-"):
        return clean
    return f"PCM-{clean.replace(' ', '-')}"


def primary_chargeback_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_storage_tier_preferences_for_metric(
    items: list[ScheduledStorageTierPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_primary_chargeback_metrics_from_preference(
    items: list[ScheduledStorageTierPreference],
) -> list[PrimaryChargebackMetric]:
    out: list[PrimaryChargebackMetric] = []
    for item in items:
        derived = new_primary_chargeback_metric(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_primary_chargeback_metric(item: PrimaryChargebackMetric) -> str:
    return normalize_scheduled_storage_tier_preference_code(item.code)
