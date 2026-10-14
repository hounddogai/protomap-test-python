"""Fallback storage tier metrics: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackStorageTierMetricStatus(StrEnum):
    """Where a fallback storage tier metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackStorageTierMetric:
    """One fallback storage tier metric, with what the planners need to act on it."""

    code: str
    title: str
    category: str
    limit: int
    drift: float
    status: FallbackStorageTierMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStorageTierMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackStorageTierMetricStatus) -> bool:
        match self.status:
            case FallbackStorageTierMetricStatus.PROPOSED:
                return next_ == FallbackStorageTierMetricStatus.APPROVED
            case FallbackStorageTierMetricStatus.APPROVED:
                match next_:
                    case FallbackStorageTierMetricStatus.REJECTED | FallbackStorageTierMetricStatus.WITHDRAWN:
                        return True
                return False
            case FallbackStorageTierMetricStatus.REJECTED:
                return next_ == FallbackStorageTierMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackStorageTierMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback storage tier metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(self.drift * float(self.limit), 2)

    def copy(self) -> FallbackStorageTierMetric:
        return FallbackStorageTierMetric(
            code=self.code,
            title=self.title,
            category=self.category,
            limit=self.limit,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_storage_tier_metric(code: str, title: str) -> FallbackStorageTierMetric:
    """Starts a fallback storage tier metric in status proposed."""
    return FallbackStorageTierMetric(
        code=code,
        title=title,
        category="",
        limit=0,
        drift=0.0,
        status=FallbackStorageTierMetricStatus.PROPOSED,
    )


class FallbackStorageTierMetricRule(Protocol):
    """A rule a fallback storage tier metric must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStorageTierMetric) -> list[str]: ...


@dataclass
class FallbackStorageTierMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackStorageTierMetric) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class FallbackStorageTierMetricRequiredTitleRule:
    message: str

    def check(self, item: FallbackStorageTierMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStorageTierMetricRequiredCodeRule:
    message: str

    def check(self, item: FallbackStorageTierMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStorageTierMetricDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackStorageTierMetric) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackStorageTierMetricCodeLengthRule:
    max_length: int

    def check(self, item: FallbackStorageTierMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStorageTierMetricValidator:
    """Runs every rule of a fallback storage tier metric."""

    rules: list[FallbackStorageTierMetricRule]

    def validate(self, item: FallbackStorageTierMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackStorageTierMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStorageTierMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_storage_tier_metric_validator() -> FallbackStorageTierMetricValidator:
    return FallbackStorageTierMetricValidator(
        rules=[FallbackStorageTierMetricLimitRangeRule(min=16, max=32), FallbackStorageTierMetricRequiredTitleRule(message="fallback storage tier metric needs this field"), FallbackStorageTierMetricRequiredCodeRule(message="fallback storage tier metric needs a value"), FallbackStorageTierMetricDriftRangeRule(min=3.8, max=3923.0), FallbackStorageTierMetricCodeLengthRule(max_length=120)],
    )


class FallbackStorageTierMetricStore(Protocol):
    """Keeps fallback storage tier metrics by code."""

    def find(self, code: str) -> FallbackStorageTierMetric | None: ...

    def save(self, item: FallbackStorageTierMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStorageTierMetric]: ...


@dataclass
class MemoryFallbackStorageTierMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStorageTierMetric]
    order: list[str]

    def find(self, code: str) -> FallbackStorageTierMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStorageTierMetric) -> None:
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

    def list(self) -> list[FallbackStorageTierMetric]:
        out: list[FallbackStorageTierMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_storage_tier_metric_store() -> FallbackStorageTierMetricStore:
    return MemoryFallbackStorageTierMetricStore(items={}, order=[])


@dataclass
class CachedFallbackStorageTierMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStorageTierMetricStore
    entries: dict[str, FallbackStorageTierMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStorageTierMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStorageTierMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStorageTierMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStorageTierMetric]:
        return self.inner.list()


def new_cached_fallback_storage_tier_metric_store(
    inner: MemoryFallbackStorageTierMetricStore,
    ttl: int,
    clock: Clock,
) -> FallbackStorageTierMetricStore:
    return CachedFallbackStorageTierMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStorageTierMetricQuery:
    """Selects fallback storage tier metrics. Empty fields match all."""

    category: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStorageTierMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStorageTierMetric]) -> list[FallbackStorageTierMetric]:
        matched: list[FallbackStorageTierMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_storage_tier_metrics(
    store: FallbackStorageTierMetricStore,
    query: FallbackStorageTierMetricQuery,
) -> list[FallbackStorageTierMetric]:
    return query.apply(store.list())


@dataclass
class FallbackStorageTierMetricReport:
    """Totals of fallback storage tier metrics by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_storage_tier_metric_report(
    title: str,
    items: list[FallbackStorageTierMetric],
    clock: Clock,
) -> FallbackStorageTierMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackStorageTierMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackStorageTierMetricService:
    """Moves fallback storage tier metrics through their life cycle and keeps a journal of what it did."""

    store: FallbackStorageTierMetricStore
    validator: FallbackStorageTierMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback storage tier metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackStorageTierMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback storage tier metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackStorageTierMetricStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_fallback_storage_tier_metric_service(
    store: FallbackStorageTierMetricStore,
    clock: Clock,
) -> FallbackStorageTierMetricService:
    return FallbackStorageTierMetricService(
        store=store,
        validator=default_fallback_storage_tier_metric_validator(),
        clock=clock,
        journal=[],
    )


def fallback_storage_tier_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def fallback_storage_tier_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 3.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
