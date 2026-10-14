"""Strict budget rollups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictBudgetRollupStatus(StrEnum):
    """Where a strict budget rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictBudgetRollup:
    """A strict budget rollup as the budget team keeps it."""

    code: str
    name: str
    sequence: int
    floor_value: float
    attributes: dict[str, str]
    owner_id: str
    limit: int
    priority: int
    status: StrictBudgetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictBudgetRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictBudgetRollupStatus) -> bool:
        match self.status:
            case StrictBudgetRollupStatus.PLANNED:
                match next_:
                    case StrictBudgetRollupStatus.SCHEDULED:
                        return True
                return False
            case StrictBudgetRollupStatus.SCHEDULED:
                return next_ == StrictBudgetRollupStatus.IN_PROGRESS
            case StrictBudgetRollupStatus.IN_PROGRESS:
                return next_ == StrictBudgetRollupStatus.CANCELLED
            case StrictBudgetRollupStatus.COMPLETED:
                return next_ == StrictBudgetRollupStatus.CANCELLED
        return False

    def move_to(self, next_: StrictBudgetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict budget rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.floor_value * float(self.limit), 2)

    def copy(self) -> StrictBudgetRollup:
        return StrictBudgetRollup(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            floor_value=self.floor_value,
            attributes=self.attributes,
            owner_id=self.owner_id,
            limit=self.limit,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_budget_rollup(code: str, name: str) -> StrictBudgetRollup:
    """Starts a strict budget rollup in status planned."""
    return StrictBudgetRollup(
        code=code,
        name=name,
        sequence=0,
        floor_value=0.0,
        attributes={},
        owner_id="",
        limit=0,
        priority=0,
        status=StrictBudgetRollupStatus.PLANNED,
    )


class StrictBudgetRollupRule(Protocol):
    """A rule a strict budget rollup must pass. Check returns its problems, or none."""

    def check(self, item: StrictBudgetRollup) -> list[str]: ...


@dataclass
class StrictBudgetRollupCodeLengthRule:
    max_length: int

    def check(self, item: StrictBudgetRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictBudgetRollupRequiredNameRule:
    message: str

    def check(self, item: StrictBudgetRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictBudgetRollupSequenceRangeRule:
    min: int
    max: int

    def check(self, item: StrictBudgetRollup) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class StrictBudgetRollupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: StrictBudgetRollup) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictBudgetRollupCodePrefixRule:
    prefix: str

    def check(self, item: StrictBudgetRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictBudgetRollupRequiredOwnerIdRule:
    message: str

    def check(self, item: StrictBudgetRollup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictBudgetRollupValidator:
    """Runs every rule of a strict budget rollup."""

    rules: list[StrictBudgetRollupRule]

    def validate(self, item: StrictBudgetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictBudgetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictBudgetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_budget_rollup_validator() -> StrictBudgetRollupValidator:
    return StrictBudgetRollupValidator(
        rules=[StrictBudgetRollupCodeLengthRule(max_length=1000), StrictBudgetRollupRequiredNameRule(message="strict budget rollup needs an entry"), StrictBudgetRollupSequenceRangeRule(min=80, max=3600), StrictBudgetRollupPriorityRangeRule(min=255, max=255), StrictBudgetRollupCodePrefixRule(prefix="X"), StrictBudgetRollupRequiredOwnerIdRule(message="strict budget rollup needs a value")],
    )


class StrictBudgetRollupStore(Protocol):
    """Keeps strict budget rollups by code."""

    def find(self, code: str) -> StrictBudgetRollup | None: ...

    def save(self, item: StrictBudgetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictBudgetRollup]: ...


@dataclass
class MemoryStrictBudgetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictBudgetRollup]
    order: list[str]

    def find(self, code: str) -> StrictBudgetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictBudgetRollup) -> None:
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

    def list(self) -> list[StrictBudgetRollup]:
        out: list[StrictBudgetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_budget_rollup_store() -> StrictBudgetRollupStore:
    return MemoryStrictBudgetRollupStore(items={}, order=[])


@dataclass
class CachedStrictBudgetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictBudgetRollupStore
    entries: dict[str, StrictBudgetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictBudgetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictBudgetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictBudgetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictBudgetRollup]:
        return self.inner.list()


def new_cached_strict_budget_rollup_store(
    inner: MemoryStrictBudgetRollupStore,
    ttl: int,
    clock: Clock,
) -> StrictBudgetRollupStore:
    return CachedStrictBudgetRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictBudgetRollupQuery:
    """Selects strict budget rollups. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictBudgetRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictBudgetRollup]) -> list[StrictBudgetRollup]:
        matched: list[StrictBudgetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_budget_rollups(
    store: StrictBudgetRollupStore,
    query: StrictBudgetRollupQuery,
) -> list[StrictBudgetRollup]:
    return query.apply(store.list())


class StrictBudgetRollupModifier(Protocol):
    """One step of the strict budget rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictBudgetRollup, value: float) -> float: ...


@dataclass
class StrictBudgetRollupFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: StrictBudgetRollup, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class FlaggedStrictBudgetRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictBudgetRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictBudgetRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictBudgetRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictBudgetRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictBudgetRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictBudgetRollupEngine:
    """Runs the strict budget rollup steps in order and keeps a trace of each."""

    steps: list[StrictBudgetRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictBudgetRollup) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[StrictBudgetRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_budget_rollup_engine(flags: Registry) -> StrictBudgetRollupEngine:
    return StrictBudgetRollupEngine(
        steps=[StrictBudgetRollupFloorValueOffsetAdjuster(weight=0.88), FlaggedStrictBudgetRollupAdjuster(flags=flags, flag="strict-budget-rollup-pending", percent=-7.0), RoundingStrictBudgetRollupAdjuster(step=0.1), CapStrictBudgetRollupAdjuster(cap=35794.0)],
        trace=[],
        floor=4.5,
        ceiling=81872.7,
    )


@dataclass
class StrictBudgetRollupView:
    """How screens and exports show a strict budget rollup."""

    code: str
    name_text: str
    sequence_text: str
    floor_value: str
    owner_id: str
    limit: str
    priority: str
    status_label: str


def to_strict_budget_rollup_view(item: StrictBudgetRollup) -> StrictBudgetRollupView:
    return StrictBudgetRollupView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 40),
        sequence_text=str(item.sequence),
        floor_value=format(item.floor_value, ".2f"),
        owner_id=truncate(item.owner_id, 80),
        limit=str(item.limit),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_strict_budget_rollup_views(items: list[StrictBudgetRollup]) -> list[StrictBudgetRollupView]:
    views: list[StrictBudgetRollupView] = []
    for item in items:
        views.append(to_strict_budget_rollup_view(item))
    return views


def sum_strict_budget_rollup_view(view: StrictBudgetRollupView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_floor_value = float(view.floor_value)
    parsed_limit = int(view.limit)
    return float(parsed_sequence) + parsed_floor_value + float(parsed_limit)


def normalize_strict_budget_rollup_code(code: str) -> str:
    """Puts a strict budget rollup code in its canonical SBR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBR-"):
        return clean
    return f"SBR-{clean.replace(' ', '-')}"


def merge_strict_budget_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_budget_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
