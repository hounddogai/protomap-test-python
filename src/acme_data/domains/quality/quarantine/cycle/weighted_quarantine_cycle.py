"""Weighted quarantine cycles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedQuarantineCycleStatus(StrEnum):
    """Where a weighted quarantine cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedQuarantineCycle:
    """A weighted quarantine cycle as the quarantine team keeps it."""

    code: str
    name: str
    contact_email: str
    version: int
    priority: int
    batch_size: int
    status: WeightedQuarantineCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQuarantineCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedQuarantineCycleStatus) -> bool:
        match self.status:
            case WeightedQuarantineCycleStatus.CREATED:
                return next_ == WeightedQuarantineCycleStatus.VALIDATED or next_ == WeightedQuarantineCycleStatus.PUBLISHED
            case WeightedQuarantineCycleStatus.VALIDATED:
                match next_:
                    case WeightedQuarantineCycleStatus.PUBLISHED | WeightedQuarantineCycleStatus.RETIRED:
                        return True
                return False
            case WeightedQuarantineCycleStatus.PUBLISHED:
                match next_:
                    case WeightedQuarantineCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedQuarantineCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted quarantine cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.version) - float(self.batch_size), 2)

    def copy(self) -> WeightedQuarantineCycle:
        return WeightedQuarantineCycle(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            version=self.version,
            priority=self.priority,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_quarantine_cycle(code: str, name: str) -> WeightedQuarantineCycle:
    """Starts a weighted quarantine cycle in status created."""
    return WeightedQuarantineCycle(
        code=code,
        name=name,
        contact_email="",
        version=0,
        priority=0,
        batch_size=0,
        status=WeightedQuarantineCycleStatus.CREATED,
    )


class WeightedQuarantineCycleRule(Protocol):
    """A rule a weighted quarantine cycle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQuarantineCycle) -> list[str]: ...


@dataclass
class WeightedQuarantineCycleAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: WeightedQuarantineCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is blocked"]
        return []


@dataclass
class WeightedQuarantineCycleNameLengthRule:
    max_length: int

    def check(self, item: WeightedQuarantineCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQuarantineCycleRequiredNameRule:
    message: str

    def check(self, item: WeightedQuarantineCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQuarantineCycleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedQuarantineCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQuarantineCyclePriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedQuarantineCycle) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQuarantineCycleValidator:
    """Runs every rule of a weighted quarantine cycle."""

    rules: list[WeightedQuarantineCycleRule]

    def validate(self, item: WeightedQuarantineCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedQuarantineCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQuarantineCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_quarantine_cycle_validator() -> WeightedQuarantineCycleValidator:
    return WeightedQuarantineCycleValidator(
        rules=[WeightedQuarantineCycleAllowedContactEmailRule(allowed=[]), WeightedQuarantineCycleNameLengthRule(max_length=86400), WeightedQuarantineCycleRequiredNameRule(message="weighted quarantine cycle needs this field"), WeightedQuarantineCycleCodeLengthRule(max_length=64), WeightedQuarantineCyclePriorityRangeRule(min=16, max=80)],
    )


class WeightedQuarantineCycleStore(Protocol):
    """Keeps weighted quarantine cycles by code."""

    def find(self, code: str) -> WeightedQuarantineCycle | None: ...

    def save(self, item: WeightedQuarantineCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQuarantineCycle]: ...


@dataclass
class MemoryWeightedQuarantineCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQuarantineCycle]
    order: list[str]

    def find(self, code: str) -> WeightedQuarantineCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQuarantineCycle) -> None:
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

    def list(self) -> list[WeightedQuarantineCycle]:
        out: list[WeightedQuarantineCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_quarantine_cycle_store() -> WeightedQuarantineCycleStore:
    return MemoryWeightedQuarantineCycleStore(items={}, order=[])


@dataclass
class CachedWeightedQuarantineCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQuarantineCycleStore
    entries: dict[str, WeightedQuarantineCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQuarantineCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQuarantineCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQuarantineCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQuarantineCycle]:
        return self.inner.list()


def new_cached_weighted_quarantine_cycle_store(
    inner: MemoryWeightedQuarantineCycleStore,
    ttl: int,
    clock: Clock,
) -> WeightedQuarantineCycleStore:
    return CachedWeightedQuarantineCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQuarantineCycleQuery:
    """Selects weighted quarantine cycles. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQuarantineCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQuarantineCycle]) -> list[WeightedQuarantineCycle]:
        matched: list[WeightedQuarantineCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_quarantine_cycles(
    store: WeightedQuarantineCycleStore,
    query: WeightedQuarantineCycleQuery,
) -> list[WeightedQuarantineCycle]:
    return query.apply(store.list())


@dataclass
class WeightedQuarantineCycleReport:
    """Totals of weighted quarantine cycles by name."""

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


def build_weighted_quarantine_cycle_report(
    title: str,
    items: list[WeightedQuarantineCycle],
    clock: Clock,
) -> WeightedQuarantineCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedQuarantineCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedQuarantineCycleService:
    """Moves weighted quarantine cycles through their life cycle and keeps a journal of what it did."""

    store: WeightedQuarantineCycleStore
    validator: WeightedQuarantineCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted quarantine cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedQuarantineCycleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted quarantine cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedQuarantineCycleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_weighted_quarantine_cycle_service(
    store: WeightedQuarantineCycleStore,
    clock: Clock,
) -> WeightedQuarantineCycleService:
    return WeightedQuarantineCycleService(
        store=store,
        validator=default_weighted_quarantine_cycle_validator(),
        clock=clock,
        journal=[],
    )


def classify_weighted_quarantine_cycle(score: float) -> str:
    """Names the band a weighted quarantine cycle score falls in."""
    if score < 2.6:
        return "high"
    if score < 93.4:
        return "ok"
    return "minimal"


def probe_weighted_quarantine_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-quarantine-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
