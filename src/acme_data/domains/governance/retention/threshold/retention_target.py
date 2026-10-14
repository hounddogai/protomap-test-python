"""Retention targets: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RetentionTargetStatus(StrEnum):
    """Where a retention target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RetentionTarget:
    """One retention target, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    region: str
    locale: str
    bytes_scanned: int
    label: str
    notes: str
    sequence: int
    status: RetentionTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RetentionTargetStatus) -> bool:
        match self.status:
            case RetentionTargetStatus.OPEN:
                return next_ == RetentionTargetStatus.RESOLVED or next_ == RetentionTargetStatus.REOPENED
            case RetentionTargetStatus.IN_REVIEW:
                match next_:
                    case RetentionTargetStatus.REOPENED:
                        return True
                return False
            case RetentionTargetStatus.RESOLVED:
                match next_:
                    case RetentionTargetStatus.REOPENED | RetentionTargetStatus.ARCHIVED:
                        return True
                return False
            case RetentionTargetStatus.REOPENED:
                return next_ == RetentionTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: RetentionTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.minimum * float(self.sequence), 2)

    def copy(self) -> RetentionTarget:
        return RetentionTarget(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            region=self.region,
            locale=self.locale,
            bytes_scanned=self.bytes_scanned,
            label=self.label,
            notes=self.notes,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_retention_target(code: str, title: str) -> RetentionTarget:
    """Starts a retention target in status open."""
    return RetentionTarget(
        code=code,
        title=title,
        minimum=0.0,
        region="",
        locale="",
        bytes_scanned=0,
        label="",
        notes="",
        sequence=0,
        status=RetentionTargetStatus.OPEN,
    )


class RetentionTargetRule(Protocol):
    """A rule a retention target must pass. Check returns its problems, or none."""

    def check(self, item: RetentionTarget) -> list[str]: ...


@dataclass
class RetentionTargetRegionLengthRule:
    max_length: int

    def check(self, item: RetentionTarget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionTargetRequiredCodeRule:
    message: str

    def check(self, item: RetentionTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionTargetAllowedNotesRule:
    allowed: list[str]

    def check(self, item: RetentionTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is below minimum"]
        return []


@dataclass
class RetentionTargetMinimumRangeRule:
    min: float
    max: float

    def check(self, item: RetentionTarget) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class RetentionTargetLocaleLengthRule:
    max_length: int

    def check(self, item: RetentionTarget) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionTargetCodeLengthRule:
    max_length: int

    def check(self, item: RetentionTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionTargetValidator:
    """Runs every rule of a retention target."""

    rules: list[RetentionTargetRule]

    def validate(self, item: RetentionTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_target_validator() -> RetentionTargetValidator:
    return RetentionTargetValidator(
        rules=[RetentionTargetRegionLengthRule(max_length=32), RetentionTargetRequiredCodeRule(message="retention target needs this field"), RetentionTargetAllowedNotesRule(allowed=["global", "manual"]), RetentionTargetMinimumRangeRule(min=9.5, max=1256.7), RetentionTargetLocaleLengthRule(max_length=86400), RetentionTargetCodeLengthRule(max_length=80)],
    )


class RetentionTargetStore(Protocol):
    """Keeps retention targets by code."""

    def find(self, code: str) -> RetentionTarget | None: ...

    def save(self, item: RetentionTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionTarget]: ...


@dataclass
class MemoryRetentionTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionTarget]
    order: list[str]

    def find(self, code: str) -> RetentionTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionTarget) -> None:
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

    def list(self) -> list[RetentionTarget]:
        out: list[RetentionTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_target_store() -> RetentionTargetStore:
    return MemoryRetentionTargetStore(items={}, order=[])


@dataclass
class CachedRetentionTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionTargetStore
    entries: dict[str, RetentionTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionTarget]:
        return self.inner.list()


def new_cached_retention_target_store(
    inner: MemoryRetentionTargetStore,
    ttl: int,
    clock: Clock,
) -> RetentionTargetStore:
    return CachedRetentionTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionTargetQuery:
    """Selects retention targets. Empty fields match all."""

    region: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionTarget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionTarget]) -> list[RetentionTarget]:
        matched: list[RetentionTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_targets(store: RetentionTargetStore, query: RetentionTargetQuery) -> list[RetentionTarget]:
    return query.apply(store.list())


class RetentionTargetModifier(Protocol):
    """One step of the retention target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionTarget, value: float) -> float: ...


@dataclass
class TieredRetentionTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRetentionTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionRetentionTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RetentionTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RetentionTargetEngine:
    """Runs the retention target steps in order and keeps a trace of each."""

    steps: list[RetentionTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionTarget) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_target_engine() -> RetentionTargetEngine:
    return RetentionTargetEngine(
        steps=[TieredRetentionTargetAdjuster(bounds=[1419.0, 3431.0, 7195.0], rates=[0.93, 0.94, 1.1]), CapRetentionTargetAdjuster(cap=9048.0), RegionRetentionTargetAdjuster(factors={"retail": 0.94})],
        trace=[],
        floor=3.5,
        ceiling=2297.6,
    )


def normalize_retention_target_code(code: str) -> str:
    """Puts a retention target code in its canonical RT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RT-"):
        return clean
    return f"RT-{clean.replace(' ', '-')}"


def retention_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37259.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37259.0:
            break
        spent += amount
        accepted += 1
    return accepted
