"""Pending exposure metrics: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingExposureMetricStatus(StrEnum):
    """Where a pending exposure metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingExposureMetric:
    """The record of a pending exposure metric and its current status."""

    code: str
    title: str
    attempts: int
    external_ref: str
    rate: float
    status: PendingExposureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExposureMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingExposureMetricStatus) -> bool:
        match self.status:
            case PendingExposureMetricStatus.CREATED:
                match next_:
                    case PendingExposureMetricStatus.PUBLISHED:
                        return True
                return False
            case PendingExposureMetricStatus.VALIDATED:
                match next_:
                    case PendingExposureMetricStatus.PUBLISHED | PendingExposureMetricStatus.RETIRED:
                        return True
                return False
            case PendingExposureMetricStatus.PUBLISHED:
                return next_ == PendingExposureMetricStatus.RETIRED
        return False

    def move_to(self, next_: PendingExposureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending exposure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) * self.rate, 2)

    def copy(self) -> PendingExposureMetric:
        return PendingExposureMetric(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            external_ref=self.external_ref,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_exposure_metric(code: str, title: str) -> PendingExposureMetric:
    """Starts a pending exposure metric in status created."""
    return PendingExposureMetric(
        code=code,
        title=title,
        attempts=0,
        external_ref="",
        rate=0.0,
        status=PendingExposureMetricStatus.CREATED,
    )


class PendingExposureMetricRule(Protocol):
    """A rule a pending exposure metric must pass. Check returns its problems, or none."""

    def check(self, item: PendingExposureMetric) -> list[str]: ...


@dataclass
class PendingExposureMetricCodePrefixRule:
    prefix: str

    def check(self, item: PendingExposureMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingExposureMetricRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingExposureMetric) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingExposureMetricRequiredTitleRule:
    message: str

    def check(self, item: PendingExposureMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExposureMetricRequiredCodeRule:
    message: str

    def check(self, item: PendingExposureMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExposureMetricValidator:
    """Runs every rule of a pending exposure metric."""

    rules: list[PendingExposureMetricRule]

    def validate(self, item: PendingExposureMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingExposureMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExposureMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_exposure_metric_validator() -> PendingExposureMetricValidator:
    return PendingExposureMetricValidator(
        rules=[PendingExposureMetricCodePrefixRule(prefix="Q"), PendingExposureMetricRateRangeRule(min=3.7, max=3360.5), PendingExposureMetricRequiredTitleRule(message="pending exposure metric needs this field"), PendingExposureMetricRequiredCodeRule(message="pending exposure metric needs a value")],
    )


class PendingExposureMetricStore(Protocol):
    """Keeps pending exposure metrics by code."""

    def find(self, code: str) -> PendingExposureMetric | None: ...

    def save(self, item: PendingExposureMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExposureMetric]: ...


@dataclass
class MemoryPendingExposureMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExposureMetric]
    order: list[str]

    def find(self, code: str) -> PendingExposureMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExposureMetric) -> None:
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

    def list(self) -> list[PendingExposureMetric]:
        out: list[PendingExposureMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_exposure_metric_store() -> PendingExposureMetricStore:
    return MemoryPendingExposureMetricStore(items={}, order=[])


@dataclass
class CachedPendingExposureMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExposureMetricStore
    entries: dict[str, PendingExposureMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExposureMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExposureMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExposureMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExposureMetric]:
        return self.inner.list()


def new_cached_pending_exposure_metric_store(
    inner: MemoryPendingExposureMetricStore,
    ttl: int,
    clock: Clock,
) -> PendingExposureMetricStore:
    return CachedPendingExposureMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExposureMetricQuery:
    """Selects pending exposure metrics. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExposureMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExposureMetric]) -> list[PendingExposureMetric]:
        matched: list[PendingExposureMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_exposure_metrics(
    store: PendingExposureMetricStore,
    query: PendingExposureMetricQuery,
) -> list[PendingExposureMetric]:
    return query.apply(store.list())


@dataclass
class PendingExposureMetricView:
    """How screens and exports show a pending exposure metric."""

    code: str
    title: str
    attempts: str
    external_ref_text: str
    rate: str
    status_label: str


def to_pending_exposure_metric_view(item: PendingExposureMetric) -> PendingExposureMetricView:
    return PendingExposureMetricView(
        code=item.code,
        title=item.title,
        attempts=str(item.attempts),
        external_ref_text=truncate(item.external_ref, 120),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_exposure_metric_views(items: list[PendingExposureMetric]) -> list[PendingExposureMetricView]:
    views: list[PendingExposureMetricView] = []
    for item in items:
        views.append(to_pending_exposure_metric_view(item))
    return views


def sum_pending_exposure_metric_view(view: PendingExposureMetricView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_rate = float(view.rate)
    return float(parsed_attempts) + parsed_rate


@dataclass
class PendingExposureMetricWorkflow:
    """Moves pending exposure metrics through their life cycle and keeps a journal of what it did."""

    store: PendingExposureMetricStore
    validator: PendingExposureMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending exposure metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingExposureMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending exposure metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingExposureMetricStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_pending_exposure_metric_workflow(
    store: PendingExposureMetricStore,
    clock: Clock,
) -> PendingExposureMetricWorkflow:
    return PendingExposureMetricWorkflow(
        store=store,
        validator=default_pending_exposure_metric_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_exposure_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-exposure-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_exposure_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def pending_exposure_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
