"""Schedule variances: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleVarianceStatus(StrEnum):
    """Where a schedule variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduleVariance:
    """A schedule variance as the schedule team keeps it."""

    code: str
    label: str
    external_ref: str
    partition: str
    maximum: float
    status: ScheduleVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleVarianceStatus) -> bool:
        match self.status:
            case ScheduleVarianceStatus.CREATED:
                match next_:
                    case ScheduleVarianceStatus.VALIDATED | ScheduleVarianceStatus.RETIRED:
                        return True
                return False
            case ScheduleVarianceStatus.VALIDATED:
                return next_ == ScheduleVarianceStatus.PUBLISHED or next_ == ScheduleVarianceStatus.RETIRED
            case ScheduleVarianceStatus.PUBLISHED:
                return next_ == ScheduleVarianceStatus.RETIRED
        return False

    def move_to(self, next_: ScheduleVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schedule variance'} {self.code}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> ScheduleVariance:
        return ScheduleVariance(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            partition=self.partition,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_variance(code: str, label: str) -> ScheduleVariance:
    """Starts a schedule variance in status created."""
    return ScheduleVariance(
        code=code,
        label=label,
        external_ref="",
        partition="",
        maximum=0.0,
        status=ScheduleVarianceStatus.CREATED,
    )


class ScheduleVarianceRule(Protocol):
    """A rule a schedule variance must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleVariance) -> list[str]: ...


@dataclass
class ScheduleVariancePartitionLengthRule:
    max_length: int

    def check(self, item: ScheduleVariance) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleVarianceCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleVarianceMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleVariance) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleVarianceLabelLengthRule:
    max_length: int

    def check(self, item: ScheduleVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleVarianceRequiredPartitionRule:
    message: str

    def check(self, item: ScheduleVariance) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleVarianceRequiredCodeRule:
    message: str

    def check(self, item: ScheduleVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleVarianceValidator:
    """Runs every rule of a schedule variance."""

    rules: list[ScheduleVarianceRule]

    def validate(self, item: ScheduleVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_variance_validator() -> ScheduleVarianceValidator:
    return ScheduleVarianceValidator(
        rules=[ScheduleVariancePartitionLengthRule(max_length=80), ScheduleVarianceCodeLengthRule(max_length=255), ScheduleVarianceMaximumRangeRule(min=5.7, max=3275.7), ScheduleVarianceLabelLengthRule(max_length=1000), ScheduleVarianceRequiredPartitionRule(message="schedule variance needs an entry"), ScheduleVarianceRequiredCodeRule(message="schedule variance needs an entry")],
    )


class ScheduleVarianceStore(Protocol):
    """Keeps schedule variances by code."""

    def find(self, code: str) -> ScheduleVariance | None: ...

    def save(self, item: ScheduleVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleVariance]: ...


@dataclass
class MemoryScheduleVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleVariance]
    order: list[str]

    def find(self, code: str) -> ScheduleVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleVariance) -> None:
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

    def list(self) -> list[ScheduleVariance]:
        out: list[ScheduleVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_variance_store() -> ScheduleVarianceStore:
    return MemoryScheduleVarianceStore(items={}, order=[])


@dataclass
class CachedScheduleVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleVarianceStore
    entries: dict[str, ScheduleVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleVariance]:
        return self.inner.list()


def new_cached_schedule_variance_store(
    inner: MemoryScheduleVarianceStore,
    ttl: int,
    clock: Clock,
) -> ScheduleVarianceStore:
    return CachedScheduleVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleVarianceQuery:
    """Selects schedule variances. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleVariance]) -> list[ScheduleVariance]:
        matched: list[ScheduleVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_variances(store: ScheduleVarianceStore, query: ScheduleVarianceQuery) -> list[ScheduleVariance]:
    return query.apply(store.list())


@dataclass
class ScheduleVarianceReport:
    """Totals of schedule variances by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_schedule_variance_report(
    title: str,
    items: list[ScheduleVariance],
    clock: Clock,
) -> ScheduleVarianceReport:
    groups: dict[str, list[ScheduleVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduleVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleVarianceService:
    """Moves schedule variances through their life cycle and keeps a journal of what it did."""

    store: ScheduleVarianceStore
    validator: ScheduleVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_schedule_variance_service(store: ScheduleVarianceStore, clock: Clock) -> ScheduleVarianceService:
    return ScheduleVarianceService(
        store=store,
        validator=default_schedule_variance_validator(),
        clock=clock,
        journal=[],
    )


def schedule_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schedule_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def schedule_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
