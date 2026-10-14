"""Regional chargeback assignments: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalChargebackAssignmentStatus(StrEnum):
    """Where a regional chargeback assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalChargebackAssignment:
    """A regional chargeback assignment as the chargeback team keeps it."""

    code: str
    name: str
    score: float
    capacity: int
    contact_email: str
    expires_at: int
    ceiling: float
    status: RegionalChargebackAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackAssignmentStatus) -> bool:
        match self.status:
            case RegionalChargebackAssignmentStatus.OPEN:
                return next_ == RegionalChargebackAssignmentStatus.RESOLVED or next_ == RegionalChargebackAssignmentStatus.ARCHIVED
            case RegionalChargebackAssignmentStatus.IN_REVIEW:
                return next_ == RegionalChargebackAssignmentStatus.ARCHIVED
            case RegionalChargebackAssignmentStatus.RESOLVED:
                match next_:
                    case RegionalChargebackAssignmentStatus.REOPENED:
                        return True
                return False
            case RegionalChargebackAssignmentStatus.REOPENED:
                return next_ == RegionalChargebackAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalChargebackAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.capacity) - self.ceiling, 2)

    def copy(self) -> RegionalChargebackAssignment:
        return RegionalChargebackAssignment(
            code=self.code,
            name=self.name,
            score=self.score,
            capacity=self.capacity,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_chargeback_assignment(code: str, name: str) -> RegionalChargebackAssignment:
    """Starts a regional chargeback assignment in status open."""
    return RegionalChargebackAssignment(
        code=code,
        name=name,
        score=0.0,
        capacity=0,
        contact_email="",
        expires_at=0,
        ceiling=0.0,
        status=RegionalChargebackAssignmentStatus.OPEN,
    )


class RegionalChargebackAssignmentRule(Protocol):
    """A rule a regional chargeback assignment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackAssignment) -> list[str]: ...


@dataclass
class RegionalChargebackAssignmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackAssignment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class RegionalChargebackAssignmentContactEmailLengthRule:
    max_length: int

    def check(self, item: RegionalChargebackAssignment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalChargebackAssignmentCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackAssignment) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalChargebackAssignmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalChargebackAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: RegionalChargebackAssignment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalChargebackAssignmentValidator:
    """Runs every rule of a regional chargeback assignment."""

    rules: list[RegionalChargebackAssignmentRule]

    def validate(self, item: RegionalChargebackAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalChargebackAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_assignment_validator() -> RegionalChargebackAssignmentValidator:
    return RegionalChargebackAssignmentValidator(
        rules=[RegionalChargebackAssignmentExpiresAtRangeRule(min=64, max=255), RegionalChargebackAssignmentContactEmailLengthRule(max_length=255), RegionalChargebackAssignmentCapacityRangeRule(min=86400, max=86400), RegionalChargebackAssignmentRequiredCodeRule(message="regional chargeback assignment needs a value"), RegionalChargebackAssignmentScoreRangeRule(min=5.1, max=1277.0)],
    )


class RegionalChargebackAssignmentStore(Protocol):
    """Keeps regional chargeback assignments by code."""

    def find(self, code: str) -> RegionalChargebackAssignment | None: ...

    def save(self, item: RegionalChargebackAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackAssignment]: ...


@dataclass
class MemoryRegionalChargebackAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackAssignment]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackAssignment) -> None:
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

    def list(self) -> list[RegionalChargebackAssignment]:
        out: list[RegionalChargebackAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_assignment_store() -> RegionalChargebackAssignmentStore:
    return MemoryRegionalChargebackAssignmentStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackAssignmentStore
    entries: dict[str, RegionalChargebackAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackAssignment]:
        return self.inner.list()


def new_cached_regional_chargeback_assignment_store(
    inner: MemoryRegionalChargebackAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackAssignmentStore:
    return CachedRegionalChargebackAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackAssignmentQuery:
    """Selects regional chargeback assignments. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackAssignment]) -> list[RegionalChargebackAssignment]:
        matched: list[RegionalChargebackAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_assignments(
    store: RegionalChargebackAssignmentStore,
    query: RegionalChargebackAssignmentQuery,
) -> list[RegionalChargebackAssignment]:
    return query.apply(store.list())


class RegionalChargebackAssignmentStep(Protocol):
    """One step of the regional chargeback assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalChargebackAssignment, value: float) -> float: ...


@dataclass
class RegionalChargebackAssignmentScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: RegionalChargebackAssignment, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CapRegionalChargebackAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalChargebackAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRegionalChargebackAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalChargebackAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalChargebackAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalChargebackAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalChargebackAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalChargebackAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalChargebackAssignmentEngine:
    """Runs the regional chargeback assignment steps in order and keeps a trace of each."""

    steps: list[RegionalChargebackAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalChargebackAssignment) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[RegionalChargebackAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_chargeback_assignment_engine(flags: Registry) -> RegionalChargebackAssignmentEngine:
    return RegionalChargebackAssignmentEngine(
        steps=[RegionalChargebackAssignmentScoreOffsetAdjuster(weight=1.84), CapRegionalChargebackAssignmentAdjuster(cap=32840.0), RoundingRegionalChargebackAssignmentAdjuster(step=0.5), FlaggedRegionalChargebackAssignmentAdjuster(flags=flags, flag="regional-chargeback-assignment-pending", percent=1.4), MinimumRegionalChargebackAssignmentAdjuster(minimum=46.0)],
        trace=[],
        floor=2.3,
        ceiling=69815.2,
    )


@dataclass
class RegionalChargebackAssignmentReport:
    """Totals of regional chargeback assignments by name."""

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


def build_regional_chargeback_assignment_report(
    title: str,
    items: list[RegionalChargebackAssignment],
    clock: Clock,
) -> RegionalChargebackAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalChargebackAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalChargebackAssignmentDesk:
    """Moves regional chargeback assignments through their life cycle and keeps a journal of what it did."""

    store: RegionalChargebackAssignmentStore
    validator: RegionalChargebackAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: RegionalChargebackAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalChargebackAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalChargebackAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback assignment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_regional_chargeback_assignment_desk(
    store: RegionalChargebackAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> RegionalChargebackAssignmentDesk:
    return RegionalChargebackAssignmentDesk(
        store=store,
        validator=default_regional_chargeback_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_chargeback_assignment_engine(flags),
    )


def probe_regional_chargeback_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-chargeback-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_chargeback_assignment(score: float) -> str:
    """Names the band a regional chargeback assignment score falls in."""
    if score < 61.7:
        return "critical"
    if score < 78.2:
        return "low"
    return "elevated"


def merge_regional_chargeback_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_chargeback_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
