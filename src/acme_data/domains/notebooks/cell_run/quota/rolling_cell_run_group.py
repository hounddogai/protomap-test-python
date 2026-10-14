"""Rolling cell run groups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RollingCellRunGroupStatus(StrEnum):
    """Where a rolling cell run group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingCellRunGroup:
    """A rolling cell run group as the cell run team keeps it."""

    code: str
    label: str
    description: str
    floor_value: float
    revision: int
    null_ratio: float
    threshold: float
    created_at: int
    status: RollingCellRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCellRunGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingCellRunGroupStatus) -> bool:
        match self.status:
            case RollingCellRunGroupStatus.IDLE:
                return next_ == RollingCellRunGroupStatus.READY or next_ == RollingCellRunGroupStatus.DRAINING
            case RollingCellRunGroupStatus.WARMING:
                return next_ == RollingCellRunGroupStatus.STOPPED
            case RollingCellRunGroupStatus.READY:
                match next_:
                    case RollingCellRunGroupStatus.STOPPED:
                        return True
                return False
            case RollingCellRunGroupStatus.DRAINING:
                return next_ == RollingCellRunGroupStatus.STOPPED
        return False

    def move_to(self, next_: RollingCellRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cell run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.null_ratio - self.floor_value, 2)

    def copy(self) -> RollingCellRunGroup:
        return RollingCellRunGroup(
            code=self.code,
            label=self.label,
            description=self.description,
            floor_value=self.floor_value,
            revision=self.revision,
            null_ratio=self.null_ratio,
            threshold=self.threshold,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_cell_run_group(code: str, label: str) -> RollingCellRunGroup:
    """Starts a rolling cell run group in status idle."""
    return RollingCellRunGroup(
        code=code,
        label=label,
        description="",
        floor_value=0.0,
        revision=0,
        null_ratio=0.0,
        threshold=0.0,
        created_at=0,
        status=RollingCellRunGroupStatus.IDLE,
    )


class RollingCellRunGroupRule(Protocol):
    """A rule a rolling cell run group must pass. Check returns its problems, or none."""

    def check(self, item: RollingCellRunGroup) -> list[str]: ...


@dataclass
class RollingCellRunGroupLabelLengthRule:
    max_length: int

    def check(self, item: RollingCellRunGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCellRunGroupRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RollingCellRunGroup) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingCellRunGroupRequiredLabelRule:
    message: str

    def check(self, item: RollingCellRunGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCellRunGroupCodeLengthRule:
    max_length: int

    def check(self, item: RollingCellRunGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCellRunGroupValidator:
    """Runs every rule of a rolling cell run group."""

    rules: list[RollingCellRunGroupRule]

    def validate(self, item: RollingCellRunGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingCellRunGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCellRunGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cell_run_group_validator() -> RollingCellRunGroupValidator:
    return RollingCellRunGroupValidator(
        rules=[RollingCellRunGroupLabelLengthRule(max_length=1000), RollingCellRunGroupRevisionRangeRule(min=64, max=255), RollingCellRunGroupRequiredLabelRule(message="rolling cell run group needs this field"), RollingCellRunGroupCodeLengthRule(max_length=1000)],
    )


class RollingCellRunGroupStore(Protocol):
    """Keeps rolling cell run groups by code."""

    def find(self, code: str) -> RollingCellRunGroup | None: ...

    def save(self, item: RollingCellRunGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCellRunGroup]: ...


@dataclass
class MemoryRollingCellRunGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCellRunGroup]
    order: list[str]

    def find(self, code: str) -> RollingCellRunGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCellRunGroup) -> None:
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

    def list(self) -> list[RollingCellRunGroup]:
        out: list[RollingCellRunGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_cell_run_group_store() -> RollingCellRunGroupStore:
    return MemoryRollingCellRunGroupStore(items={}, order=[])


@dataclass
class CachedRollingCellRunGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCellRunGroupStore
    entries: dict[str, RollingCellRunGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCellRunGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCellRunGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCellRunGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCellRunGroup]:
        return self.inner.list()


def new_cached_rolling_cell_run_group_store(
    inner: MemoryRollingCellRunGroupStore,
    ttl: int,
    clock: Clock,
) -> RollingCellRunGroupStore:
    return CachedRollingCellRunGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCellRunGroupQuery:
    """Selects rolling cell run groups. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCellRunGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCellRunGroup]) -> list[RollingCellRunGroup]:
        matched: list[RollingCellRunGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_cell_run_groups(
    store: RollingCellRunGroupStore,
    query: RollingCellRunGroupQuery,
) -> list[RollingCellRunGroup]:
    return query.apply(store.list())


class RollingCellRunGroupFactor(Protocol):
    """One step of the rolling cell run group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCellRunGroup, value: float) -> float: ...


@dataclass
class FlaggedRollingCellRunGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCellRunGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingCellRunGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCellRunGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingCellRunGroupFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: RollingCellRunGroup, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RollingCellRunGroupEngine:
    """Runs the rolling cell run group steps in order and keeps a trace of each."""

    steps: list[RollingCellRunGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingCellRunGroup) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCellRunGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_cell_run_group_engine(flags: Registry) -> RollingCellRunGroupEngine:
    return RollingCellRunGroupEngine(
        steps=[FlaggedRollingCellRunGroupAdjuster(flags=flags, flag="rolling-cell-run-group-capped", percent=-8.8), RoundingRollingCellRunGroupAdjuster(step=1.0), RollingCellRunGroupFloorValueOffsetAdjuster(weight=0.13)],
        trace=[],
        floor=3.5,
        ceiling=21717.4,
    )


@dataclass
class RollingCellRunGroupView:
    """How screens and exports show a rolling cell run group."""

    code: str
    label: str
    description_text: str
    floor_value: str
    revision: str
    null_ratio_text: str
    threshold_text: str
    created_at: str
    status_label: str


def to_rolling_cell_run_group_view(item: RollingCellRunGroup) -> RollingCellRunGroupView:
    return RollingCellRunGroupView(
        code=truncate(item.code, 64),
        label=item.label,
        description_text=item.description,
        floor_value=format(item.floor_value, ".2f"),
        revision=str(item.revision),
        null_ratio_text=format(item.null_ratio, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_cell_run_group_views(items: list[RollingCellRunGroup]) -> list[RollingCellRunGroupView]:
    views: list[RollingCellRunGroupView] = []
    for item in items:
        views.append(to_rolling_cell_run_group_view(item))
    return views


def sum_rolling_cell_run_group_view(view: RollingCellRunGroupView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_revision = int(view.revision)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_floor_value + float(parsed_revision) + parsed_null_ratio


def rolling_cell_run_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rolling_cell_run_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77783.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77783.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_cell_run_group(score: float) -> str:
    """Names the band a rolling cell run group score falls in."""
    if score < 44.5:
        return "elevated"
    if score < 44.9:
        return "low"
    if score < 84.6:
        return "minimal"
    return "medium"
