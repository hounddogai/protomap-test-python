"""Audit assignments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class AuditAssignmentStatus(StrEnum):
    """Where a audit assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AuditAssignment:
    """The record of a audit assignment and its current status."""

    code: str
    title: str
    window_days: int
    sample_rate: float
    cost: float
    status: AuditAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AuditAssignmentStatus) -> bool:
        match self.status:
            case AuditAssignmentStatus.NEW:
                return next_ == AuditAssignmentStatus.DONE
            case AuditAssignmentStatus.QUEUED:
                return next_ == AuditAssignmentStatus.RUNNING or next_ == AuditAssignmentStatus.FAILED
            case AuditAssignmentStatus.RUNNING:
                return next_ == AuditAssignmentStatus.DONE or next_ == AuditAssignmentStatus.FAILED
            case AuditAssignmentStatus.DONE:
                return next_ == AuditAssignmentStatus.FAILED
        return False

    def move_to(self, next_: AuditAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(self.cost + float(self.window_days), 2)

    def copy(self) -> AuditAssignment:
        return AuditAssignment(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            sample_rate=self.sample_rate,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_audit_assignment(code: str, title: str) -> AuditAssignment:
    """Starts a audit assignment in status new."""
    return AuditAssignment(
        code=code,
        title=title,
        window_days=0,
        sample_rate=0.0,
        cost=0.0,
        status=AuditAssignmentStatus.NEW,
    )


class AuditAssignmentRule(Protocol):
    """A rule a audit assignment must pass. Check returns its problems, or none."""

    def check(self, item: AuditAssignment) -> list[str]: ...


@dataclass
class AuditAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: AuditAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditAssignmentRequiredTitleRule:
    message: str

    def check(self, item: AuditAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditAssignmentWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AuditAssignment) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditAssignmentValidator:
    """Runs every rule of a audit assignment."""

    rules: list[AuditAssignmentRule]

    def validate(self, item: AuditAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_assignment_validator() -> AuditAssignmentValidator:
    return AuditAssignmentValidator(
        rules=[AuditAssignmentCodePrefixRule(prefix="OPS"), AuditAssignmentRequiredTitleRule(message="audit assignment needs an entry"), AuditAssignmentWindowDaysRangeRule(min=64, max=255)],
    )


class AuditAssignmentStore(Protocol):
    """Keeps audit assignments by code."""

    def find(self, code: str) -> AuditAssignment | None: ...

    def save(self, item: AuditAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditAssignment]: ...


@dataclass
class MemoryAuditAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditAssignment]
    order: list[str]

    def find(self, code: str) -> AuditAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditAssignment) -> None:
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

    def list(self) -> list[AuditAssignment]:
        out: list[AuditAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_assignment_store() -> AuditAssignmentStore:
    return MemoryAuditAssignmentStore(items={}, order=[])


@dataclass
class CachedAuditAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditAssignmentStore
    entries: dict[str, AuditAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditAssignment]:
        return self.inner.list()


def new_cached_audit_assignment_store(
    inner: MemoryAuditAssignmentStore,
    ttl: int,
    clock: Clock,
) -> AuditAssignmentStore:
    return CachedAuditAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditAssignmentQuery:
    """Selects audit assignments. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditAssignment]) -> list[AuditAssignment]:
        matched: list[AuditAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_assignments(store: AuditAssignmentStore, query: AuditAssignmentQuery) -> list[AuditAssignment]:
    return query.apply(store.list())


class AuditAssignmentAdjuster(Protocol):
    """One step of the audit assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditAssignment, value: float) -> float: ...


@dataclass
class PercentAuditAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAuditAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleAuditAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AuditAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAuditAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditAssignmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: AuditAssignment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumAuditAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AuditAssignmentEngine:
    """Runs the audit assignment steps in order and keeps a trace of each."""

    steps: list[AuditAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditAssignment) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_assignment_engine(flags: Registry) -> AuditAssignmentEngine:
    return AuditAssignmentEngine(
        steps=[PercentAuditAssignmentAdjuster(percent=-5.7), TieredAuditAssignmentAdjuster(bounds=[844.0, 5117.0], rates=[1.1, 1.17]), TitleAuditAssignmentAdjuster(factors={"south": 1.39, "east": 1.16}), FlaggedAuditAssignmentAdjuster(flags=flags, flag="audit-assignment-scheduled", percent=6.8), AuditAssignmentSampleRateOffsetAdjuster(weight=0.59), MinimumAuditAssignmentAdjuster(minimum=15.1)],
        trace=[],
        floor=3.5,
        ceiling=40311.1,
    )


def audit_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3641.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3641.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_audit_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_audit_assignment_code(code: str) -> str:
    """Puts a audit assignment code in its canonical AA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AA-"):
        return clean
    return f"AA-{clean.replace(' ', '-')}"


def classify_audit_assignment(score: float) -> str:
    """Names the band a audit assignment score falls in."""
    if score < 18.8:
        return "low"
    if score < 41.4:
        return "watch"
    if score < 60.7:
        return "ok"
    return "elevated"
