"""Legacy cursor assignments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyCursorAssignmentStatus(StrEnum):
    """Where a legacy cursor assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyCursorAssignment:
    """One legacy cursor assignment, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    pinned: bool
    dataset_id: str
    owner_id: str
    amount: float
    threshold: float
    tags: list[str]
    active: bool
    status: LegacyCursorAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCursorAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyCursorAssignmentStatus) -> bool:
        match self.status:
            case LegacyCursorAssignmentStatus.IDLE:
                return next_ == LegacyCursorAssignmentStatus.READY
            case LegacyCursorAssignmentStatus.WARMING:
                return next_ == LegacyCursorAssignmentStatus.DRAINING or next_ == LegacyCursorAssignmentStatus.STOPPED
            case LegacyCursorAssignmentStatus.READY:
                match next_:
                    case LegacyCursorAssignmentStatus.STOPPED:
                        return True
                return False
            case LegacyCursorAssignmentStatus.DRAINING:
                match next_:
                    case LegacyCursorAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCursorAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cursor assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy cursor assignment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(self.threshold + float(self.retries), 2)

    def copy(self) -> LegacyCursorAssignment:
        return LegacyCursorAssignment(
            code=self.code,
            label=self.label,
            retries=self.retries,
            pinned=self.pinned,
            dataset_id=self.dataset_id,
            owner_id=self.owner_id,
            amount=self.amount,
            threshold=self.threshold,
            tags=self.tags,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_cursor_assignment(code: str, label: str) -> LegacyCursorAssignment:
    """Starts a legacy cursor assignment in status idle."""
    return LegacyCursorAssignment(
        code=code,
        label=label,
        retries=0,
        pinned=False,
        dataset_id="",
        owner_id="",
        amount=0.0,
        threshold=0.0,
        tags=[],
        active=False,
        status=LegacyCursorAssignmentStatus.IDLE,
    )


class LegacyCursorAssignmentRule(Protocol):
    """A rule a legacy cursor assignment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCursorAssignment) -> list[str]: ...


@dataclass
class LegacyCursorAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCursorAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCursorAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCursorAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCursorAssignmentRequiredOwnerIdRule:
    message: str

    def check(self, item: LegacyCursorAssignment) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCursorAssignmentPinnedGuardRule:
    limit: int

    def check(self, item: LegacyCursorAssignment) -> list[str]:
        if item.pinned and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacyCursorAssignmentRequiredCodeRule:
    message: str

    def check(self, item: LegacyCursorAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCursorAssignmentValidator:
    """Runs every rule of a legacy cursor assignment."""

    rules: list[LegacyCursorAssignmentRule]

    def validate(self, item: LegacyCursorAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCursorAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCursorAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cursor_assignment_validator() -> LegacyCursorAssignmentValidator:
    return LegacyCursorAssignmentValidator(
        rules=[LegacyCursorAssignmentCodeLengthRule(max_length=32), LegacyCursorAssignmentCodePrefixRule(prefix="ACM"), LegacyCursorAssignmentRequiredOwnerIdRule(message="legacy cursor assignment needs a value"), LegacyCursorAssignmentPinnedGuardRule(limit=80), LegacyCursorAssignmentRequiredCodeRule(message="legacy cursor assignment needs a value")],
    )


class LegacyCursorAssignmentStore(Protocol):
    """Keeps legacy cursor assignments by code."""

    def find(self, code: str) -> LegacyCursorAssignment | None: ...

    def save(self, item: LegacyCursorAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCursorAssignment]: ...


@dataclass
class MemoryLegacyCursorAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCursorAssignment]
    order: list[str]

    def find(self, code: str) -> LegacyCursorAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCursorAssignment) -> None:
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

    def list(self) -> list[LegacyCursorAssignment]:
        out: list[LegacyCursorAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cursor_assignment_store() -> LegacyCursorAssignmentStore:
    return MemoryLegacyCursorAssignmentStore(items={}, order=[])


@dataclass
class CachedLegacyCursorAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCursorAssignmentStore
    entries: dict[str, LegacyCursorAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCursorAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCursorAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCursorAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCursorAssignment]:
        return self.inner.list()


def new_cached_legacy_cursor_assignment_store(
    inner: MemoryLegacyCursorAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyCursorAssignmentStore:
    return CachedLegacyCursorAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCursorAssignmentQuery:
    """Selects legacy cursor assignments. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCursorAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCursorAssignment]) -> list[LegacyCursorAssignment]:
        matched: list[LegacyCursorAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cursor_assignments(
    store: LegacyCursorAssignmentStore,
    query: LegacyCursorAssignmentQuery,
) -> list[LegacyCursorAssignment]:
    return query.apply(store.list())


class LegacyCursorAssignmentModifier(Protocol):
    """One step of the legacy cursor assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCursorAssignment, value: float) -> float: ...


@dataclass
class LegacyCursorAssignmentThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: LegacyCursorAssignment, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class MinimumLegacyCursorAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCursorAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelLegacyCursorAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyCursorAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyCursorAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCursorAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyCursorAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCursorAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyCursorAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCursorAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyCursorAssignmentEngine:
    """Runs the legacy cursor assignment steps in order and keeps a trace of each."""

    steps: list[LegacyCursorAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyCursorAssignment) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[LegacyCursorAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_cursor_assignment_engine(flags: Registry) -> LegacyCursorAssignmentEngine:
    return LegacyCursorAssignmentEngine(
        steps=[LegacyCursorAssignmentThresholdOffsetAdjuster(weight=0.65), MinimumLegacyCursorAssignmentAdjuster(minimum=26.6), LabelLegacyCursorAssignmentAdjuster(factors={"retail": 1.11}), PercentLegacyCursorAssignmentAdjuster(percent=1.1), RoundingLegacyCursorAssignmentAdjuster(step=5.0), FlaggedLegacyCursorAssignmentAdjuster(flags=flags, flag="legacy-cursor-assignment-pending", percent=1.1)],
        trace=[],
        floor=4.4,
        ceiling=18304.9,
    )


def merge_legacy_cursor_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_cursor_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-cursor-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_cursor_assignment(score: float) -> str:
    """Names the band a legacy cursor assignment score falls in."""
    if score < 24.7:
        return "watch"
    if score < 39.4:
        return "high"
    if score < 58.6:
        return "ok"
    if score < 78.8:
        return "medium"
    return "critical"


def legacy_cursor_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62561.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62561.0:
            break
        spent += amount
        accepted += 1
    return accepted
