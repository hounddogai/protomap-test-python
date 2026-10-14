"""Primary join path assignments: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryJoinPathAssignmentStatus(StrEnum):
    """Where a primary join path assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryJoinPathAssignment:
    """One primary join path assignment, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    minimum: float
    external_ref: str
    expires_at: int
    budget: float
    margin: float
    accuracy: float
    owner_team: str
    sequence: int
    status: PrimaryJoinPathAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryJoinPathAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryJoinPathAssignmentStatus) -> bool:
        match self.status:
            case PrimaryJoinPathAssignmentStatus.DRAFT:
                match next_:
                    case PrimaryJoinPathAssignmentStatus.CLOSED:
                        return True
                return False
            case PrimaryJoinPathAssignmentStatus.PENDING:
                match next_:
                    case PrimaryJoinPathAssignmentStatus.ACTIVE | PrimaryJoinPathAssignmentStatus.SUSPENDED:
                        return True
                return False
            case PrimaryJoinPathAssignmentStatus.ACTIVE:
                match next_:
                    case PrimaryJoinPathAssignmentStatus.SUSPENDED:
                        return True
                return False
            case PrimaryJoinPathAssignmentStatus.SUSPENDED:
                return next_ == PrimaryJoinPathAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryJoinPathAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary join path assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'primary join path assignment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.accuracy * float(self.sequence), 2)

    def copy(self) -> PrimaryJoinPathAssignment:
        return PrimaryJoinPathAssignment(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            minimum=self.minimum,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            budget=self.budget,
            margin=self.margin,
            accuracy=self.accuracy,
            owner_team=self.owner_team,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_join_path_assignment(code: str, title: str) -> PrimaryJoinPathAssignment:
    """Starts a primary join path assignment in status draft."""
    return PrimaryJoinPathAssignment(
        code=code,
        title=title,
        attributes={},
        minimum=0.0,
        external_ref="",
        expires_at=0,
        budget=0.0,
        margin=0.0,
        accuracy=0.0,
        owner_team="",
        sequence=0,
        status=PrimaryJoinPathAssignmentStatus.DRAFT,
    )


class PrimaryJoinPathAssignmentRule(Protocol):
    """A rule a primary join path assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryJoinPathAssignment) -> list[str]: ...


@dataclass
class PrimaryJoinPathAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryJoinPathAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryJoinPathAssignmentMarginRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryJoinPathAssignment) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PrimaryJoinPathAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryJoinPathAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryJoinPathAssignmentValidator:
    """Runs every rule of a primary join path assignment."""

    rules: list[PrimaryJoinPathAssignmentRule]

    def validate(self, item: PrimaryJoinPathAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryJoinPathAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryJoinPathAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_join_path_assignment_validator() -> PrimaryJoinPathAssignmentValidator:
    return PrimaryJoinPathAssignmentValidator(
        rules=[PrimaryJoinPathAssignmentRequiredCodeRule(message="primary join path assignment needs a value"), PrimaryJoinPathAssignmentMarginRangeRule(min=9.4, max=3868.4), PrimaryJoinPathAssignmentCodePrefixRule(prefix="X")],
    )


class PrimaryJoinPathAssignmentStore(Protocol):
    """Keeps primary join path assignments by code."""

    def find(self, code: str) -> PrimaryJoinPathAssignment | None: ...

    def save(self, item: PrimaryJoinPathAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryJoinPathAssignment]: ...


@dataclass
class MemoryPrimaryJoinPathAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryJoinPathAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryJoinPathAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryJoinPathAssignment) -> None:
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

    def list(self) -> list[PrimaryJoinPathAssignment]:
        out: list[PrimaryJoinPathAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_join_path_assignment_store() -> PrimaryJoinPathAssignmentStore:
    return MemoryPrimaryJoinPathAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryJoinPathAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryJoinPathAssignmentStore
    entries: dict[str, PrimaryJoinPathAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryJoinPathAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryJoinPathAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryJoinPathAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryJoinPathAssignment]:
        return self.inner.list()


def new_cached_primary_join_path_assignment_store(
    inner: MemoryPrimaryJoinPathAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryJoinPathAssignmentStore:
    return CachedPrimaryJoinPathAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryJoinPathAssignmentQuery:
    """Selects primary join path assignments. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryJoinPathAssignment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryJoinPathAssignment]) -> list[PrimaryJoinPathAssignment]:
        matched: list[PrimaryJoinPathAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_join_path_assignments(
    store: PrimaryJoinPathAssignmentStore,
    query: PrimaryJoinPathAssignmentQuery,
) -> list[PrimaryJoinPathAssignment]:
    return query.apply(store.list())


class PrimaryJoinPathAssignmentModifier(Protocol):
    """One step of the primary join path assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryJoinPathAssignment, value: float) -> float: ...


@dataclass
class FlaggedPrimaryJoinPathAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryJoinPathAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryJoinPathAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryJoinPathAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryJoinPathAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryJoinPathAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryJoinPathAssignmentEngine:
    """Runs the primary join path assignment steps in order and keeps a trace of each."""

    steps: list[PrimaryJoinPathAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryJoinPathAssignment) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[PrimaryJoinPathAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_join_path_assignment_engine(flags: Registry) -> PrimaryJoinPathAssignmentEngine:
    return PrimaryJoinPathAssignmentEngine(
        steps=[FlaggedPrimaryJoinPathAssignmentAdjuster(flags=flags, flag="primary-join-path-assignment-batched", percent=-0.1), PercentPrimaryJoinPathAssignmentAdjuster(percent=-13.4), CapPrimaryJoinPathAssignmentAdjuster(cap=35305.0)],
        trace=[],
        floor=4.1,
        ceiling=25889.4,
    )


@dataclass
class PrimaryJoinPathAssignmentReport:
    """Totals of primary join path assignments by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_primary_join_path_assignment_report(
    title: str,
    items: list[PrimaryJoinPathAssignment],
    clock: Clock,
) -> PrimaryJoinPathAssignmentReport:
    groups: dict[str, list[PrimaryJoinPathAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryJoinPathAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PrimaryJoinPathAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryJoinPathAssignmentManager:
    """Moves primary join path assignments through their life cycle and keeps a journal of what it did."""

    store: PrimaryJoinPathAssignmentStore
    validator: PrimaryJoinPathAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryJoinPathAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryJoinPathAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryJoinPathAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path assignment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_join_path_assignment_manager(
    store: PrimaryJoinPathAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryJoinPathAssignmentManager:
    return PrimaryJoinPathAssignmentManager(
        store=store,
        validator=default_primary_join_path_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_join_path_assignment_engine(flags),
    )


def merge_primary_join_path_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_join_path_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_primary_join_path_assignment(score: float) -> str:
    """Names the band a primary join path assignment score falls in."""
    if score < 14.3:
        return "minimal"
    if score < 21.0:
        return "critical"
    if score < 21.8:
        return "medium"
    if score < 37.1:
        return "ok"
    return "watch"


def primary_join_path_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
