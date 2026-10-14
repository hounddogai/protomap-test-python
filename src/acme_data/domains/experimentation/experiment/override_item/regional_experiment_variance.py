"""Regional experiment variances: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalExperimentVarianceStatus(StrEnum):
    """Where a regional experiment variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalExperimentVariance:
    """A regional experiment variance as the experiment team keeps it."""

    code: str
    name: str
    tags: list[str]
    capacity: int
    owner_id: str
    status: RegionalExperimentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExperimentVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalExperimentVarianceStatus) -> bool:
        match self.status:
            case RegionalExperimentVarianceStatus.PLANNED:
                match next_:
                    case RegionalExperimentVarianceStatus.SCHEDULED | RegionalExperimentVarianceStatus.COMPLETED:
                        return True
                return False
            case RegionalExperimentVarianceStatus.SCHEDULED:
                return next_ == RegionalExperimentVarianceStatus.IN_PROGRESS or next_ == RegionalExperimentVarianceStatus.COMPLETED
            case RegionalExperimentVarianceStatus.IN_PROGRESS:
                return next_ == RegionalExperimentVarianceStatus.CANCELLED
            case RegionalExperimentVarianceStatus.COMPLETED:
                match next_:
                    case RegionalExperimentVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalExperimentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional experiment variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> RegionalExperimentVariance:
        return RegionalExperimentVariance(
            code=self.code,
            name=self.name,
            tags=self.tags,
            capacity=self.capacity,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_experiment_variance(code: str, name: str) -> RegionalExperimentVariance:
    """Starts a regional experiment variance in status planned."""
    return RegionalExperimentVariance(
        code=code,
        name=name,
        tags=[],
        capacity=0,
        owner_id="",
        status=RegionalExperimentVarianceStatus.PLANNED,
    )


class RegionalExperimentVarianceRule(Protocol):
    """A rule a regional experiment variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExperimentVariance) -> list[str]: ...


@dataclass
class RegionalExperimentVarianceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExperimentVariance) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class RegionalExperimentVarianceCodeLengthRule:
    max_length: int

    def check(self, item: RegionalExperimentVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExperimentVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalExperimentVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RegionalExperimentVarianceCodePrefixRule:
    prefix: str

    def check(self, item: RegionalExperimentVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalExperimentVarianceValidator:
    """Runs every rule of a regional experiment variance."""

    rules: list[RegionalExperimentVarianceRule]

    def validate(self, item: RegionalExperimentVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalExperimentVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExperimentVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_experiment_variance_validator() -> RegionalExperimentVarianceValidator:
    return RegionalExperimentVarianceValidator(
        rules=[RegionalExperimentVarianceCapacityRangeRule(min=120, max=86400), RegionalExperimentVarianceCodeLengthRule(max_length=80), RegionalExperimentVarianceAllowedCodeRule(allowed=["strict", "tiered"]), RegionalExperimentVarianceCodePrefixRule(prefix="Q")],
    )


class RegionalExperimentVarianceStore(Protocol):
    """Keeps regional experiment variances by code."""

    def find(self, code: str) -> RegionalExperimentVariance | None: ...

    def save(self, item: RegionalExperimentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExperimentVariance]: ...


@dataclass
class MemoryRegionalExperimentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExperimentVariance]
    order: list[str]

    def find(self, code: str) -> RegionalExperimentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExperimentVariance) -> None:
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

    def list(self) -> list[RegionalExperimentVariance]:
        out: list[RegionalExperimentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_experiment_variance_store() -> RegionalExperimentVarianceStore:
    return MemoryRegionalExperimentVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalExperimentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExperimentVarianceStore
    entries: dict[str, RegionalExperimentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExperimentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExperimentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExperimentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExperimentVariance]:
        return self.inner.list()


def new_cached_regional_experiment_variance_store(
    inner: MemoryRegionalExperimentVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalExperimentVarianceStore:
    return CachedRegionalExperimentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExperimentVarianceQuery:
    """Selects regional experiment variances. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExperimentVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExperimentVariance]) -> list[RegionalExperimentVariance]:
        matched: list[RegionalExperimentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_experiment_variances(
    store: RegionalExperimentVarianceStore,
    query: RegionalExperimentVarianceQuery,
) -> list[RegionalExperimentVariance]:
    return query.apply(store.list())


@dataclass
class RegionalExperimentVarianceView:
    """How screens and exports show a regional experiment variance."""

    code: str
    name: str
    capacity: str
    owner_id: str
    status_label: str


def to_regional_experiment_variance_view(item: RegionalExperimentVariance) -> RegionalExperimentVarianceView:
    return RegionalExperimentVarianceView(
        code=item.code,
        name=truncate(item.name, 80),
        capacity=str(item.capacity),
        owner_id=truncate(item.owner_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_experiment_variance_views(
    items: list[RegionalExperimentVariance],
) -> list[RegionalExperimentVarianceView]:
    views: list[RegionalExperimentVarianceView] = []
    for item in items:
        views.append(to_regional_experiment_variance_view(item))
    return views


def sum_regional_experiment_variance_view(view: RegionalExperimentVarianceView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class RegionalExperimentVarianceReport:
    """Totals of regional experiment variances by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_regional_experiment_variance_report(
    title: str,
    items: list[RegionalExperimentVariance],
    clock: Clock,
) -> RegionalExperimentVarianceReport:
    groups: dict[str, list[RegionalExperimentVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalExperimentVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RegionalExperimentVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalExperimentVarianceService:
    """Moves regional experiment variances through their life cycle and keeps a journal of what it did."""

    store: RegionalExperimentVarianceStore
    validator: RegionalExperimentVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional experiment variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalExperimentVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional experiment variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalExperimentVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_regional_experiment_variance_service(
    store: RegionalExperimentVarianceStore,
    clock: Clock,
) -> RegionalExperimentVarianceService:
    return RegionalExperimentVarianceService(
        store=store,
        validator=default_regional_experiment_variance_validator(),
        clock=clock,
        journal=[],
    )


def regional_experiment_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86724.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86724.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_experiment_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_experiment_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
