"""Manual certification rollups: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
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


class ManualCertificationRollupStatus(StrEnum):
    """Where a manual certification rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualCertificationRollup:
    """A manual certification rollup as the certification team keeps it."""

    code: str
    title: str
    partition: str
    phone: str
    category: str
    weight: float
    status: ManualCertificationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCertificationRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualCertificationRollupStatus) -> bool:
        match self.status:
            case ManualCertificationRollupStatus.DRAFT:
                return next_ == ManualCertificationRollupStatus.SUSPENDED
            case ManualCertificationRollupStatus.PENDING:
                match next_:
                    case ManualCertificationRollupStatus.ACTIVE:
                        return True
                return False
            case ManualCertificationRollupStatus.ACTIVE:
                return next_ == ManualCertificationRollupStatus.SUSPENDED or next_ == ManualCertificationRollupStatus.CLOSED
            case ManualCertificationRollupStatus.SUSPENDED:
                return next_ == ManualCertificationRollupStatus.CLOSED
        return False

    def move_to(self, next_: ManualCertificationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual certification rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> ManualCertificationRollup:
        return ManualCertificationRollup(
            code=self.code,
            title=self.title,
            partition=self.partition,
            phone=self.phone,
            category=self.category,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_certification_rollup(code: str, title: str) -> ManualCertificationRollup:
    """Starts a manual certification rollup in status draft."""
    return ManualCertificationRollup(
        code=code,
        title=title,
        partition="",
        phone="",
        category="",
        weight=0.0,
        status=ManualCertificationRollupStatus.DRAFT,
    )


class ManualCertificationRollupRule(Protocol):
    """A rule a manual certification rollup must pass. Check returns its problems, or none."""

    def check(self, item: ManualCertificationRollup) -> list[str]: ...


@dataclass
class ManualCertificationRollupCodePrefixRule:
    prefix: str

    def check(self, item: ManualCertificationRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCertificationRollupPartitionLengthRule:
    max_length: int

    def check(self, item: ManualCertificationRollup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCertificationRollupWeightRangeRule:
    min: float
    max: float

    def check(self, item: ManualCertificationRollup) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCertificationRollupPhoneLengthRule:
    max_length: int

    def check(self, item: ManualCertificationRollup) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCertificationRollupRequiredPhoneRule:
    message: str

    def check(self, item: ManualCertificationRollup) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCertificationRollupRequiredTitleRule:
    message: str

    def check(self, item: ManualCertificationRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCertificationRollupValidator:
    """Runs every rule of a manual certification rollup."""

    rules: list[ManualCertificationRollupRule]

    def validate(self, item: ManualCertificationRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCertificationRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCertificationRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_certification_rollup_validator() -> ManualCertificationRollupValidator:
    return ManualCertificationRollupValidator(
        rules=[ManualCertificationRollupCodePrefixRule(prefix="ACM"), ManualCertificationRollupPartitionLengthRule(max_length=86400), ManualCertificationRollupWeightRangeRule(min=3.3, max=4257.6), ManualCertificationRollupPhoneLengthRule(max_length=80), ManualCertificationRollupRequiredPhoneRule(message="manual certification rollup needs an entry"), ManualCertificationRollupRequiredTitleRule(message="manual certification rollup needs an entry")],
    )


class ManualCertificationRollupStore(Protocol):
    """Keeps manual certification rollups by code."""

    def find(self, code: str) -> ManualCertificationRollup | None: ...

    def save(self, item: ManualCertificationRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCertificationRollup]: ...


@dataclass
class MemoryManualCertificationRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCertificationRollup]
    order: list[str]

    def find(self, code: str) -> ManualCertificationRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCertificationRollup) -> None:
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

    def list(self) -> list[ManualCertificationRollup]:
        out: list[ManualCertificationRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_certification_rollup_store() -> ManualCertificationRollupStore:
    return MemoryManualCertificationRollupStore(items={}, order=[])


@dataclass
class CachedManualCertificationRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCertificationRollupStore
    entries: dict[str, ManualCertificationRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCertificationRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCertificationRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCertificationRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCertificationRollup]:
        return self.inner.list()


def new_cached_manual_certification_rollup_store(
    inner: MemoryManualCertificationRollupStore,
    ttl: int,
    clock: Clock,
) -> ManualCertificationRollupStore:
    return CachedManualCertificationRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCertificationRollupQuery:
    """Selects manual certification rollups. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCertificationRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCertificationRollup]) -> list[ManualCertificationRollup]:
        matched: list[ManualCertificationRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_certification_rollups(
    store: ManualCertificationRollupStore,
    query: ManualCertificationRollupQuery,
) -> list[ManualCertificationRollup]:
    return query.apply(store.list())


class ManualCertificationRollupModifier(Protocol):
    """One step of the manual certification rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCertificationRollup, value: float) -> float: ...


@dataclass
class RoundingManualCertificationRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCertificationRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualCertificationRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCertificationRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryManualCertificationRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ManualCertificationRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualCertificationRollupEngine:
    """Runs the manual certification rollup steps in order and keeps a trace of each."""

    steps: list[ManualCertificationRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualCertificationRollup) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCertificationRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_certification_rollup_engine() -> ManualCertificationRollupEngine:
    return ManualCertificationRollupEngine(
        steps=[RoundingManualCertificationRollupAdjuster(step=5.0), TieredManualCertificationRollupAdjuster(bounds=[5674.0, 6518.0, 9589.0], rates=[0.83, 1.11, 0.99]), CategoryManualCertificationRollupAdjuster(factors={"south": 0.89})],
        trace=[],
        floor=1.8,
        ceiling=99433.7,
    )


@dataclass
class ManualCertificationRollupView:
    """How screens and exports show a manual certification rollup."""

    code: str
    title: str
    partition_text: str
    phone: str
    category: str
    weight_text: str
    status_label: str


def to_manual_certification_rollup_view(item: ManualCertificationRollup) -> ManualCertificationRollupView:
    return ManualCertificationRollupView(
        code=item.code,
        title=item.title,
        partition_text=truncate(item.partition, 64),
        phone=item.phone,
        category=item.category,
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_certification_rollup_views(
    items: list[ManualCertificationRollup],
) -> list[ManualCertificationRollupView]:
    views: list[ManualCertificationRollupView] = []
    for item in items:
        views.append(to_manual_certification_rollup_view(item))
    return views


def sum_manual_certification_rollup_view(view: ManualCertificationRollupView) -> float:
    parsed_weight = float(view.weight_text)
    return parsed_weight


@dataclass
class ManualCertificationRollupReport:
    """Totals of manual certification rollups by category."""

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


def build_manual_certification_rollup_report(
    title: str,
    items: list[ManualCertificationRollup],
    clock: Clock,
) -> ManualCertificationRollupReport:
    groups: dict[str, list[ManualCertificationRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualCertificationRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualCertificationRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualCertificationRollupWorkflow:
    """Moves manual certification rollups through their life cycle and keeps a journal of what it did."""

    store: ManualCertificationRollupStore
    validator: ManualCertificationRollupValidator
    clock: Clock
    journal: list[str]
    engine: ManualCertificationRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualCertificationRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualCertificationRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification rollup {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_manual_certification_rollup_workflow(
    store: ManualCertificationRollupStore,
    clock: Clock,
) -> ManualCertificationRollupWorkflow:
    return ManualCertificationRollupWorkflow(
        store=store,
        validator=default_manual_certification_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_certification_rollup_engine(),
    )


def manual_certification_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34729.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34729.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_certification_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def manual_certification_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
