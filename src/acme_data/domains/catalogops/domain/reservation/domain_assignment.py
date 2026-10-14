"""Domain assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainAssignmentStatus(StrEnum):
    """Where a domain assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DomainAssignment:
    """The record of a domain assignment and its current status."""

    code: str
    name: str
    grace_days: int
    sequence: int
    drift: float
    ceiling: float
    cost: float
    updated_at: int
    capacity: int
    status: DomainAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DomainAssignmentStatus) -> bool:
        match self.status:
            case DomainAssignmentStatus.CREATED:
                return next_ == DomainAssignmentStatus.PUBLISHED or next_ == DomainAssignmentStatus.RETIRED
            case DomainAssignmentStatus.VALIDATED:
                return next_ == DomainAssignmentStatus.PUBLISHED or next_ == DomainAssignmentStatus.RETIRED
            case DomainAssignmentStatus.PUBLISHED:
                match next_:
                    case DomainAssignmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'domain assignment'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.drift + float(self.updated_at), 2)

    def copy(self) -> DomainAssignment:
        return DomainAssignment(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            sequence=self.sequence,
            drift=self.drift,
            ceiling=self.ceiling,
            cost=self.cost,
            updated_at=self.updated_at,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_domain_assignment(code: str, name: str) -> DomainAssignment:
    """Starts a domain assignment in status created."""
    return DomainAssignment(
        code=code,
        name=name,
        grace_days=0,
        sequence=0,
        drift=0.0,
        ceiling=0.0,
        cost=0.0,
        updated_at=0,
        capacity=0,
        status=DomainAssignmentStatus.CREATED,
    )


class DomainAssignmentRule(Protocol):
    """A rule a domain assignment must pass. Check returns its problems, or none."""

    def check(self, item: DomainAssignment) -> list[str]: ...


@dataclass
class DomainAssignmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DomainAssignment) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainAssignmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: DomainAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class DomainAssignmentNameLengthRule:
    max_length: int

    def check(self, item: DomainAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainAssignmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: DomainAssignment) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: DomainAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainAssignmentValidator:
    """Runs every rule of a domain assignment."""

    rules: list[DomainAssignmentRule]

    def validate(self, item: DomainAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_assignment_validator() -> DomainAssignmentValidator:
    return DomainAssignmentValidator(
        rules=[DomainAssignmentSequenceRangeRule(min=120, max=86400), DomainAssignmentAllowedNameRule(allowed=[]), DomainAssignmentNameLengthRule(max_length=86400), DomainAssignmentDriftRangeRule(min=3.2, max=4995.9), DomainAssignmentCodePrefixRule(prefix="REF")],
    )


class DomainAssignmentStore(Protocol):
    """Keeps domain assignments by code."""

    def find(self, code: str) -> DomainAssignment | None: ...

    def save(self, item: DomainAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainAssignment]: ...


@dataclass
class MemoryDomainAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainAssignment]
    order: list[str]

    def find(self, code: str) -> DomainAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainAssignment) -> None:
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

    def list(self) -> list[DomainAssignment]:
        out: list[DomainAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_assignment_store() -> DomainAssignmentStore:
    return MemoryDomainAssignmentStore(items={}, order=[])


@dataclass
class CachedDomainAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainAssignmentStore
    entries: dict[str, DomainAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainAssignment]:
        return self.inner.list()


def new_cached_domain_assignment_store(
    inner: MemoryDomainAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DomainAssignmentStore:
    return CachedDomainAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainAssignmentQuery:
    """Selects domain assignments. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainAssignment]) -> list[DomainAssignment]:
        matched: list[DomainAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_assignments(store: DomainAssignmentStore, query: DomainAssignmentQuery) -> list[DomainAssignment]:
    return query.apply(store.list())


class DomainAssignmentFactor(Protocol):
    """One step of the domain assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainAssignment, value: float) -> float: ...


@dataclass
class RoundingDomainAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDomainAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDomainAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDomainAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainAssignmentEngine:
    """Runs the domain assignment steps in order and keeps a trace of each."""

    steps: list[DomainAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainAssignment) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_assignment_engine(flags: Registry) -> DomainAssignmentEngine:
    return DomainAssignmentEngine(
        steps=[RoundingDomainAssignmentAdjuster(step=5.0), PercentDomainAssignmentAdjuster(percent=-18.6), FlaggedDomainAssignmentAdjuster(flags=flags, flag="domain-assignment-default", percent=-4.4), MinimumDomainAssignmentAdjuster(minimum=14.5)],
        trace=[],
        floor=1.9,
        ceiling=8295.9,
    )


@dataclass
class DomainAssignmentView:
    """How screens and exports show a domain assignment."""

    code: str
    name_text: str
    grace_days: str
    sequence: str
    drift: str
    ceiling: str
    cost: str
    updated_at: str
    capacity: str
    status_label: str


def to_domain_assignment_view(item: DomainAssignment) -> DomainAssignmentView:
    return DomainAssignmentView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 64),
        grace_days=str(item.grace_days),
        sequence=str(item.sequence),
        drift=format(item.drift, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        cost=format(item.cost, ".2f"),
        updated_at=str(item.updated_at),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_domain_assignment_views(items: list[DomainAssignment]) -> list[DomainAssignmentView]:
    views: list[DomainAssignmentView] = []
    for item in items:
        views.append(to_domain_assignment_view(item))
    return views


def sum_domain_assignment_view(view: DomainAssignmentView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_sequence = int(view.sequence)
    parsed_drift = float(view.drift)
    return float(parsed_grace_days) + float(parsed_sequence) + parsed_drift


@dataclass
class DomainAssignmentReport:
    """Totals of domain assignments by name."""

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


def build_domain_assignment_report(
    title: str,
    items: list[DomainAssignment],
    clock: Clock,
) -> DomainAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DomainAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainAssignmentDesk:
    """Moves domain assignments through their life cycle and keeps a journal of what it did."""

    store: DomainAssignmentStore
    validator: DomainAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: DomainAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain assignment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_domain_assignment_desk(store: DomainAssignmentStore, clock: Clock, flags: Registry) -> DomainAssignmentDesk:
    return DomainAssignmentDesk(
        store=store,
        validator=default_domain_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_assignment_engine(flags),
    )


def domain_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_domain_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_domain_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
