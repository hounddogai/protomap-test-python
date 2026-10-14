"""Cursor groups: the record, its validation rules, stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.profile.default_sync_run_preference import DefaultSyncRunPreference
from acme_data.domains.ingestion.sync_run.profile.regional_sync_run_override import (
    normalize_regional_sync_run_override_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorGroupStatus(StrEnum):
    """Where a cursor group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CursorGroup:
    """A cursor group as the cursor team keeps it."""

    code: str
    name: str
    phone: str
    model_id: str
    owner_id: str
    ends_at: int
    approved: bool
    channel: str
    sample_rate: float
    budget: float
    batch_size: int
    status: CursorGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CursorGroupStatus) -> bool:
        match self.status:
            case CursorGroupStatus.NEW:
                return next_ == CursorGroupStatus.FAILED
            case CursorGroupStatus.QUEUED:
                match next_:
                    case CursorGroupStatus.RUNNING:
                        return True
                return False
            case CursorGroupStatus.RUNNING:
                return next_ == CursorGroupStatus.DONE
            case CursorGroupStatus.DONE:
                return next_ == CursorGroupStatus.FAILED
        return False

    def move_to(self, next_: CursorGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) - float(self.batch_size), 2)

    def copy(self) -> CursorGroup:
        return CursorGroup(
            code=self.code,
            name=self.name,
            phone=self.phone,
            model_id=self.model_id,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            approved=self.approved,
            channel=self.channel,
            sample_rate=self.sample_rate,
            budget=self.budget,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cursor_group(code: str, name: str) -> CursorGroup:
    """Starts a cursor group in status new."""
    return CursorGroup(
        code=code,
        name=name,
        phone="",
        model_id="",
        owner_id="",
        ends_at=0,
        approved=False,
        channel="",
        sample_rate=0.0,
        budget=0.0,
        batch_size=0,
        status=CursorGroupStatus.NEW,
    )


class CursorGroupRule(Protocol):
    """A rule a cursor group must pass. Check returns its problems, or none."""

    def check(self, item: CursorGroup) -> list[str]: ...


@dataclass
class CursorGroupRequiredPhoneRule:
    message: str

    def check(self, item: CursorGroup) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorGroupCodeLengthRule:
    max_length: int

    def check(self, item: CursorGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorGroupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CursorGroup) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class CursorGroupRequiredModelIdRule:
    message: str

    def check(self, item: CursorGroup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorGroupValidator:
    """Runs every rule of a cursor group."""

    rules: list[CursorGroupRule]

    def validate(self, item: CursorGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_group_validator() -> CursorGroupValidator:
    return CursorGroupValidator(
        rules=[CursorGroupRequiredPhoneRule(message="cursor group needs a value"), CursorGroupCodeLengthRule(max_length=3600), CursorGroupEndsAtRangeRule(min=80, max=86400), CursorGroupRequiredModelIdRule(message="cursor group needs a value")],
    )


class CursorGroupStore(Protocol):
    """Keeps cursor groups by code."""

    def find(self, code: str) -> CursorGroup | None: ...

    def save(self, item: CursorGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorGroup]: ...


@dataclass
class MemoryCursorGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorGroup]
    order: list[str]

    def find(self, code: str) -> CursorGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorGroup) -> None:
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

    def list(self) -> list[CursorGroup]:
        out: list[CursorGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_group_store() -> CursorGroupStore:
    return MemoryCursorGroupStore(items={}, order=[])


@dataclass
class CachedCursorGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorGroupStore
    entries: dict[str, CursorGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorGroup]:
        return self.inner.list()


def new_cached_cursor_group_store(inner: MemoryCursorGroupStore, ttl: int, clock: Clock) -> CursorGroupStore:
    return CachedCursorGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorGroupQuery:
    """Selects cursor groups. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorGroup]) -> list[CursorGroup]:
        matched: list[CursorGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_groups(store: CursorGroupStore, query: CursorGroupQuery) -> list[CursorGroup]:
    return query.apply(store.list())


class CursorGroupFactor(Protocol):
    """One step of the cursor group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorGroup, value: float) -> float: ...


@dataclass
class TieredCursorGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCursorGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCursorGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCursorGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelCursorGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CursorGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CursorGroupBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: CursorGroup, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CursorGroupEngine:
    """Runs the cursor group steps in order and keeps a trace of each."""

    steps: list[CursorGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorGroup) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[CursorGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_group_engine() -> CursorGroupEngine:
    return CursorGroupEngine(
        steps=[TieredCursorGroupAdjuster(bounds=[936.0, 6438.0, 6639.0], rates=[1.04, 1.04, 1.11]), MinimumCursorGroupAdjuster(minimum=41.1), RoundingCursorGroupAdjuster(step=5.0), PercentCursorGroupAdjuster(percent=-15.9), ChannelCursorGroupAdjuster(factors={"west": 1.32, "retail": 0.9, "south": 0.79}), CursorGroupBatchSizeOffsetAdjuster(weight=0.87)],
        trace=[],
        floor=1.8,
        ceiling=61170.3,
    )


@dataclass
class CursorGroupView:
    """How screens and exports show a cursor group."""

    code: str
    name: str
    phone: str
    model_id_text: str
    owner_id: str
    ends_at: str
    approved: str
    channel: str
    sample_rate: str
    budget_text: str
    batch_size_text: str
    status_label: str


def to_cursor_group_view(item: CursorGroup) -> CursorGroupView:
    return CursorGroupView(
        code=item.code,
        name=truncate(item.name, 80),
        phone=item.phone,
        model_id_text=item.model_id,
        owner_id=item.owner_id,
        ends_at=str(item.ends_at),
        approved=f"{item.approved}",
        channel=item.channel,
        sample_rate=format(item.sample_rate, ".2f"),
        budget_text=format(item.budget, ".2f"),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_group_views(items: list[CursorGroup]) -> list[CursorGroupView]:
    views: list[CursorGroupView] = []
    for item in items:
        views.append(to_cursor_group_view(item))
    return views


def sum_cursor_group_view(view: CursorGroupView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_budget = float(view.budget_text)
    return float(parsed_ends_at) + parsed_sample_rate + parsed_budget


@dataclass
class CursorGroupReport:
    """Totals of cursor groups by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_cursor_group_report(title: str, items: list[CursorGroup], clock: Clock) -> CursorGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return CursorGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_cursor_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cursor_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def cursor_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53259.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53259.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_cursor_group(score: float) -> str:
    """Names the band a cursor group score falls in."""
    if score < 3.3:
        return "watch"
    if score < 36.6:
        return "ok"
    return "critical"


def summarize_default_sync_run_preferences_for_group(items: list[DefaultSyncRunPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_cursor_groups_from_preference(items: list[DefaultSyncRunPreference]) -> list[CursorGroup]:
    out: list[CursorGroup] = []
    for item in items:
        derived = new_cursor_group(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_cursor_group(item: CursorGroup) -> str:
    return normalize_regional_sync_run_override_code(item.code)
