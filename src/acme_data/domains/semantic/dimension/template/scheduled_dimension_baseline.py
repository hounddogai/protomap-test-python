"""Scheduled dimension baselines: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rolling_path_baseline.manual_join_path_baseline import (
    ManualJoinPathBaseline,
)
from acme_data.domains.semantic.join_path.rolling_path_baseline.weighted_join_path_proposal import (
    weighted_join_path_proposal_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledDimensionBaselineStatus(StrEnum):
    """Where a scheduled dimension baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledDimensionBaseline:
    """One scheduled dimension baseline, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    created_at: int
    watermark: int
    source: str
    ends_at: int
    status: ScheduledDimensionBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDimensionBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDimensionBaselineStatus) -> bool:
        match self.status:
            case ScheduledDimensionBaselineStatus.IDLE:
                return next_ == ScheduledDimensionBaselineStatus.READY
            case ScheduledDimensionBaselineStatus.WARMING:
                return next_ == ScheduledDimensionBaselineStatus.STOPPED
            case ScheduledDimensionBaselineStatus.READY:
                match next_:
                    case ScheduledDimensionBaselineStatus.DRAINING | ScheduledDimensionBaselineStatus.STOPPED:
                        return True
                return False
            case ScheduledDimensionBaselineStatus.DRAINING:
                return next_ == ScheduledDimensionBaselineStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledDimensionBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled dimension baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled dimension baseline'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) - float(self.created_at), 2)

    def copy(self) -> ScheduledDimensionBaseline:
        return ScheduledDimensionBaseline(
            code=self.code,
            name=self.name,
            column=self.column,
            created_at=self.created_at,
            watermark=self.watermark,
            source=self.source,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_dimension_baseline(code: str, name: str) -> ScheduledDimensionBaseline:
    """Starts a scheduled dimension baseline in status idle."""
    return ScheduledDimensionBaseline(
        code=code,
        name=name,
        column="",
        created_at=0,
        watermark=0,
        source="",
        ends_at=0,
        status=ScheduledDimensionBaselineStatus.IDLE,
    )


class ScheduledDimensionBaselineRule(Protocol):
    """A rule a scheduled dimension baseline must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDimensionBaseline) -> list[str]: ...


@dataclass
class ScheduledDimensionBaselineSourceLengthRule:
    max_length: int

    def check(self, item: ScheduledDimensionBaseline) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDimensionBaselineAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledDimensionBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class ScheduledDimensionBaselineRequiredNameRule:
    message: str

    def check(self, item: ScheduledDimensionBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDimensionBaselineRequiredSourceRule:
    message: str

    def check(self, item: ScheduledDimensionBaseline) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDimensionBaselineValidator:
    """Runs every rule of a scheduled dimension baseline."""

    rules: list[ScheduledDimensionBaselineRule]

    def validate(self, item: ScheduledDimensionBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDimensionBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDimensionBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_dimension_baseline_validator() -> ScheduledDimensionBaselineValidator:
    return ScheduledDimensionBaselineValidator(
        rules=[ScheduledDimensionBaselineSourceLengthRule(max_length=1000), ScheduledDimensionBaselineAllowedNameRule(allowed=["regional"]), ScheduledDimensionBaselineRequiredNameRule(message="scheduled dimension baseline needs this field"), ScheduledDimensionBaselineRequiredSourceRule(message="scheduled dimension baseline needs an entry")],
    )


class ScheduledDimensionBaselineStore(Protocol):
    """Keeps scheduled dimension baselines by code."""

    def find(self, code: str) -> ScheduledDimensionBaseline | None: ...

    def save(self, item: ScheduledDimensionBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDimensionBaseline]: ...


@dataclass
class MemoryScheduledDimensionBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDimensionBaseline]
    order: list[str]

    def find(self, code: str) -> ScheduledDimensionBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDimensionBaseline) -> None:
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

    def list(self) -> list[ScheduledDimensionBaseline]:
        out: list[ScheduledDimensionBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_dimension_baseline_store() -> ScheduledDimensionBaselineStore:
    return MemoryScheduledDimensionBaselineStore(items={}, order=[])


@dataclass
class CachedScheduledDimensionBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDimensionBaselineStore
    entries: dict[str, ScheduledDimensionBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDimensionBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDimensionBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDimensionBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDimensionBaseline]:
        return self.inner.list()


def new_cached_scheduled_dimension_baseline_store(
    inner: MemoryScheduledDimensionBaselineStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDimensionBaselineStore:
    return CachedScheduledDimensionBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDimensionBaselineQuery:
    """Selects scheduled dimension baselines. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDimensionBaseline) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDimensionBaseline]) -> list[ScheduledDimensionBaseline]:
        matched: list[ScheduledDimensionBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_dimension_baselines(
    store: ScheduledDimensionBaselineStore,
    query: ScheduledDimensionBaselineQuery,
) -> list[ScheduledDimensionBaseline]:
    return query.apply(store.list())


class ScheduledDimensionBaselineFactor(Protocol):
    """One step of the scheduled dimension baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDimensionBaseline, value: float) -> float: ...


@dataclass
class FlaggedScheduledDimensionBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDimensionBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledDimensionBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDimensionBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledDimensionBaselineCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ScheduledDimensionBaseline, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class ScheduledDimensionBaselineEngine:
    """Runs the scheduled dimension baseline steps in order and keeps a trace of each."""

    steps: list[ScheduledDimensionBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledDimensionBaseline) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledDimensionBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_dimension_baseline_engine(flags: Registry) -> ScheduledDimensionBaselineEngine:
    return ScheduledDimensionBaselineEngine(
        steps=[FlaggedScheduledDimensionBaselineAdjuster(flags=flags, flag="scheduled-dimension-baseline-adaptive", percent=7.3), RoundingScheduledDimensionBaselineAdjuster(step=0.05), ScheduledDimensionBaselineCreatedAtOffsetAdjuster(weight=1.89)],
        trace=[],
        floor=2.7,
        ceiling=99513.1,
    )


@dataclass
class ScheduledDimensionBaselineView:
    """How screens and exports show a scheduled dimension baseline."""

    code: str
    name: str
    column: str
    created_at_text: str
    watermark: str
    source: str
    ends_at: str
    status_label: str


def to_scheduled_dimension_baseline_view(item: ScheduledDimensionBaseline) -> ScheduledDimensionBaselineView:
    return ScheduledDimensionBaselineView(
        code=item.code,
        name=item.name,
        column=item.column,
        created_at_text=str(item.created_at),
        watermark=str(item.watermark),
        source=item.source,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_dimension_baseline_views(
    items: list[ScheduledDimensionBaseline],
) -> list[ScheduledDimensionBaselineView]:
    views: list[ScheduledDimensionBaselineView] = []
    for item in items:
        views.append(to_scheduled_dimension_baseline_view(item))
    return views


def sum_scheduled_dimension_baseline_view(view: ScheduledDimensionBaselineView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_watermark = int(view.watermark)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_created_at) + float(parsed_watermark) + float(parsed_ends_at)


@dataclass
class ScheduledDimensionBaselineService:
    """Moves scheduled dimension baselines through their life cycle and keeps a journal of what it did."""

    store: ScheduledDimensionBaselineStore
    validator: ScheduledDimensionBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledDimensionBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled dimension baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledDimensionBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled dimension baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledDimensionBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled dimension baseline {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_dimension_baseline_service(
    store: ScheduledDimensionBaselineStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledDimensionBaselineService:
    return ScheduledDimensionBaselineService(
        store=store,
        validator=default_scheduled_dimension_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_dimension_baseline_engine(flags),
    )


def scheduled_dimension_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def scheduled_dimension_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86004.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86004.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_dimension_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_dimension_baseline(score: float) -> str:
    """Names the band a scheduled dimension baseline score falls in."""
    if score < 17.1:
        return "medium"
    if score < 20.0:
        return "low"
    if score < 92.5:
        return "critical"
    return "watch"


def summarize_manual_join_path_baselines_for_baseline(items: list[ManualJoinPathBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_dimension_baselines_from_baseline(
    items: list[ManualJoinPathBaseline],
) -> list[ScheduledDimensionBaseline]:
    out: list[ScheduledDimensionBaseline] = []
    for item in items:
        derived = new_scheduled_dimension_baseline(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_scheduled_dimension_baseline(item: ScheduledDimensionBaseline) -> str:
    return weighted_join_path_proposal_bucket(item.weighted_load())
