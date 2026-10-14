"""Strict parameter cycles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictParameterCycleStatus(StrEnum):
    """Where a strict parameter cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictParameterCycle:
    """One strict parameter cycle, with what the planners need to act on it."""

    code: str
    name: str
    weight: float
    partition: str
    title: str
    status: StrictParameterCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictParameterCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictParameterCycleStatus) -> bool:
        match self.status:
            case StrictParameterCycleStatus.OPEN:
                return next_ == StrictParameterCycleStatus.RESOLVED or next_ == StrictParameterCycleStatus.REOPENED
            case StrictParameterCycleStatus.IN_REVIEW:
                match next_:
                    case StrictParameterCycleStatus.REOPENED:
                        return True
                return False
            case StrictParameterCycleStatus.RESOLVED:
                return next_ == StrictParameterCycleStatus.REOPENED
            case StrictParameterCycleStatus.REOPENED:
                return next_ == StrictParameterCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictParameterCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict parameter cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> StrictParameterCycle:
        return StrictParameterCycle(
            code=self.code,
            name=self.name,
            weight=self.weight,
            partition=self.partition,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_parameter_cycle(code: str, name: str) -> StrictParameterCycle:
    """Starts a strict parameter cycle in status open."""
    return StrictParameterCycle(
        code=code,
        name=name,
        weight=0.0,
        partition="",
        title="",
        status=StrictParameterCycleStatus.OPEN,
    )


class StrictParameterCycleRule(Protocol):
    """A rule a strict parameter cycle must pass. Check returns its problems, or none."""

    def check(self, item: StrictParameterCycle) -> list[str]: ...


@dataclass
class StrictParameterCycleWeightRangeRule:
    min: float
    max: float

    def check(self, item: StrictParameterCycle) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictParameterCycleRequiredPartitionRule:
    message: str

    def check(self, item: StrictParameterCycle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterCycleRequiredNameRule:
    message: str

    def check(self, item: StrictParameterCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterCyclePartitionLengthRule:
    max_length: int

    def check(self, item: StrictParameterCycle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterCycleCodePrefixRule:
    prefix: str

    def check(self, item: StrictParameterCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictParameterCycleValidator:
    """Runs every rule of a strict parameter cycle."""

    rules: list[StrictParameterCycleRule]

    def validate(self, item: StrictParameterCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictParameterCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictParameterCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_parameter_cycle_validator() -> StrictParameterCycleValidator:
    return StrictParameterCycleValidator(
        rules=[StrictParameterCycleWeightRangeRule(min=5.1, max=4247.5), StrictParameterCycleRequiredPartitionRule(message="strict parameter cycle needs this field"), StrictParameterCycleRequiredNameRule(message="strict parameter cycle needs a value"), StrictParameterCyclePartitionLengthRule(max_length=80), StrictParameterCycleCodePrefixRule(prefix="ACM")],
    )


class StrictParameterCycleStore(Protocol):
    """Keeps strict parameter cycles by code."""

    def find(self, code: str) -> StrictParameterCycle | None: ...

    def save(self, item: StrictParameterCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictParameterCycle]: ...


@dataclass
class MemoryStrictParameterCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictParameterCycle]
    order: list[str]

    def find(self, code: str) -> StrictParameterCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictParameterCycle) -> None:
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

    def list(self) -> list[StrictParameterCycle]:
        out: list[StrictParameterCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_parameter_cycle_store() -> StrictParameterCycleStore:
    return MemoryStrictParameterCycleStore(items={}, order=[])


@dataclass
class CachedStrictParameterCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictParameterCycleStore
    entries: dict[str, StrictParameterCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictParameterCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictParameterCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictParameterCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictParameterCycle]:
        return self.inner.list()


def new_cached_strict_parameter_cycle_store(
    inner: MemoryStrictParameterCycleStore,
    ttl: int,
    clock: Clock,
) -> StrictParameterCycleStore:
    return CachedStrictParameterCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictParameterCycleQuery:
    """Selects strict parameter cycles. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictParameterCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictParameterCycle]) -> list[StrictParameterCycle]:
        matched: list[StrictParameterCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_parameter_cycles(
    store: StrictParameterCycleStore,
    query: StrictParameterCycleQuery,
) -> list[StrictParameterCycle]:
    return query.apply(store.list())


@dataclass
class StrictParameterCycleView:
    """How screens and exports show a strict parameter cycle."""

    code: str
    name: str
    weight: str
    partition: str
    title_text: str
    status_label: str


def to_strict_parameter_cycle_view(item: StrictParameterCycle) -> StrictParameterCycleView:
    return StrictParameterCycleView(
        code=truncate(item.code, 64),
        name=item.name,
        weight=format(item.weight, ".2f"),
        partition=truncate(item.partition, 40),
        title_text=truncate(item.title, 120),
        status_label=f"{item.status}".upper(),
    )


def to_strict_parameter_cycle_views(items: list[StrictParameterCycle]) -> list[StrictParameterCycleView]:
    views: list[StrictParameterCycleView] = []
    for item in items:
        views.append(to_strict_parameter_cycle_view(item))
    return views


def sum_strict_parameter_cycle_view(view: StrictParameterCycleView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class StrictParameterCycleReport:
    """Totals of strict parameter cycles by name."""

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


def build_strict_parameter_cycle_report(
    title: str,
    items: list[StrictParameterCycle],
    clock: Clock,
) -> StrictParameterCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictParameterCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictParameterCycleCoordinator:
    """Moves strict parameter cycles through their life cycle and keeps a journal of what it did."""

    store: StrictParameterCycleStore
    validator: StrictParameterCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictParameterCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict parameter cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictParameterCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_strict_parameter_cycle_coordinator(
    store: StrictParameterCycleStore,
    clock: Clock,
) -> StrictParameterCycleCoordinator:
    return StrictParameterCycleCoordinator(
        store=store,
        validator=default_strict_parameter_cycle_validator(),
        clock=clock,
        journal=[],
    )


def strict_parameter_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82212.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82212.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_parameter_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-parameter-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
