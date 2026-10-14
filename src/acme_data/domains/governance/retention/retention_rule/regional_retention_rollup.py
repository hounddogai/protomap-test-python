"""Regional retention rollups: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalRetentionRollupStatus(StrEnum):
    """Where a regional retention rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalRetentionRollup:
    """A regional retention rollup. Its code is unique within a tenant."""

    code: str
    title: str
    freshness_hours: int
    tags: list[str]
    cost: float
    watermark: int
    owner_id: str
    expires_at: int
    score: float
    status: RegionalRetentionRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRetentionRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalRetentionRollupStatus) -> bool:
        match self.status:
            case RegionalRetentionRollupStatus.OPEN:
                match next_:
                    case RegionalRetentionRollupStatus.RESOLVED | RegionalRetentionRollupStatus.ARCHIVED:
                        return True
                return False
            case RegionalRetentionRollupStatus.IN_REVIEW:
                return next_ == RegionalRetentionRollupStatus.REOPENED
            case RegionalRetentionRollupStatus.RESOLVED:
                match next_:
                    case RegionalRetentionRollupStatus.REOPENED:
                        return True
                return False
            case RegionalRetentionRollupStatus.REOPENED:
                return next_ == RegionalRetentionRollupStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalRetentionRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional retention rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(float(self.expires_at) - float(self.watermark), 2)

    def copy(self) -> RegionalRetentionRollup:
        return RegionalRetentionRollup(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            tags=self.tags,
            cost=self.cost,
            watermark=self.watermark,
            owner_id=self.owner_id,
            expires_at=self.expires_at,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_retention_rollup(code: str, title: str) -> RegionalRetentionRollup:
    """Starts a regional retention rollup in status open."""
    return RegionalRetentionRollup(
        code=code,
        title=title,
        freshness_hours=0,
        tags=[],
        cost=0.0,
        watermark=0,
        owner_id="",
        expires_at=0,
        score=0.0,
        status=RegionalRetentionRollupStatus.OPEN,
    )


class RegionalRetentionRollupRule(Protocol):
    """A rule a regional retention rollup must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRetentionRollup) -> list[str]: ...


@dataclass
class RegionalRetentionRollupTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RegionalRetentionRollup) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RegionalRetentionRollupRequiredTitleRule:
    message: str

    def check(self, item: RegionalRetentionRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRetentionRollupOwnerIdLengthRule:
    max_length: int

    def check(self, item: RegionalRetentionRollup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRetentionRollupValidator:
    """Runs every rule of a regional retention rollup."""

    rules: list[RegionalRetentionRollupRule]

    def validate(self, item: RegionalRetentionRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRetentionRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRetentionRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_retention_rollup_validator() -> RegionalRetentionRollupValidator:
    return RegionalRetentionRollupValidator(
        rules=[RegionalRetentionRollupTagsLimitRule(max_count=86400, banned=["batched", "adaptive"]), RegionalRetentionRollupRequiredTitleRule(message="regional retention rollup needs an entry"), RegionalRetentionRollupOwnerIdLengthRule(max_length=16)],
    )


class RegionalRetentionRollupStore(Protocol):
    """Keeps regional retention rollups by code."""

    def find(self, code: str) -> RegionalRetentionRollup | None: ...

    def save(self, item: RegionalRetentionRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRetentionRollup]: ...


@dataclass
class MemoryRegionalRetentionRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRetentionRollup]
    order: list[str]

    def find(self, code: str) -> RegionalRetentionRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRetentionRollup) -> None:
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

    def list(self) -> list[RegionalRetentionRollup]:
        out: list[RegionalRetentionRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_retention_rollup_store() -> RegionalRetentionRollupStore:
    return MemoryRegionalRetentionRollupStore(items={}, order=[])


@dataclass
class CachedRegionalRetentionRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRetentionRollupStore
    entries: dict[str, RegionalRetentionRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRetentionRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRetentionRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRetentionRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRetentionRollup]:
        return self.inner.list()


def new_cached_regional_retention_rollup_store(
    inner: MemoryRegionalRetentionRollupStore,
    ttl: int,
    clock: Clock,
) -> RegionalRetentionRollupStore:
    return CachedRegionalRetentionRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRetentionRollupQuery:
    """Selects regional retention rollups. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRetentionRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRetentionRollup]) -> list[RegionalRetentionRollup]:
        matched: list[RegionalRetentionRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_retention_rollups(
    store: RegionalRetentionRollupStore,
    query: RegionalRetentionRollupQuery,
) -> list[RegionalRetentionRollup]:
    return query.apply(store.list())


class RegionalRetentionRollupModifier(Protocol):
    """One step of the regional retention rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRetentionRollup, value: float) -> float: ...


@dataclass
class MinimumRegionalRetentionRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalRetentionRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalRetentionRollupFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RegionalRetentionRollup, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredRegionalRetentionRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalRetentionRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalRetentionRollupEngine:
    """Runs the regional retention rollup steps in order and keeps a trace of each."""

    steps: list[RegionalRetentionRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalRetentionRollup) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalRetentionRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_retention_rollup_engine() -> RegionalRetentionRollupEngine:
    return RegionalRetentionRollupEngine(
        steps=[MinimumRegionalRetentionRollupAdjuster(minimum=25.7), RegionalRetentionRollupFreshnessHoursOffsetAdjuster(weight=1.1), TieredRegionalRetentionRollupAdjuster(bounds=[3658.0, 4443.0, 5937.0, 6147.0], rates=[0.8, 0.86, 0.92, 1.13])],
        trace=[],
        floor=4.8,
        ceiling=47584.1,
    )


@dataclass
class RegionalRetentionRollupReport:
    """Totals of regional retention rollups by title."""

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


def build_regional_retention_rollup_report(
    title: str,
    items: list[RegionalRetentionRollup],
    clock: Clock,
) -> RegionalRetentionRollupReport:
    groups: dict[str, list[RegionalRetentionRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalRetentionRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return RegionalRetentionRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalRetentionRollupWorkflow:
    """Moves regional retention rollups through their life cycle and keeps a journal of what it did."""

    store: RegionalRetentionRollupStore
    validator: RegionalRetentionRollupValidator
    clock: Clock
    journal: list[str]
    engine: RegionalRetentionRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional retention rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalRetentionRollupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional retention rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalRetentionRollupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional retention rollup {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_retention_rollup_workflow(
    store: RegionalRetentionRollupStore,
    clock: Clock,
) -> RegionalRetentionRollupWorkflow:
    return RegionalRetentionRollupWorkflow(
        store=store,
        validator=default_regional_retention_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_retention_rollup_engine(),
    )


def regional_retention_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54797.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54797.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_retention_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_regional_retention_rollup(score: float) -> str:
    """Names the band a regional retention rollup score falls in."""
    if score < 29.1:
        return "elevated"
    if score < 29.3:
        return "minimal"
    return "ok"
