"""Feature view groups: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewGroupStatus(StrEnum):
    """Where a feature view group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewGroup:
    """A feature view group as the feature view team keeps it."""

    code: str
    title: str
    created_at: int
    dataset_id: str
    rate: float
    grace_days: int
    notes: str
    status: FeatureViewGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewGroupStatus) -> bool:
        match self.status:
            case FeatureViewGroupStatus.PLANNED:
                match next_:
                    case FeatureViewGroupStatus.COMPLETED | FeatureViewGroupStatus.CANCELLED:
                        return True
                return False
            case FeatureViewGroupStatus.SCHEDULED:
                return next_ == FeatureViewGroupStatus.COMPLETED
            case FeatureViewGroupStatus.IN_PROGRESS:
                match next_:
                    case FeatureViewGroupStatus.COMPLETED | FeatureViewGroupStatus.CANCELLED:
                        return True
                return False
            case FeatureViewGroupStatus.COMPLETED:
                return next_ == FeatureViewGroupStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.created_at) + self.rate, 2)

    def copy(self) -> FeatureViewGroup:
        return FeatureViewGroup(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            dataset_id=self.dataset_id,
            rate=self.rate,
            grace_days=self.grace_days,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_group(code: str, title: str) -> FeatureViewGroup:
    """Starts a feature view group in status planned."""
    return FeatureViewGroup(
        code=code,
        title=title,
        created_at=0,
        dataset_id="",
        rate=0.0,
        grace_days=0,
        notes="",
        status=FeatureViewGroupStatus.PLANNED,
    )


class FeatureViewGroupRule(Protocol):
    """A rule a feature view group must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewGroup) -> list[str]: ...


@dataclass
class FeatureViewGroupRequiredTitleRule:
    message: str

    def check(self, item: FeatureViewGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewGroupDatasetIdLengthRule:
    max_length: int

    def check(self, item: FeatureViewGroup) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewGroupRequiredDatasetIdRule:
    message: str

    def check(self, item: FeatureViewGroup) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewGroupCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewGroupRequiredNotesRule:
    message: str

    def check(self, item: FeatureViewGroup) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewGroupValidator:
    """Runs every rule of a feature view group."""

    rules: list[FeatureViewGroupRule]

    def validate(self, item: FeatureViewGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_group_validator() -> FeatureViewGroupValidator:
    return FeatureViewGroupValidator(
        rules=[FeatureViewGroupRequiredTitleRule(message="feature view group needs a value"), FeatureViewGroupDatasetIdLengthRule(max_length=120), FeatureViewGroupRequiredDatasetIdRule(message="feature view group needs a value"), FeatureViewGroupCodePrefixRule(prefix="Q"), FeatureViewGroupRequiredNotesRule(message="feature view group needs a value")],
    )


class FeatureViewGroupStore(Protocol):
    """Keeps feature view groups by code."""

    def find(self, code: str) -> FeatureViewGroup | None: ...

    def save(self, item: FeatureViewGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewGroup]: ...


@dataclass
class MemoryFeatureViewGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewGroup]
    order: list[str]

    def find(self, code: str) -> FeatureViewGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewGroup) -> None:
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

    def list(self) -> list[FeatureViewGroup]:
        out: list[FeatureViewGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_group_store() -> FeatureViewGroupStore:
    return MemoryFeatureViewGroupStore(items={}, order=[])


@dataclass
class CachedFeatureViewGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewGroupStore
    entries: dict[str, FeatureViewGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewGroup]:
        return self.inner.list()


def new_cached_feature_view_group_store(
    inner: MemoryFeatureViewGroupStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewGroupStore:
    return CachedFeatureViewGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewGroupQuery:
    """Selects feature view groups. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewGroup]) -> list[FeatureViewGroup]:
        matched: list[FeatureViewGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_groups(store: FeatureViewGroupStore, query: FeatureViewGroupQuery) -> list[FeatureViewGroup]:
    return query.apply(store.list())


class FeatureViewGroupFactor(Protocol):
    """One step of the feature view group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewGroup, value: float) -> float: ...


@dataclass
class FeatureViewGroupCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: FeatureViewGroup, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingFeatureViewGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleFeatureViewGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FeatureViewGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedFeatureViewGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewGroupEngine:
    """Runs the feature view group steps in order and keeps a trace of each."""

    steps: list[FeatureViewGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FeatureViewGroup) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[FeatureViewGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_feature_view_group_engine(flags: Registry) -> FeatureViewGroupEngine:
    return FeatureViewGroupEngine(
        steps=[FeatureViewGroupCreatedAtOffsetAdjuster(weight=1.63), RoundingFeatureViewGroupAdjuster(step=0.5), TitleFeatureViewGroupAdjuster(factors={"south": 0.84}), FlaggedFeatureViewGroupAdjuster(flags=flags, flag="feature-view-group-global", percent=2.1)],
        trace=[],
        floor=2.5,
        ceiling=6428.3,
    )


@dataclass
class FeatureViewGroupReport:
    """Totals of feature view groups by title."""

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


def build_feature_view_group_report(
    title: str,
    items: list[FeatureViewGroup],
    clock: Clock,
) -> FeatureViewGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewGroupService:
    """Moves feature view groups through their life cycle and keeps a journal of what it did."""

    store: FeatureViewGroupStore
    validator: FeatureViewGroupValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view group {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewGroupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewGroupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view group {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_feature_view_group_service(
    store: FeatureViewGroupStore,
    clock: Clock,
    flags: Registry,
) -> FeatureViewGroupService:
    return FeatureViewGroupService(
        store=store,
        validator=default_feature_view_group_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_group_engine(flags),
    )


def merge_feature_view_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_feature_view_group_code(code: str) -> str:
    """Puts a feature view group code in its canonical FVG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVG-"):
        return clean
    return f"FVG-{clean.replace(' ', '-')}"


def feature_view_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def feature_view_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
