"""Training run groups: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunGroupStatus(StrEnum):
    """Where a training run group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TrainingRunGroup:
    """The record of a training run group and its current status."""

    code: str
    name: str
    budget: float
    grace_days: int
    discount: float
    window_days: int
    reviewer: str
    batch_size: int
    score: float
    rate: float
    status: TrainingRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TrainingRunGroupStatus) -> bool:
        match self.status:
            case TrainingRunGroupStatus.PROPOSED:
                return next_ == TrainingRunGroupStatus.APPROVED
            case TrainingRunGroupStatus.APPROVED:
                return next_ == TrainingRunGroupStatus.REJECTED or next_ == TrainingRunGroupStatus.WITHDRAWN
            case TrainingRunGroupStatus.REJECTED:
                match next_:
                    case TrainingRunGroupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) * self.score, 2)

    def copy(self) -> TrainingRunGroup:
        return TrainingRunGroup(
            code=self.code,
            name=self.name,
            budget=self.budget,
            grace_days=self.grace_days,
            discount=self.discount,
            window_days=self.window_days,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            score=self.score,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_group(code: str, name: str) -> TrainingRunGroup:
    """Starts a training run group in status proposed."""
    return TrainingRunGroup(
        code=code,
        name=name,
        budget=0.0,
        grace_days=0,
        discount=0.0,
        window_days=0,
        reviewer="",
        batch_size=0,
        score=0.0,
        rate=0.0,
        status=TrainingRunGroupStatus.PROPOSED,
    )


class TrainingRunGroupRule(Protocol):
    """A rule a training run group must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunGroup) -> list[str]: ...


@dataclass
class TrainingRunGroupCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunGroupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunGroup) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunGroupReviewerLengthRule:
    max_length: int

    def check(self, item: TrainingRunGroup) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunGroupValidator:
    """Runs every rule of a training run group."""

    rules: list[TrainingRunGroupRule]

    def validate(self, item: TrainingRunGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_group_validator() -> TrainingRunGroupValidator:
    return TrainingRunGroupValidator(
        rules=[TrainingRunGroupCodePrefixRule(prefix="REF"), TrainingRunGroupBudgetRangeRule(min=2.7, max=3525.8), TrainingRunGroupReviewerLengthRule(max_length=3600)],
    )


class TrainingRunGroupStore(Protocol):
    """Keeps training run groups by code."""

    def find(self, code: str) -> TrainingRunGroup | None: ...

    def save(self, item: TrainingRunGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunGroup]: ...


@dataclass
class MemoryTrainingRunGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunGroup]
    order: list[str]

    def find(self, code: str) -> TrainingRunGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunGroup) -> None:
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

    def list(self) -> list[TrainingRunGroup]:
        out: list[TrainingRunGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_group_store() -> TrainingRunGroupStore:
    return MemoryTrainingRunGroupStore(items={}, order=[])


@dataclass
class CachedTrainingRunGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunGroupStore
    entries: dict[str, TrainingRunGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunGroup]:
        return self.inner.list()


def new_cached_training_run_group_store(
    inner: MemoryTrainingRunGroupStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunGroupStore:
    return CachedTrainingRunGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunGroupQuery:
    """Selects training run groups. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunGroup]) -> list[TrainingRunGroup]:
        matched: list[TrainingRunGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_groups(store: TrainingRunGroupStore, query: TrainingRunGroupQuery) -> list[TrainingRunGroup]:
    return query.apply(store.list())


class TrainingRunGroupAdjuster(Protocol):
    """One step of the training run group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunGroup, value: float) -> float: ...


@dataclass
class TieredTrainingRunGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTrainingRunGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTrainingRunGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TrainingRunGroupBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: TrainingRunGroup, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TrainingRunGroupEngine:
    """Runs the training run group steps in order and keeps a trace of each."""

    steps: list[TrainingRunGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TrainingRunGroup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_training_run_group_engine(flags: Registry) -> TrainingRunGroupEngine:
    return TrainingRunGroupEngine(
        steps=[TieredTrainingRunGroupAdjuster(bounds=[3619.0, 6184.0, 6516.0], rates=[1.06, 1.13, 0.98]), PercentTrainingRunGroupAdjuster(percent=17.8), FlaggedTrainingRunGroupAdjuster(flags=flags, flag="training-run-group-global", percent=-4.9), TrainingRunGroupBatchSizeOffsetAdjuster(weight=1.63)],
        trace=[],
        floor=4.3,
        ceiling=63359.8,
    )


@dataclass
class TrainingRunGroupReport:
    """Totals of training run groups by name."""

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


def build_training_run_group_report(
    title: str,
    items: list[TrainingRunGroup],
    clock: Clock,
) -> TrainingRunGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_training_run_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
