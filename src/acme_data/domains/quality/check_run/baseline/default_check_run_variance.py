"""Default check run variances: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultCheckRunVarianceStatus(StrEnum):
    """Where a default check run variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultCheckRunVariance:
    """A default check run variance as the check run team keeps it."""

    code: str
    label: str
    timezone: str
    priority: int
    quantity: int
    window_days: int
    pinned: bool
    attributes: dict[str, str]
    null_ratio: float
    ends_at: int
    status: DefaultCheckRunVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCheckRunVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultCheckRunVarianceStatus) -> bool:
        match self.status:
            case DefaultCheckRunVarianceStatus.PLANNED:
                match next_:
                    case DefaultCheckRunVarianceStatus.SCHEDULED | DefaultCheckRunVarianceStatus.IN_PROGRESS:
                        return True
                return False
            case DefaultCheckRunVarianceStatus.SCHEDULED:
                return next_ == DefaultCheckRunVarianceStatus.COMPLETED
            case DefaultCheckRunVarianceStatus.IN_PROGRESS:
                return next_ == DefaultCheckRunVarianceStatus.COMPLETED or next_ == DefaultCheckRunVarianceStatus.CANCELLED
            case DefaultCheckRunVarianceStatus.COMPLETED:
                return next_ == DefaultCheckRunVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultCheckRunVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default check run variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default check run variance'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * float(self.ends_at), 2)

    def copy(self) -> DefaultCheckRunVariance:
        return DefaultCheckRunVariance(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            priority=self.priority,
            quantity=self.quantity,
            window_days=self.window_days,
            pinned=self.pinned,
            attributes=self.attributes,
            null_ratio=self.null_ratio,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_check_run_variance(code: str, label: str) -> DefaultCheckRunVariance:
    """Starts a default check run variance in status planned."""
    return DefaultCheckRunVariance(
        code=code,
        label=label,
        timezone="",
        priority=0,
        quantity=0,
        window_days=0,
        pinned=False,
        attributes={},
        null_ratio=0.0,
        ends_at=0,
        status=DefaultCheckRunVarianceStatus.PLANNED,
    )


class DefaultCheckRunVarianceRule(Protocol):
    """A rule a default check run variance must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCheckRunVariance) -> list[str]: ...


@dataclass
class DefaultCheckRunVarianceLabelLengthRule:
    max_length: int

    def check(self, item: DefaultCheckRunVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCheckRunVarianceQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCheckRunVariance) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCheckRunVarianceRequiredCodeRule:
    message: str

    def check(self, item: DefaultCheckRunVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCheckRunVarianceValidator:
    """Runs every rule of a default check run variance."""

    rules: list[DefaultCheckRunVarianceRule]

    def validate(self, item: DefaultCheckRunVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCheckRunVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCheckRunVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_check_run_variance_validator() -> DefaultCheckRunVarianceValidator:
    return DefaultCheckRunVarianceValidator(
        rules=[DefaultCheckRunVarianceLabelLengthRule(max_length=80), DefaultCheckRunVarianceQuantityRangeRule(min=16, max=80), DefaultCheckRunVarianceRequiredCodeRule(message="default check run variance needs an entry")],
    )


class DefaultCheckRunVarianceStore(Protocol):
    """Keeps default check run variances by code."""

    def find(self, code: str) -> DefaultCheckRunVariance | None: ...

    def save(self, item: DefaultCheckRunVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCheckRunVariance]: ...


@dataclass
class MemoryDefaultCheckRunVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCheckRunVariance]
    order: list[str]

    def find(self, code: str) -> DefaultCheckRunVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCheckRunVariance) -> None:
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

    def list(self) -> list[DefaultCheckRunVariance]:
        out: list[DefaultCheckRunVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_check_run_variance_store() -> DefaultCheckRunVarianceStore:
    return MemoryDefaultCheckRunVarianceStore(items={}, order=[])


@dataclass
class CachedDefaultCheckRunVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCheckRunVarianceStore
    entries: dict[str, DefaultCheckRunVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCheckRunVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCheckRunVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCheckRunVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCheckRunVariance]:
        return self.inner.list()


def new_cached_default_check_run_variance_store(
    inner: MemoryDefaultCheckRunVarianceStore,
    ttl: int,
    clock: Clock,
) -> DefaultCheckRunVarianceStore:
    return CachedDefaultCheckRunVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCheckRunVarianceQuery:
    """Selects default check run variances. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCheckRunVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCheckRunVariance]) -> list[DefaultCheckRunVariance]:
        matched: list[DefaultCheckRunVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_check_run_variances(
    store: DefaultCheckRunVarianceStore,
    query: DefaultCheckRunVarianceQuery,
) -> list[DefaultCheckRunVariance]:
    return query.apply(store.list())


@dataclass
class DefaultCheckRunVarianceReport:
    """Totals of default check run variances by label."""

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


def build_default_check_run_variance_report(
    title: str,
    items: list[DefaultCheckRunVariance],
    clock: Clock,
) -> DefaultCheckRunVarianceReport:
    groups: dict[str, list[DefaultCheckRunVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultCheckRunVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return DefaultCheckRunVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultCheckRunVarianceCoordinator:
    """Moves default check run variances through their life cycle and keeps a journal of what it did."""

    store: DefaultCheckRunVarianceStore
    validator: DefaultCheckRunVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default check run variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCheckRunVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default check run variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCheckRunVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_check_run_variance_coordinator(
    store: DefaultCheckRunVarianceStore,
    clock: Clock,
) -> DefaultCheckRunVarianceCoordinator:
    return DefaultCheckRunVarianceCoordinator(
        store=store,
        validator=default_default_check_run_variance_validator(),
        clock=clock,
        journal=[],
    )


def probe_default_check_run_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-check-run-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def default_check_run_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_check_run_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_default_check_run_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
