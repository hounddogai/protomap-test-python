"""Global audit assignments: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalAuditAssignmentStatus(StrEnum):
    """Where a global audit assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalAuditAssignment:
    """One global audit assignment, with what the planners need to act on it."""

    code: str
    label: str
    timezone: str
    updated_at: int
    minimum: float
    maximum: float
    margin: float
    ratio: float
    version: int
    feature_name: str
    batch_size: int
    status: GlobalAuditAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAuditAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalAuditAssignmentStatus) -> bool:
        match self.status:
            case GlobalAuditAssignmentStatus.OPEN:
                match next_:
                    case GlobalAuditAssignmentStatus.REOPENED | GlobalAuditAssignmentStatus.ARCHIVED:
                        return True
                return False
            case GlobalAuditAssignmentStatus.IN_REVIEW:
                match next_:
                    case GlobalAuditAssignmentStatus.RESOLVED | GlobalAuditAssignmentStatus.REOPENED:
                        return True
                return False
            case GlobalAuditAssignmentStatus.RESOLVED:
                match next_:
                    case GlobalAuditAssignmentStatus.REOPENED | GlobalAuditAssignmentStatus.ARCHIVED:
                        return True
                return False
            case GlobalAuditAssignmentStatus.REOPENED:
                match next_:
                    case GlobalAuditAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalAuditAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global audit assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.batch_size) * float(self.updated_at), 2)

    def copy(self) -> GlobalAuditAssignment:
        return GlobalAuditAssignment(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            updated_at=self.updated_at,
            minimum=self.minimum,
            maximum=self.maximum,
            margin=self.margin,
            ratio=self.ratio,
            version=self.version,
            feature_name=self.feature_name,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_audit_assignment(code: str, label: str) -> GlobalAuditAssignment:
    """Starts a global audit assignment in status open."""
    return GlobalAuditAssignment(
        code=code,
        label=label,
        timezone="",
        updated_at=0,
        minimum=0.0,
        maximum=0.0,
        margin=0.0,
        ratio=0.0,
        version=0,
        feature_name="",
        batch_size=0,
        status=GlobalAuditAssignmentStatus.OPEN,
    )


class GlobalAuditAssignmentRule(Protocol):
    """A rule a global audit assignment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAuditAssignment) -> list[str]: ...


@dataclass
class GlobalAuditAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: GlobalAuditAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAuditAssignmentTimezoneLengthRule:
    max_length: int

    def check(self, item: GlobalAuditAssignment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAuditAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: GlobalAuditAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAuditAssignmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalAuditAssignment) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class GlobalAuditAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalAuditAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class GlobalAuditAssignmentValidator:
    """Runs every rule of a global audit assignment."""

    rules: list[GlobalAuditAssignmentRule]

    def validate(self, item: GlobalAuditAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalAuditAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAuditAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_audit_assignment_validator() -> GlobalAuditAssignmentValidator:
    return GlobalAuditAssignmentValidator(
        rules=[GlobalAuditAssignmentLabelLengthRule(max_length=64), GlobalAuditAssignmentTimezoneLengthRule(max_length=255), GlobalAuditAssignmentCodeLengthRule(max_length=120), GlobalAuditAssignmentUpdatedAtRangeRule(min=86400, max=86400), GlobalAuditAssignmentAllowedCodeRule(allowed=[])],
    )


class GlobalAuditAssignmentStore(Protocol):
    """Keeps global audit assignments by code."""

    def find(self, code: str) -> GlobalAuditAssignment | None: ...

    def save(self, item: GlobalAuditAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalAuditAssignment]: ...


@dataclass
class MemoryGlobalAuditAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalAuditAssignment]
    order: list[str]

    def find(self, code: str) -> GlobalAuditAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalAuditAssignment) -> None:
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

    def list(self) -> list[GlobalAuditAssignment]:
        out: list[GlobalAuditAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_audit_assignment_store() -> GlobalAuditAssignmentStore:
    return MemoryGlobalAuditAssignmentStore(items={}, order=[])


@dataclass
class CachedGlobalAuditAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalAuditAssignmentStore
    entries: dict[str, GlobalAuditAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalAuditAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalAuditAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalAuditAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalAuditAssignment]:
        return self.inner.list()


def new_cached_global_audit_assignment_store(
    inner: MemoryGlobalAuditAssignmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalAuditAssignmentStore:
    return CachedGlobalAuditAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalAuditAssignmentQuery:
    """Selects global audit assignments. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalAuditAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalAuditAssignment]) -> list[GlobalAuditAssignment]:
        matched: list[GlobalAuditAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_audit_assignments(
    store: GlobalAuditAssignmentStore,
    query: GlobalAuditAssignmentQuery,
) -> list[GlobalAuditAssignment]:
    return query.apply(store.list())


class GlobalAuditAssignmentStep(Protocol):
    """One step of the global audit assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalAuditAssignment, value: float) -> float: ...


@dataclass
class GlobalAuditAssignmentRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: GlobalAuditAssignment, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LabelGlobalAuditAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalAuditAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlobalAuditAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalAuditAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalAuditAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalAuditAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalAuditAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalAuditAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalAuditAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalAuditAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalAuditAssignmentEngine:
    """Runs the global audit assignment steps in order and keeps a trace of each."""

    steps: list[GlobalAuditAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalAuditAssignment) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalAuditAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_audit_assignment_engine() -> GlobalAuditAssignmentEngine:
    return GlobalAuditAssignmentEngine(
        steps=[GlobalAuditAssignmentRatioOffsetAdjuster(weight=1.28), LabelGlobalAuditAssignmentAdjuster(factors={"west": 0.93, "south": 1.24, "north": 0.89}), CapGlobalAuditAssignmentAdjuster(cap=35105.0), PercentGlobalAuditAssignmentAdjuster(percent=20.6), MinimumGlobalAuditAssignmentAdjuster(minimum=26.2), TieredGlobalAuditAssignmentAdjuster(bounds=[2040.0, 5519.0], rates=[0.83, 1.05])],
        trace=[],
        floor=0.7,
        ceiling=75918.8,
    )


@dataclass
class GlobalAuditAssignmentReport:
    """Totals of global audit assignments by label."""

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


def build_global_audit_assignment_report(
    title: str,
    items: list[GlobalAuditAssignment],
    clock: Clock,
) -> GlobalAuditAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalAuditAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalAuditAssignmentCoordinator:
    """Moves global audit assignments through their life cycle and keeps a journal of what it did."""

    store: GlobalAuditAssignmentStore
    validator: GlobalAuditAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: GlobalAuditAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global audit assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalAuditAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global audit assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalAuditAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global audit assignment {code} not found")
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


def new_global_audit_assignment_coordinator(
    store: GlobalAuditAssignmentStore,
    clock: Clock,
) -> GlobalAuditAssignmentCoordinator:
    return GlobalAuditAssignmentCoordinator(
        store=store,
        validator=default_global_audit_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_global_audit_assignment_engine(),
    )


def probe_global_audit_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-audit-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def global_audit_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
