"""Join path cycles: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.rollup.dimension_audit import normalize_dimension_audit_code
from acme_data.domains.semantic.dimension.rollup.dimension_rollup import DimensionRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class JoinPathCycleStatus(StrEnum):
    """Where a join path cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathCycle:
    """The record of a join path cycle and its current status."""

    code: str
    title: str
    name: str
    country: str
    version: int
    null_ratio: float
    row_count: int
    weight: float
    sequence: int
    status: JoinPathCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathCycleStatus) -> bool:
        match self.status:
            case JoinPathCycleStatus.PLANNED:
                return next_ == JoinPathCycleStatus.IN_PROGRESS
            case JoinPathCycleStatus.SCHEDULED:
                match next_:
                    case JoinPathCycleStatus.IN_PROGRESS | JoinPathCycleStatus.COMPLETED:
                        return True
                return False
            case JoinPathCycleStatus.IN_PROGRESS:
                return next_ == JoinPathCycleStatus.COMPLETED or next_ == JoinPathCycleStatus.CANCELLED
            case JoinPathCycleStatus.COMPLETED:
                return next_ == JoinPathCycleStatus.CANCELLED
        return False

    def move_to(self, next_: JoinPathCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(self.null_ratio * float(self.row_count), 2)

    def copy(self) -> JoinPathCycle:
        return JoinPathCycle(
            code=self.code,
            title=self.title,
            name=self.name,
            country=self.country,
            version=self.version,
            null_ratio=self.null_ratio,
            row_count=self.row_count,
            weight=self.weight,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_join_path_cycle(code: str, title: str) -> JoinPathCycle:
    """Starts a join path cycle in status planned."""
    return JoinPathCycle(
        code=code,
        title=title,
        name="",
        country="",
        version=0,
        null_ratio=0.0,
        row_count=0,
        weight=0.0,
        sequence=0,
        status=JoinPathCycleStatus.PLANNED,
    )


class JoinPathCycleRule(Protocol):
    """A rule a join path cycle must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathCycle) -> list[str]: ...


@dataclass
class JoinPathCycleRowCountRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathCycle) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathCycleWeightRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathCycle) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class JoinPathCycleCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathCycleNameLengthRule:
    max_length: int

    def check(self, item: JoinPathCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathCycleAllowedCountryRule:
    allowed: list[str]

    def check(self, item: JoinPathCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is out of range"]
        return []


@dataclass
class JoinPathCycleValidator:
    """Runs every rule of a join path cycle."""

    rules: list[JoinPathCycleRule]

    def validate(self, item: JoinPathCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_cycle_validator() -> JoinPathCycleValidator:
    return JoinPathCycleValidator(
        rules=[JoinPathCycleRowCountRangeRule(min=64, max=1000), JoinPathCycleWeightRangeRule(min=2.8, max=3972.8), JoinPathCycleCodeLengthRule(max_length=16), JoinPathCycleNameLengthRule(max_length=3600), JoinPathCycleAllowedCountryRule(allowed=["seasonal", "weighted"])],
    )


class JoinPathCycleStore(Protocol):
    """Keeps join path cycles by code."""

    def find(self, code: str) -> JoinPathCycle | None: ...

    def save(self, item: JoinPathCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathCycle]: ...


@dataclass
class MemoryJoinPathCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathCycle]
    order: list[str]

    def find(self, code: str) -> JoinPathCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathCycle) -> None:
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

    def list(self) -> list[JoinPathCycle]:
        out: list[JoinPathCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_cycle_store() -> JoinPathCycleStore:
    return MemoryJoinPathCycleStore(items={}, order=[])


@dataclass
class CachedJoinPathCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathCycleStore
    entries: dict[str, JoinPathCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathCycle]:
        return self.inner.list()


def new_cached_join_path_cycle_store(inner: MemoryJoinPathCycleStore, ttl: int, clock: Clock) -> JoinPathCycleStore:
    return CachedJoinPathCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathCycleQuery:
    """Selects join path cycles. Empty fields match all."""

    country: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathCycle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathCycle]) -> list[JoinPathCycle]:
        matched: list[JoinPathCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_cycles(store: JoinPathCycleStore, query: JoinPathCycleQuery) -> list[JoinPathCycle]:
    return query.apply(store.list())


class JoinPathCycleStep(Protocol):
    """One step of the join path cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathCycle, value: float) -> float: ...


@dataclass
class CapJoinPathCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentJoinPathCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedJoinPathCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingJoinPathCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class JoinPathCycleEngine:
    """Runs the join path cycle steps in order and keeps a trace of each."""

    steps: list[JoinPathCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathCycle) -> float:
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

    def evaluate_all(self, items: list[JoinPathCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_cycle_engine(flags: Registry) -> JoinPathCycleEngine:
    return JoinPathCycleEngine(
        steps=[CapJoinPathCycleAdjuster(cap=46783.0), PercentJoinPathCycleAdjuster(percent=-22.7), FlaggedJoinPathCycleAdjuster(flags=flags, flag="join-path-cycle-batched", percent=8.1), RoundingJoinPathCycleAdjuster(step=1.0)],
        trace=[],
        floor=4.7,
        ceiling=72951.5,
    )


@dataclass
class JoinPathCycleView:
    """How screens and exports show a join path cycle."""

    code: str
    title: str
    name_text: str
    country: str
    version_text: str
    null_ratio: str
    row_count_text: str
    weight: str
    sequence_text: str
    status_label: str


def to_join_path_cycle_view(item: JoinPathCycle) -> JoinPathCycleView:
    return JoinPathCycleView(
        code=item.code,
        title=item.title,
        name_text=truncate(item.name, 120),
        country=item.country,
        version_text=str(item.version),
        null_ratio=format(item.null_ratio, ".2f"),
        row_count_text=str(item.row_count),
        weight=format(item.weight, ".2f"),
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_cycle_views(items: list[JoinPathCycle]) -> list[JoinPathCycleView]:
    views: list[JoinPathCycleView] = []
    for item in items:
        views.append(to_join_path_cycle_view(item))
    return views


def sum_join_path_cycle_view(view: JoinPathCycleView) -> float:
    parsed_version = int(view.version_text)
    parsed_null_ratio = float(view.null_ratio)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_version) + parsed_null_ratio + float(parsed_row_count)


def join_path_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19163.0:
            break
        spent += amount
        accepted += 1
    return accepted


def join_path_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_join_path_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dimension_rollups_for_cycle(items: list[DimensionRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_join_path_cycles_from_rollup(items: list[DimensionRollup]) -> list[JoinPathCycle]:
    out: list[JoinPathCycle] = []
    for item in items:
        derived = new_join_path_cycle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_join_path_cycle(item: JoinPathCycle) -> str:
    return normalize_dimension_audit_code(item.code)
