"""Adaptive notebook snapshots: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveNotebookSnapshotStatus(StrEnum):
    """Where a adaptive notebook snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveNotebookSnapshot:
    """The record of a adaptive notebook snapshot and its current status."""

    code: str
    title: str
    name: str
    category: str
    tags: list[str]
    amount: float
    status: AdaptiveNotebookSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveNotebookSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveNotebookSnapshotStatus) -> bool:
        match self.status:
            case AdaptiveNotebookSnapshotStatus.IDLE:
                match next_:
                    case AdaptiveNotebookSnapshotStatus.READY | AdaptiveNotebookSnapshotStatus.STOPPED:
                        return True
                return False
            case AdaptiveNotebookSnapshotStatus.WARMING:
                match next_:
                    case AdaptiveNotebookSnapshotStatus.READY:
                        return True
                return False
            case AdaptiveNotebookSnapshotStatus.READY:
                return next_ == AdaptiveNotebookSnapshotStatus.DRAINING or next_ == AdaptiveNotebookSnapshotStatus.STOPPED
            case AdaptiveNotebookSnapshotStatus.DRAINING:
                match next_:
                    case AdaptiveNotebookSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveNotebookSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive notebook snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> AdaptiveNotebookSnapshot:
        return AdaptiveNotebookSnapshot(
            code=self.code,
            title=self.title,
            name=self.name,
            category=self.category,
            tags=self.tags,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_notebook_snapshot(code: str, title: str) -> AdaptiveNotebookSnapshot:
    """Starts a adaptive notebook snapshot in status idle."""
    return AdaptiveNotebookSnapshot(
        code=code,
        title=title,
        name="",
        category="",
        tags=[],
        amount=0.0,
        status=AdaptiveNotebookSnapshotStatus.IDLE,
    )


class AdaptiveNotebookSnapshotRule(Protocol):
    """A rule a adaptive notebook snapshot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveNotebookSnapshot) -> list[str]: ...


@dataclass
class AdaptiveNotebookSnapshotTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AdaptiveNotebookSnapshot) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AdaptiveNotebookSnapshotRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveNotebookSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveNotebookSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveNotebookSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveNotebookSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveNotebookSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveNotebookSnapshotAmountRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveNotebookSnapshot) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveNotebookSnapshotRequiredCategoryRule:
    message: str

    def check(self, item: AdaptiveNotebookSnapshot) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveNotebookSnapshotValidator:
    """Runs every rule of a adaptive notebook snapshot."""

    rules: list[AdaptiveNotebookSnapshotRule]

    def validate(self, item: AdaptiveNotebookSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveNotebookSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveNotebookSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_notebook_snapshot_validator() -> AdaptiveNotebookSnapshotValidator:
    return AdaptiveNotebookSnapshotValidator(
        rules=[AdaptiveNotebookSnapshotTagsLimitRule(max_count=64, banned=["manual", "primary", "manual"]), AdaptiveNotebookSnapshotRequiredTitleRule(message="adaptive notebook snapshot needs a value"), AdaptiveNotebookSnapshotTitleLengthRule(max_length=32), AdaptiveNotebookSnapshotCodePrefixRule(prefix="X"), AdaptiveNotebookSnapshotAmountRangeRule(min=4.7, max=2452.6), AdaptiveNotebookSnapshotRequiredCategoryRule(message="adaptive notebook snapshot needs an entry")],
    )


class AdaptiveNotebookSnapshotStore(Protocol):
    """Keeps adaptive notebook snapshots by code."""

    def find(self, code: str) -> AdaptiveNotebookSnapshot | None: ...

    def save(self, item: AdaptiveNotebookSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveNotebookSnapshot]: ...


@dataclass
class MemoryAdaptiveNotebookSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveNotebookSnapshot]
    order: list[str]

    def find(self, code: str) -> AdaptiveNotebookSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveNotebookSnapshot) -> None:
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

    def list(self) -> list[AdaptiveNotebookSnapshot]:
        out: list[AdaptiveNotebookSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_notebook_snapshot_store() -> AdaptiveNotebookSnapshotStore:
    return MemoryAdaptiveNotebookSnapshotStore(items={}, order=[])


@dataclass
class CachedAdaptiveNotebookSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveNotebookSnapshotStore
    entries: dict[str, AdaptiveNotebookSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveNotebookSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveNotebookSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveNotebookSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveNotebookSnapshot]:
        return self.inner.list()


def new_cached_adaptive_notebook_snapshot_store(
    inner: MemoryAdaptiveNotebookSnapshotStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveNotebookSnapshotStore:
    return CachedAdaptiveNotebookSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveNotebookSnapshotQuery:
    """Selects adaptive notebook snapshots. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveNotebookSnapshot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveNotebookSnapshot]) -> list[AdaptiveNotebookSnapshot]:
        matched: list[AdaptiveNotebookSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_notebook_snapshots(
    store: AdaptiveNotebookSnapshotStore,
    query: AdaptiveNotebookSnapshotQuery,
) -> list[AdaptiveNotebookSnapshot]:
    return query.apply(store.list())


class AdaptiveNotebookSnapshotFactor(Protocol):
    """One step of the adaptive notebook snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveNotebookSnapshot, value: float) -> float: ...


@dataclass
class PercentAdaptiveNotebookSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveNotebookSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveNotebookSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveNotebookSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveNotebookSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveNotebookSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryAdaptiveNotebookSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: AdaptiveNotebookSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveNotebookSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveNotebookSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveNotebookSnapshotEngine:
    """Runs the adaptive notebook snapshot steps in order and keeps a trace of each."""

    steps: list[AdaptiveNotebookSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveNotebookSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveNotebookSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_notebook_snapshot_engine() -> AdaptiveNotebookSnapshotEngine:
    return AdaptiveNotebookSnapshotEngine(
        steps=[PercentAdaptiveNotebookSnapshotAdjuster(percent=-21.1), MinimumAdaptiveNotebookSnapshotAdjuster(minimum=15.0), TieredAdaptiveNotebookSnapshotAdjuster(bounds=[3093.0, 7287.0], rates=[1.03, 1.17]), CategoryAdaptiveNotebookSnapshotAdjuster(factors={"online": 1.03, "north": 1.27}), RoundingAdaptiveNotebookSnapshotAdjuster(step=0.05)],
        trace=[],
        floor=4.1,
        ceiling=79259.9,
    )


@dataclass
class AdaptiveNotebookSnapshotReport:
    """Totals of adaptive notebook snapshots by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_adaptive_notebook_snapshot_report(
    title: str,
    items: list[AdaptiveNotebookSnapshot],
    clock: Clock,
) -> AdaptiveNotebookSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveNotebookSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_notebook_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97596.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97596.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_notebook_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_adaptive_notebook_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-notebook-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
