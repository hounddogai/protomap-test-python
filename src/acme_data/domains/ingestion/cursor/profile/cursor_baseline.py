"""Cursor baselines: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorBaselineStatus(StrEnum):
    """Where a cursor baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CursorBaseline:
    """A cursor baseline. Its code is unique within a tenant."""

    code: str
    title: str
    budget: float
    threshold: float
    notes: str
    reviewer: str
    source: str
    limit: int
    owner_team: str
    status: CursorBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CursorBaselineStatus) -> bool:
        match self.status:
            case CursorBaselineStatus.REQUESTED:
                return next_ == CursorBaselineStatus.REVOKED or next_ == CursorBaselineStatus.EXPIRED
            case CursorBaselineStatus.GRANTED:
                return next_ == CursorBaselineStatus.EXPIRED
            case CursorBaselineStatus.REVOKED:
                return next_ == CursorBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: CursorBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cursor baseline'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.limit) - self.threshold, 2)

    def copy(self) -> CursorBaseline:
        return CursorBaseline(
            code=self.code,
            title=self.title,
            budget=self.budget,
            threshold=self.threshold,
            notes=self.notes,
            reviewer=self.reviewer,
            source=self.source,
            limit=self.limit,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cursor_baseline(code: str, title: str) -> CursorBaseline:
    """Starts a cursor baseline in status requested."""
    return CursorBaseline(
        code=code,
        title=title,
        budget=0.0,
        threshold=0.0,
        notes="",
        reviewer="",
        source="",
        limit=0,
        owner_team="",
        status=CursorBaselineStatus.REQUESTED,
    )


class CursorBaselineRule(Protocol):
    """A rule a cursor baseline must pass. Check returns its problems, or none."""

    def check(self, item: CursorBaseline) -> list[str]: ...


@dataclass
class CursorBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CursorBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class CursorBaselineTitleLengthRule:
    max_length: int

    def check(self, item: CursorBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorBaselineRequiredTitleRule:
    message: str

    def check(self, item: CursorBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBaselineRequiredReviewerRule:
    message: str

    def check(self, item: CursorBaseline) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBaselineValidator:
    """Runs every rule of a cursor baseline."""

    rules: list[CursorBaselineRule]

    def validate(self, item: CursorBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_baseline_validator() -> CursorBaselineValidator:
    return CursorBaselineValidator(
        rules=[CursorBaselineAllowedTitleRule(allowed=["rolling"]), CursorBaselineTitleLengthRule(max_length=86400), CursorBaselineRequiredTitleRule(message="cursor baseline needs a value"), CursorBaselineRequiredReviewerRule(message="cursor baseline needs an entry")],
    )


class CursorBaselineStore(Protocol):
    """Keeps cursor baselines by code."""

    def find(self, code: str) -> CursorBaseline | None: ...

    def save(self, item: CursorBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorBaseline]: ...


@dataclass
class MemoryCursorBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorBaseline]
    order: list[str]

    def find(self, code: str) -> CursorBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorBaseline) -> None:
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

    def list(self) -> list[CursorBaseline]:
        out: list[CursorBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_baseline_store() -> CursorBaselineStore:
    return MemoryCursorBaselineStore(items={}, order=[])


@dataclass
class CachedCursorBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorBaselineStore
    entries: dict[str, CursorBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorBaseline]:
        return self.inner.list()


def new_cached_cursor_baseline_store(
    inner: MemoryCursorBaselineStore,
    ttl: int,
    clock: Clock,
) -> CursorBaselineStore:
    return CachedCursorBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorBaselineQuery:
    """Selects cursor baselines. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorBaseline) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorBaseline]) -> list[CursorBaseline]:
        matched: list[CursorBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_baselines(store: CursorBaselineStore, query: CursorBaselineQuery) -> list[CursorBaseline]:
    return query.apply(store.list())


class CursorBaselineFactor(Protocol):
    """One step of the cursor baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorBaseline, value: float) -> float: ...


@dataclass
class FlaggedCursorBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorBaselineLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: CursorBaseline, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class SourceCursorBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CursorBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCursorBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCursorBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCursorBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CursorBaselineEngine:
    """Runs the cursor baseline steps in order and keeps a trace of each."""

    steps: list[CursorBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CursorBaseline) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cursor_baseline_engine(flags: Registry) -> CursorBaselineEngine:
    return CursorBaselineEngine(
        steps=[FlaggedCursorBaselineAdjuster(flags=flags, flag="cursor-baseline-tiered", percent=-0.8), CursorBaselineLimitOffsetAdjuster(weight=1.25), SourceCursorBaselineAdjuster(factors={"west": 0.78, "north": 0.75, "east": 1.0}), TieredCursorBaselineAdjuster(bounds=[4286.0, 5414.0, 5673.0, 7557.0], rates=[1.04, 0.85, 1.05, 1.08]), PercentCursorBaselineAdjuster(percent=-14.4), MinimumCursorBaselineAdjuster(minimum=5.5)],
        trace=[],
        floor=4.4,
        ceiling=40198.6,
    )


@dataclass
class CursorBaselineReport:
    """Totals of cursor baselines by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_cursor_baseline_report(title: str, items: list[CursorBaseline], clock: Clock) -> CursorBaselineReport:
    groups: dict[str, list[CursorBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return CursorBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_cursor_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def cursor_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
