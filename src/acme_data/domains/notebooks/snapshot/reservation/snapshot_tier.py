"""Snapshot tiers: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotTierStatus(StrEnum):
    """Where a snapshot tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SnapshotTier:
    """A snapshot tier as the snapshot team keeps it."""

    code: str
    title: str
    window_days: int
    model_id: str
    name: str
    status: SnapshotTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SnapshotTierStatus) -> bool:
        match self.status:
            case SnapshotTierStatus.IDLE:
                return next_ == SnapshotTierStatus.DRAINING or next_ == SnapshotTierStatus.STOPPED
            case SnapshotTierStatus.WARMING:
                return next_ == SnapshotTierStatus.READY
            case SnapshotTierStatus.READY:
                match next_:
                    case SnapshotTierStatus.DRAINING | SnapshotTierStatus.STOPPED:
                        return True
                return False
            case SnapshotTierStatus.DRAINING:
                match next_:
                    case SnapshotTierStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'snapshot tier'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> SnapshotTier:
        return SnapshotTier(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            model_id=self.model_id,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_snapshot_tier(code: str, title: str) -> SnapshotTier:
    """Starts a snapshot tier in status idle."""
    return SnapshotTier(code=code, title=title, window_days=0, model_id="", name="", status=SnapshotTierStatus.IDLE)


class SnapshotTierRule(Protocol):
    """A rule a snapshot tier must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotTier) -> list[str]: ...


@dataclass
class SnapshotTierTitleLengthRule:
    max_length: int

    def check(self, item: SnapshotTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotTierCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotTierNameLengthRule:
    max_length: int

    def check(self, item: SnapshotTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotTierRequiredModelIdRule:
    message: str

    def check(self, item: SnapshotTier) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotTierAllowedNameRule:
    allowed: list[str]

    def check(self, item: SnapshotTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class SnapshotTierRequiredTitleRule:
    message: str

    def check(self, item: SnapshotTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotTierValidator:
    """Runs every rule of a snapshot tier."""

    rules: list[SnapshotTierRule]

    def validate(self, item: SnapshotTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_tier_validator() -> SnapshotTierValidator:
    return SnapshotTierValidator(
        rules=[SnapshotTierTitleLengthRule(max_length=16), SnapshotTierCodePrefixRule(prefix="ACM"), SnapshotTierNameLengthRule(max_length=255), SnapshotTierRequiredModelIdRule(message="snapshot tier needs an entry"), SnapshotTierAllowedNameRule(allowed=["pending", "lenient", "default"]), SnapshotTierRequiredTitleRule(message="snapshot tier needs this field")],
    )


class SnapshotTierStore(Protocol):
    """Keeps snapshot tiers by code."""

    def find(self, code: str) -> SnapshotTier | None: ...

    def save(self, item: SnapshotTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotTier]: ...


@dataclass
class MemorySnapshotTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotTier]
    order: list[str]

    def find(self, code: str) -> SnapshotTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotTier) -> None:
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

    def list(self) -> list[SnapshotTier]:
        out: list[SnapshotTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_tier_store() -> SnapshotTierStore:
    return MemorySnapshotTierStore(items={}, order=[])


@dataclass
class CachedSnapshotTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotTierStore
    entries: dict[str, SnapshotTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotTier]:
        return self.inner.list()


def new_cached_snapshot_tier_store(inner: MemorySnapshotTierStore, ttl: int, clock: Clock) -> SnapshotTierStore:
    return CachedSnapshotTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotTierQuery:
    """Selects snapshot tiers. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotTier]) -> list[SnapshotTier]:
        matched: list[SnapshotTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_tiers(store: SnapshotTierStore, query: SnapshotTierQuery) -> list[SnapshotTier]:
    return query.apply(store.list())


class SnapshotTierModifier(Protocol):
    """One step of the snapshot tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotTier, value: float) -> float: ...


@dataclass
class FlaggedSnapshotTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotTierWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: SnapshotTier, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingSnapshotTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSnapshotTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SnapshotTierEngine:
    """Runs the snapshot tier steps in order and keeps a trace of each."""

    steps: list[SnapshotTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SnapshotTier) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SnapshotTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_snapshot_tier_engine(flags: Registry) -> SnapshotTierEngine:
    return SnapshotTierEngine(
        steps=[FlaggedSnapshotTierAdjuster(flags=flags, flag="snapshot-tier-strict", percent=-7.7), SnapshotTierWindowDaysOffsetAdjuster(weight=1.0), RoundingSnapshotTierAdjuster(step=0.25), MinimumSnapshotTierAdjuster(minimum=48.2)],
        trace=[],
        floor=4.6,
        ceiling=2033.8,
    )


@dataclass
class SnapshotTierReport:
    """Totals of snapshot tiers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_snapshot_tier_report(title: str, items: list[SnapshotTier], clock: Clock) -> SnapshotTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def snapshot_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77689.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77689.0:
            break
        spent += amount
        accepted += 1
    return accepted


def snapshot_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_snapshot_tier_code(code: str) -> str:
    """Puts a snapshot tier code in its canonical ST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ST-"):
        return clean
    return f"ST-{clean.replace(' ', '-')}"
