"""Sync run groups: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.claim.mapping_plan import MappingPlan, mapping_plan_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunGroupStatus(StrEnum):
    """Where a sync run group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SyncRunGroup:
    """A sync run group as the sync run team keeps it."""

    code: str
    name: str
    title: str
    score: float
    column: str
    maximum: float
    status: SyncRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunGroupStatus) -> bool:
        match self.status:
            case SyncRunGroupStatus.CREATED:
                match next_:
                    case SyncRunGroupStatus.PUBLISHED | SyncRunGroupStatus.RETIRED:
                        return True
                return False
            case SyncRunGroupStatus.VALIDATED:
                return next_ == SyncRunGroupStatus.PUBLISHED
            case SyncRunGroupStatus.PUBLISHED:
                return next_ == SyncRunGroupStatus.RETIRED
        return False

    def move_to(self, next_: SyncRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'sync run group'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.maximum + self.score, 2)

    def copy(self) -> SyncRunGroup:
        return SyncRunGroup(
            code=self.code,
            name=self.name,
            title=self.title,
            score=self.score,
            column=self.column,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_group(code: str, name: str) -> SyncRunGroup:
    """Starts a sync run group in status created."""
    return SyncRunGroup(
        code=code,
        name=name,
        title="",
        score=0.0,
        column="",
        maximum=0.0,
        status=SyncRunGroupStatus.CREATED,
    )


class SyncRunGroupRule(Protocol):
    """A rule a sync run group must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunGroup) -> list[str]: ...


@dataclass
class SyncRunGroupCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunGroupRequiredColumnRule:
    message: str

    def check(self, item: SyncRunGroup) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunGroupMaximumRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunGroup) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunGroupRequiredCodeRule:
    message: str

    def check(self, item: SyncRunGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunGroupCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunGroupRequiredNameRule:
    message: str

    def check(self, item: SyncRunGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunGroupValidator:
    """Runs every rule of a sync run group."""

    rules: list[SyncRunGroupRule]

    def validate(self, item: SyncRunGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_group_validator() -> SyncRunGroupValidator:
    return SyncRunGroupValidator(
        rules=[SyncRunGroupCodeLengthRule(max_length=64), SyncRunGroupRequiredColumnRule(message="sync run group needs this field"), SyncRunGroupMaximumRangeRule(min=2.4, max=815.3), SyncRunGroupRequiredCodeRule(message="sync run group needs this field"), SyncRunGroupCodePrefixRule(prefix="X"), SyncRunGroupRequiredNameRule(message="sync run group needs this field")],
    )


class SyncRunGroupStore(Protocol):
    """Keeps sync run groups by code."""

    def find(self, code: str) -> SyncRunGroup | None: ...

    def save(self, item: SyncRunGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunGroup]: ...


@dataclass
class MemorySyncRunGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunGroup]
    order: list[str]

    def find(self, code: str) -> SyncRunGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunGroup) -> None:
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

    def list(self) -> list[SyncRunGroup]:
        out: list[SyncRunGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_group_store() -> SyncRunGroupStore:
    return MemorySyncRunGroupStore(items={}, order=[])


@dataclass
class CachedSyncRunGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunGroupStore
    entries: dict[str, SyncRunGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunGroup]:
        return self.inner.list()


def new_cached_sync_run_group_store(inner: MemorySyncRunGroupStore, ttl: int, clock: Clock) -> SyncRunGroupStore:
    return CachedSyncRunGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunGroupQuery:
    """Selects sync run groups. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunGroup]) -> list[SyncRunGroup]:
        matched: list[SyncRunGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_groups(store: SyncRunGroupStore, query: SyncRunGroupQuery) -> list[SyncRunGroup]:
    return query.apply(store.list())


class SyncRunGroupFactor(Protocol):
    """One step of the sync run group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunGroup, value: float) -> float: ...


@dataclass
class TieredSyncRunGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameSyncRunGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SyncRunGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSyncRunGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunGroupEngine:
    """Runs the sync run group steps in order and keeps a trace of each."""

    steps: list[SyncRunGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunGroup) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_group_engine() -> SyncRunGroupEngine:
    return SyncRunGroupEngine(
        steps=[TieredSyncRunGroupAdjuster(bounds=[1655.0, 6028.0, 8185.0], rates=[1.19, 1.08, 1.05]), NameSyncRunGroupAdjuster(factors={"retail": 1.1}), RoundingSyncRunGroupAdjuster(step=0.05)],
        trace=[],
        floor=4.7,
        ceiling=9098.2,
    )


@dataclass
class SyncRunGroupReport:
    """Totals of sync run groups by name."""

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


def build_sync_run_group_report(title: str, items: list[SyncRunGroup], clock: Clock) -> SyncRunGroupReport:
    groups: dict[str, list[SyncRunGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return SyncRunGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SyncRunGroupManager:
    """Moves sync run groups through their life cycle and keeps a journal of what it did."""

    store: SyncRunGroupStore
    validator: SyncRunGroupValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run group {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunGroupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunGroupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run group {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_sync_run_group_manager(store: SyncRunGroupStore, clock: Clock) -> SyncRunGroupManager:
    return SyncRunGroupManager(
        store=store,
        validator=default_sync_run_group_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_group_engine(),
    )


def sync_run_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_sync_run_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def sync_run_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6841.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6841.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_mapping_plans_for_group(items: list[MappingPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_sync_run_groups_from_plan(items: list[MappingPlan]) -> list[SyncRunGroup]:
    out: list[SyncRunGroup] = []
    for item in items:
        derived = new_sync_run_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_sync_run_group(item: SyncRunGroup) -> str:
    return mapping_plan_bucket(item.weighted_volume())
