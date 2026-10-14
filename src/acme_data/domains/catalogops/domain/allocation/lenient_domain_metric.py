"""Lenient domain metrics: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.audit.global_classification_allocation import (
    GlobalClassificationAllocation,
    global_classification_allocation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LenientDomainMetricStatus(StrEnum):
    """Where a lenient domain metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientDomainMetric:
    """One lenient domain metric, with what the planners need to act on it."""

    code: str
    label: str
    sample_rate: float
    budget: float
    active: bool
    attributes: dict[str, str]
    owner_id: str
    status: LenientDomainMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDomainMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientDomainMetricStatus) -> bool:
        match self.status:
            case LenientDomainMetricStatus.NEW:
                return next_ == LenientDomainMetricStatus.QUEUED or next_ == LenientDomainMetricStatus.RUNNING
            case LenientDomainMetricStatus.QUEUED:
                return next_ == LenientDomainMetricStatus.DONE
            case LenientDomainMetricStatus.RUNNING:
                match next_:
                    case LenientDomainMetricStatus.DONE | LenientDomainMetricStatus.FAILED:
                        return True
                return False
            case LenientDomainMetricStatus.DONE:
                match next_:
                    case LenientDomainMetricStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDomainMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient domain metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(self.sample_rate * self.budget, 2)

    def copy(self) -> LenientDomainMetric:
        return LenientDomainMetric(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            budget=self.budget,
            active=self.active,
            attributes=self.attributes,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_domain_metric(code: str, label: str) -> LenientDomainMetric:
    """Starts a lenient domain metric in status new."""
    return LenientDomainMetric(
        code=code,
        label=label,
        sample_rate=0.0,
        budget=0.0,
        active=False,
        attributes={},
        owner_id="",
        status=LenientDomainMetricStatus.NEW,
    )


class LenientDomainMetricRule(Protocol):
    """A rule a lenient domain metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientDomainMetric) -> list[str]: ...


@dataclass
class LenientDomainMetricAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientDomainMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class LenientDomainMetricOwnerIdLengthRule:
    max_length: int

    def check(self, item: LenientDomainMetric) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDomainMetricRequiredCodeRule:
    message: str

    def check(self, item: LenientDomainMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDomainMetricValidator:
    """Runs every rule of a lenient domain metric."""

    rules: list[LenientDomainMetricRule]

    def validate(self, item: LenientDomainMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDomainMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDomainMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_domain_metric_validator() -> LenientDomainMetricValidator:
    return LenientDomainMetricValidator(
        rules=[LenientDomainMetricAllowedLabelRule(allowed=["weighted", "regional", "global"]), LenientDomainMetricOwnerIdLengthRule(max_length=255), LenientDomainMetricRequiredCodeRule(message="lenient domain metric needs an entry")],
    )


class LenientDomainMetricStore(Protocol):
    """Keeps lenient domain metrics by code."""

    def find(self, code: str) -> LenientDomainMetric | None: ...

    def save(self, item: LenientDomainMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDomainMetric]: ...


@dataclass
class MemoryLenientDomainMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDomainMetric]
    order: list[str]

    def find(self, code: str) -> LenientDomainMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDomainMetric) -> None:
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

    def list(self) -> list[LenientDomainMetric]:
        out: list[LenientDomainMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_domain_metric_store() -> LenientDomainMetricStore:
    return MemoryLenientDomainMetricStore(items={}, order=[])


@dataclass
class CachedLenientDomainMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDomainMetricStore
    entries: dict[str, LenientDomainMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDomainMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDomainMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDomainMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDomainMetric]:
        return self.inner.list()


def new_cached_lenient_domain_metric_store(
    inner: MemoryLenientDomainMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientDomainMetricStore:
    return CachedLenientDomainMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDomainMetricQuery:
    """Selects lenient domain metrics. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDomainMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDomainMetric]) -> list[LenientDomainMetric]:
        matched: list[LenientDomainMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_domain_metrics(
    store: LenientDomainMetricStore,
    query: LenientDomainMetricQuery,
) -> list[LenientDomainMetric]:
    return query.apply(store.list())


@dataclass
class LenientDomainMetricView:
    """How screens and exports show a lenient domain metric."""

    code: str
    label_text: str
    sample_rate: str
    budget: str
    active: str
    owner_id: str
    status_label: str


def to_lenient_domain_metric_view(item: LenientDomainMetric) -> LenientDomainMetricView:
    return LenientDomainMetricView(
        code=truncate(item.code, 120),
        label_text=item.label,
        sample_rate=format(item.sample_rate, ".2f"),
        budget=format(item.budget, ".2f"),
        active=f"{item.active}",
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_domain_metric_views(items: list[LenientDomainMetric]) -> list[LenientDomainMetricView]:
    views: list[LenientDomainMetricView] = []
    for item in items:
        views.append(to_lenient_domain_metric_view(item))
    return views


def sum_lenient_domain_metric_view(view: LenientDomainMetricView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_budget = float(view.budget)
    return parsed_sample_rate + parsed_budget


@dataclass
class LenientDomainMetricCoordinator:
    """Moves lenient domain metrics through their life cycle and keeps a journal of what it did."""

    store: LenientDomainMetricStore
    validator: LenientDomainMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient domain metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDomainMetricStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient domain metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDomainMetricStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_domain_metric_coordinator(
    store: LenientDomainMetricStore,
    clock: Clock,
) -> LenientDomainMetricCoordinator:
    return LenientDomainMetricCoordinator(
        store=store,
        validator=default_lenient_domain_metric_validator(),
        clock=clock,
        journal=[],
    )


def lenient_domain_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_domain_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_global_classification_allocations_for_metric(
    items: list[GlobalClassificationAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_lenient_domain_metrics_from_allocation(
    items: list[GlobalClassificationAllocation],
) -> list[LenientDomainMetric]:
    out: list[LenientDomainMetric] = []
    for item in items:
        derived = new_lenient_domain_metric(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_lenient_domain_metric(item: LenientDomainMetric) -> float:
    return global_classification_allocation_weight(7, True)
