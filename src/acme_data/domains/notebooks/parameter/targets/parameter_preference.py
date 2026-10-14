"""Parameter preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterPreferenceStatus(StrEnum):
    """Where a parameter preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterPreference:
    """A parameter preference as the parameter team keeps it."""

    code: str
    name: str
    job_id: str
    duration_minutes: int
    row_count: int
    status: ParameterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterPreferenceStatus) -> bool:
        match self.status:
            case ParameterPreferenceStatus.DRAFT:
                return next_ == ParameterPreferenceStatus.PENDING
            case ParameterPreferenceStatus.PENDING:
                return next_ == ParameterPreferenceStatus.CLOSED
            case ParameterPreferenceStatus.ACTIVE:
                return next_ == ParameterPreferenceStatus.SUSPENDED or next_ == ParameterPreferenceStatus.CLOSED
            case ParameterPreferenceStatus.SUSPENDED:
                return next_ == ParameterPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: ParameterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.row_count) + float(self.duration_minutes), 2)

    def copy(self) -> ParameterPreference:
        return ParameterPreference(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_preference(code: str, name: str) -> ParameterPreference:
    """Starts a parameter preference in status draft."""
    return ParameterPreference(
        code=code,
        name=name,
        job_id="",
        duration_minutes=0,
        row_count=0,
        status=ParameterPreferenceStatus.DRAFT,
    )


class ParameterPreferenceRule(Protocol):
    """A rule a parameter preference must pass. Check returns its problems, or none."""

    def check(self, item: ParameterPreference) -> list[str]: ...


@dataclass
class ParameterPreferenceRequiredNameRule:
    message: str

    def check(self, item: ParameterPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterPreferenceRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ParameterPreference) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterPreferenceRequiredCodeRule:
    message: str

    def check(self, item: ParameterPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterPreferenceValidator:
    """Runs every rule of a parameter preference."""

    rules: list[ParameterPreferenceRule]

    def validate(self, item: ParameterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_preference_validator() -> ParameterPreferenceValidator:
    return ParameterPreferenceValidator(
        rules=[ParameterPreferenceRequiredNameRule(message="parameter preference needs an entry"), ParameterPreferenceRowCountRangeRule(min=64, max=1000), ParameterPreferenceRequiredCodeRule(message="parameter preference needs this field")],
    )


class ParameterPreferenceStore(Protocol):
    """Keeps parameter preferences by code."""

    def find(self, code: str) -> ParameterPreference | None: ...

    def save(self, item: ParameterPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterPreference]: ...


@dataclass
class MemoryParameterPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterPreference]
    order: list[str]

    def find(self, code: str) -> ParameterPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterPreference) -> None:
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

    def list(self) -> list[ParameterPreference]:
        out: list[ParameterPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_preference_store() -> ParameterPreferenceStore:
    return MemoryParameterPreferenceStore(items={}, order=[])


@dataclass
class CachedParameterPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterPreferenceStore
    entries: dict[str, ParameterPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterPreference]:
        return self.inner.list()


def new_cached_parameter_preference_store(
    inner: MemoryParameterPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ParameterPreferenceStore:
    return CachedParameterPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ParameterPreferenceQuery:
    """Selects parameter preferences. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterPreference]) -> list[ParameterPreference]:
        matched: list[ParameterPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_preferences(
    store: ParameterPreferenceStore,
    query: ParameterPreferenceQuery,
) -> list[ParameterPreference]:
    return query.apply(store.list())


class ParameterPreferenceStep(Protocol):
    """One step of the parameter preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterPreference, value: float) -> float: ...


@dataclass
class MinimumParameterPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameParameterPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ParameterPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredParameterPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ParameterPreferenceEngine:
    """Runs the parameter preference steps in order and keeps a trace of each."""

    steps: list[ParameterPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterPreference) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_preference_engine() -> ParameterPreferenceEngine:
    return ParameterPreferenceEngine(
        steps=[MinimumParameterPreferenceAdjuster(minimum=32.8), NameParameterPreferenceAdjuster(factors={"north": 1.32, "central": 0.89}), TieredParameterPreferenceAdjuster(bounds=[3432.0, 3736.0, 5591.0, 7985.0], rates=[0.92, 0.93, 0.86, 1.01])],
        trace=[],
        floor=0.7,
        ceiling=64854.3,
    )


@dataclass
class ParameterPreferenceView:
    """How screens and exports show a parameter preference."""

    code: str
    name: str
    job_id: str
    duration_minutes_text: str
    row_count: str
    status_label: str


def to_parameter_preference_view(item: ParameterPreference) -> ParameterPreferenceView:
    return ParameterPreferenceView(
        code=item.code,
        name=item.name,
        job_id=truncate(item.job_id, 64),
        duration_minutes_text=str(item.duration_minutes),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_preference_views(items: list[ParameterPreference]) -> list[ParameterPreferenceView]:
    views: list[ParameterPreferenceView] = []
    for item in items:
        views.append(to_parameter_preference_view(item))
    return views


def sum_parameter_preference_view(view: ParameterPreferenceView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_duration_minutes) + float(parsed_row_count)


@dataclass
class ParameterPreferenceReport:
    """Totals of parameter preferences by name."""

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


def build_parameter_preference_report(
    title: str,
    items: list[ParameterPreference],
    clock: Clock,
) -> ParameterPreferenceReport:
    groups: dict[str, list[ParameterPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ParameterPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterPreferenceWorkflow:
    """Moves parameter preferences through their life cycle and keeps a journal of what it did."""

    store: ParameterPreferenceStore
    validator: ParameterPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: ParameterPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter preference {code} not found")
        result = self.engine.compute(item)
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


def new_parameter_preference_workflow(store: ParameterPreferenceStore, clock: Clock) -> ParameterPreferenceWorkflow:
    return ParameterPreferenceWorkflow(
        store=store,
        validator=default_parameter_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_preference_engine(),
    )


def probe_parameter_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def parameter_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
