"""Cursor assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorAssignmentStatus(StrEnum):
    """Where a cursor assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorAssignment:
    """A cursor assignment as the cursor team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    row_count: int
    drift: float
    ceiling: float
    status: CursorAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorAssignmentStatus) -> bool:
        match self.status:
            case CursorAssignmentStatus.PROPOSED:
                return next_ == CursorAssignmentStatus.APPROVED or next_ == CursorAssignmentStatus.WITHDRAWN
            case CursorAssignmentStatus.APPROVED:
                match next_:
                    case CursorAssignmentStatus.REJECTED | CursorAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case CursorAssignmentStatus.REJECTED:
                match next_:
                    case CursorAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CursorAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cursor assignment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.row_count) + self.ceiling, 2)

    def copy(self) -> CursorAssignment:
        return CursorAssignment(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            row_count=self.row_count,
            drift=self.drift,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_assignment(code: str, name: str) -> CursorAssignment:
    """Starts a cursor assignment in status proposed."""
    return CursorAssignment(
        code=code,
        name=name,
        attributes={},
        row_count=0,
        drift=0.0,
        ceiling=0.0,
        status=CursorAssignmentStatus.PROPOSED,
    )


class CursorAssignmentRule(Protocol):
    """A rule a cursor assignment must pass. Check returns its problems, or none."""

    def check(self, item: CursorAssignment) -> list[str]: ...


@dataclass
class CursorAssignmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CursorAssignment) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorAssignmentNameLengthRule:
    max_length: int

    def check(self, item: CursorAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: CursorAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorAssignmentValidator:
    """Runs every rule of a cursor assignment."""

    rules: list[CursorAssignmentRule]

    def validate(self, item: CursorAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_assignment_validator() -> CursorAssignmentValidator:
    return CursorAssignmentValidator(
        rules=[CursorAssignmentRowCountRangeRule(min=80, max=80), CursorAssignmentNameLengthRule(max_length=1000), CursorAssignmentCodePrefixRule(prefix="OPS")],
    )


class CursorAssignmentStore(Protocol):
    """Keeps cursor assignments by code."""

    def find(self, code: str) -> CursorAssignment | None: ...

    def save(self, item: CursorAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorAssignment]: ...


@dataclass
class MemoryCursorAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorAssignment]
    order: list[str]

    def find(self, code: str) -> CursorAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorAssignment) -> None:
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

    def list(self) -> list[CursorAssignment]:
        out: list[CursorAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_assignment_store() -> CursorAssignmentStore:
    return MemoryCursorAssignmentStore(items={}, order=[])


@dataclass
class CachedCursorAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorAssignmentStore
    entries: dict[str, CursorAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorAssignment]:
        return self.inner.list()


def new_cached_cursor_assignment_store(
    inner: MemoryCursorAssignmentStore,
    ttl: int,
    clock: Clock,
) -> CursorAssignmentStore:
    return CachedCursorAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorAssignmentQuery:
    """Selects cursor assignments. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorAssignment]) -> list[CursorAssignment]:
        matched: list[CursorAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_assignments(store: CursorAssignmentStore, query: CursorAssignmentQuery) -> list[CursorAssignment]:
    return query.apply(store.list())


class CursorAssignmentAdjuster(Protocol):
    """One step of the cursor assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorAssignment, value: float) -> float: ...


@dataclass
class CursorAssignmentDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: CursorAssignment, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapCursorAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCursorAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameCursorAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CursorAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CursorAssignmentEngine:
    """Runs the cursor assignment steps in order and keeps a trace of each."""

    steps: list[CursorAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorAssignment) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[CursorAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_assignment_engine(flags: Registry) -> CursorAssignmentEngine:
    return CursorAssignmentEngine(
        steps=[CursorAssignmentDriftOffsetAdjuster(weight=1.79), CapCursorAssignmentAdjuster(cap=11569.0), FlaggedCursorAssignmentAdjuster(flags=flags, flag="cursor-assignment-batched", percent=-3.5), NameCursorAssignmentAdjuster(factors={"south": 1.33, "online": 0.82, "north": 1.23})],
        trace=[],
        floor=3.4,
        ceiling=15384.3,
    )


@dataclass
class CursorAssignmentView:
    """How screens and exports show a cursor assignment."""

    code: str
    name_text: str
    row_count: str
    drift: str
    ceiling: str
    status_label: str


def to_cursor_assignment_view(item: CursorAssignment) -> CursorAssignmentView:
    return CursorAssignmentView(
        code=item.code,
        name_text=item.name,
        row_count=str(item.row_count),
        drift=format(item.drift, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_assignment_views(items: list[CursorAssignment]) -> list[CursorAssignmentView]:
    views: list[CursorAssignmentView] = []
    for item in items:
        views.append(to_cursor_assignment_view(item))
    return views


def sum_cursor_assignment_view(view: CursorAssignmentView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_drift = float(view.drift)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_row_count) + parsed_drift + parsed_ceiling


@dataclass
class CursorAssignmentReport:
    """Totals of cursor assignments by name."""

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


def build_cursor_assignment_report(
    title: str,
    items: list[CursorAssignment],
    clock: Clock,
) -> CursorAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return CursorAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorAssignmentService:
    """Moves cursor assignments through their life cycle and keeps a journal of what it did."""

    store: CursorAssignmentStore
    validator: CursorAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: CursorAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor assignment {code} not found")
        result = self.engine.price(item)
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


def new_cursor_assignment_service(
    store: CursorAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> CursorAssignmentService:
    return CursorAssignmentService(
        store=store,
        validator=default_cursor_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_assignment_engine(flags),
    )


def cursor_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def cursor_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_cursor_assignment(score: float) -> str:
    """Names the band a cursor assignment score falls in."""
    if score < 17.0:
        return "medium"
    if score < 83.7:
        return "minimal"
    if score < 88.0:
        return "critical"
    return "ok"


def probe_cursor_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
