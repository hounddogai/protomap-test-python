"""Experiment targets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentTargetStatus(StrEnum):
    """Where a experiment target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExperimentTarget:
    """A experiment target as the experiment team keeps it."""

    code: str
    name: str
    phone: str
    region: str
    capacity: int
    null_ratio: float
    pinned: bool
    ratio: float
    batch_size: int
    label: str
    minimum: float
    status: ExperimentTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExperimentTargetStatus) -> bool:
        match self.status:
            case ExperimentTargetStatus.DRAFT:
                return next_ == ExperimentTargetStatus.ACTIVE
            case ExperimentTargetStatus.PENDING:
                return next_ == ExperimentTargetStatus.SUSPENDED or next_ == ExperimentTargetStatus.CLOSED
            case ExperimentTargetStatus.ACTIVE:
                match next_:
                    case ExperimentTargetStatus.SUSPENDED | ExperimentTargetStatus.CLOSED:
                        return True
                return False
            case ExperimentTargetStatus.SUSPENDED:
                match next_:
                    case ExperimentTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.capacity) - self.ratio, 2)

    def copy(self) -> ExperimentTarget:
        return ExperimentTarget(
            code=self.code,
            name=self.name,
            phone=self.phone,
            region=self.region,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            pinned=self.pinned,
            ratio=self.ratio,
            batch_size=self.batch_size,
            label=self.label,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_experiment_target(code: str, name: str) -> ExperimentTarget:
    """Starts a experiment target in status draft."""
    return ExperimentTarget(
        code=code,
        name=name,
        phone="",
        region="",
        capacity=0,
        null_ratio=0.0,
        pinned=False,
        ratio=0.0,
        batch_size=0,
        label="",
        minimum=0.0,
        status=ExperimentTargetStatus.DRAFT,
    )


class ExperimentTargetRule(Protocol):
    """A rule a experiment target must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentTarget) -> list[str]: ...


@dataclass
class ExperimentTargetRequiredRegionRule:
    message: str

    def check(self, item: ExperimentTarget) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentTargetRequiredNameRule:
    message: str

    def check(self, item: ExperimentTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentTargetPhoneLengthRule:
    max_length: int

    def check(self, item: ExperimentTarget) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentTargetValidator:
    """Runs every rule of a experiment target."""

    rules: list[ExperimentTargetRule]

    def validate(self, item: ExperimentTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_target_validator() -> ExperimentTargetValidator:
    return ExperimentTargetValidator(
        rules=[ExperimentTargetRequiredRegionRule(message="experiment target needs an entry"), ExperimentTargetRequiredNameRule(message="experiment target needs a value"), ExperimentTargetPhoneLengthRule(max_length=120)],
    )


class ExperimentTargetStore(Protocol):
    """Keeps experiment targets by code."""

    def find(self, code: str) -> ExperimentTarget | None: ...

    def save(self, item: ExperimentTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentTarget]: ...


@dataclass
class MemoryExperimentTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentTarget]
    order: list[str]

    def find(self, code: str) -> ExperimentTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentTarget) -> None:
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

    def list(self) -> list[ExperimentTarget]:
        out: list[ExperimentTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_target_store() -> ExperimentTargetStore:
    return MemoryExperimentTargetStore(items={}, order=[])


@dataclass
class CachedExperimentTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentTargetStore
    entries: dict[str, ExperimentTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentTarget]:
        return self.inner.list()


def new_cached_experiment_target_store(
    inner: MemoryExperimentTargetStore,
    ttl: int,
    clock: Clock,
) -> ExperimentTargetStore:
    return CachedExperimentTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentTargetQuery:
    """Selects experiment targets. Empty fields match all."""

    region: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentTarget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentTarget]) -> list[ExperimentTarget]:
        matched: list[ExperimentTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_targets(store: ExperimentTargetStore, query: ExperimentTargetQuery) -> list[ExperimentTarget]:
    return query.apply(store.list())


class ExperimentTargetModifier(Protocol):
    """One step of the experiment target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentTarget, value: float) -> float: ...


@dataclass
class ExperimentTargetNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ExperimentTarget, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapExperimentTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExperimentTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExperimentTargetEngine:
    """Runs the experiment target steps in order and keeps a trace of each."""

    steps: list[ExperimentTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExperimentTarget) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_experiment_target_engine() -> ExperimentTargetEngine:
    return ExperimentTargetEngine(
        steps=[ExperimentTargetNullRatioOffsetAdjuster(weight=1.22), CapExperimentTargetAdjuster(cap=36134.0), TieredExperimentTargetAdjuster(bounds=[706.0, 3659.0, 4362.0, 8630.0], rates=[1.11, 1.11, 0.91, 0.84])],
        trace=[],
        floor=3.1,
        ceiling=63237.1,
    )


@dataclass
class ExperimentTargetView:
    """How screens and exports show a experiment target."""

    code: str
    name_text: str
    phone: str
    region: str
    capacity: str
    null_ratio: str
    pinned: str
    ratio_text: str
    batch_size: str
    label: str
    minimum: str
    status_label: str


def to_experiment_target_view(item: ExperimentTarget) -> ExperimentTargetView:
    return ExperimentTargetView(
        code=item.code,
        name_text=item.name,
        phone=truncate(item.phone, 120),
        region=truncate(item.region, 80),
        capacity=str(item.capacity),
        null_ratio=format(item.null_ratio, ".2f"),
        pinned=f"{item.pinned}",
        ratio_text=format(item.ratio, ".2f"),
        batch_size=str(item.batch_size),
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_target_views(items: list[ExperimentTarget]) -> list[ExperimentTargetView]:
    views: list[ExperimentTargetView] = []
    for item in items:
        views.append(to_experiment_target_view(item))
    return views


def sum_experiment_target_view(view: ExperimentTargetView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_null_ratio = float(view.null_ratio)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_capacity) + parsed_null_ratio + parsed_ratio


@dataclass
class ExperimentTargetReport:
    """Totals of experiment targets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_experiment_target_report(
    title: str,
    items: list[ExperimentTarget],
    clock: Clock,
) -> ExperimentTargetReport:
    groups: dict[str, list[ExperimentTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ExperimentTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentTargetWorkflow:
    """Moves experiment targets through their life cycle and keeps a journal of what it did."""

    store: ExperimentTargetStore
    validator: ExperimentTargetValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentTargetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentTargetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment target {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_experiment_target_workflow(store: ExperimentTargetStore, clock: Clock) -> ExperimentTargetWorkflow:
    return ExperimentTargetWorkflow(
        store=store,
        validator=default_experiment_target_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_target_engine(),
    )


def experiment_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_experiment_target_code(code: str) -> str:
    """Puts a experiment target code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"
