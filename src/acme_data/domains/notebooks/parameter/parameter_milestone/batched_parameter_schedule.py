"""Batched parameter schedules: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedParameterScheduleStatus(StrEnum):
    """Where a batched parameter schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedParameterSchedule:
    """The record of a batched parameter schedule and its current status."""

    code: str
    title: str
    tags: list[str]
    visible: bool
    timezone: str
    owner_id: str
    quantity: int
    status: BatchedParameterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedParameterScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedParameterScheduleStatus) -> bool:
        match self.status:
            case BatchedParameterScheduleStatus.PLANNED:
                return next_ == BatchedParameterScheduleStatus.CANCELLED
            case BatchedParameterScheduleStatus.SCHEDULED:
                match next_:
                    case BatchedParameterScheduleStatus.CANCELLED:
                        return True
                return False
            case BatchedParameterScheduleStatus.IN_PROGRESS:
                return next_ == BatchedParameterScheduleStatus.CANCELLED
            case BatchedParameterScheduleStatus.COMPLETED:
                return next_ == BatchedParameterScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedParameterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched parameter schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched parameter schedule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> BatchedParameterSchedule:
        return BatchedParameterSchedule(
            code=self.code,
            title=self.title,
            tags=self.tags,
            visible=self.visible,
            timezone=self.timezone,
            owner_id=self.owner_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_parameter_schedule(code: str, title: str) -> BatchedParameterSchedule:
    """Starts a batched parameter schedule in status planned."""
    return BatchedParameterSchedule(
        code=code,
        title=title,
        tags=[],
        visible=False,
        timezone="",
        owner_id="",
        quantity=0,
        status=BatchedParameterScheduleStatus.PLANNED,
    )


class BatchedParameterScheduleRule(Protocol):
    """A rule a batched parameter schedule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedParameterSchedule) -> list[str]: ...


@dataclass
class BatchedParameterScheduleTitleLengthRule:
    max_length: int

    def check(self, item: BatchedParameterSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedParameterScheduleVisibleGuardRule:
    limit: int

    def check(self, item: BatchedParameterSchedule) -> list[str]:
        if item.visible and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while visible"]
        return []


@dataclass
class BatchedParameterScheduleRequiredCodeRule:
    message: str

    def check(self, item: BatchedParameterSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedParameterScheduleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedParameterSchedule) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedParameterScheduleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedParameterSchedule) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedParameterScheduleOwnerIdLengthRule:
    max_length: int

    def check(self, item: BatchedParameterSchedule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedParameterScheduleValidator:
    """Runs every rule of a batched parameter schedule."""

    rules: list[BatchedParameterScheduleRule]

    def validate(self, item: BatchedParameterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedParameterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedParameterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_parameter_schedule_validator() -> BatchedParameterScheduleValidator:
    return BatchedParameterScheduleValidator(
        rules=[BatchedParameterScheduleTitleLengthRule(max_length=64), BatchedParameterScheduleVisibleGuardRule(limit=3600), BatchedParameterScheduleRequiredCodeRule(message="batched parameter schedule needs this field"), BatchedParameterScheduleQuantityRangeRule(min=255, max=1000), BatchedParameterScheduleTagsLimitRule(max_count=255, banned=["rolling", "adaptive"]), BatchedParameterScheduleOwnerIdLengthRule(max_length=255)],
    )


class BatchedParameterScheduleStore(Protocol):
    """Keeps batched parameter schedules by code."""

    def find(self, code: str) -> BatchedParameterSchedule | None: ...

    def save(self, item: BatchedParameterSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedParameterSchedule]: ...


@dataclass
class MemoryBatchedParameterScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedParameterSchedule]
    order: list[str]

    def find(self, code: str) -> BatchedParameterSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedParameterSchedule) -> None:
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

    def list(self) -> list[BatchedParameterSchedule]:
        out: list[BatchedParameterSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_parameter_schedule_store() -> BatchedParameterScheduleStore:
    return MemoryBatchedParameterScheduleStore(items={}, order=[])


@dataclass
class CachedBatchedParameterScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedParameterScheduleStore
    entries: dict[str, BatchedParameterSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedParameterSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedParameterSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedParameterSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedParameterSchedule]:
        return self.inner.list()


def new_cached_batched_parameter_schedule_store(
    inner: MemoryBatchedParameterScheduleStore,
    ttl: int,
    clock: Clock,
) -> BatchedParameterScheduleStore:
    return CachedBatchedParameterScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedParameterScheduleQuery:
    """Selects batched parameter schedules. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedParameterSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedParameterSchedule]) -> list[BatchedParameterSchedule]:
        matched: list[BatchedParameterSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_parameter_schedules(
    store: BatchedParameterScheduleStore,
    query: BatchedParameterScheduleQuery,
) -> list[BatchedParameterSchedule]:
    return query.apply(store.list())


class BatchedParameterScheduleModifier(Protocol):
    """One step of the batched parameter schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedParameterSchedule, value: float) -> float: ...


@dataclass
class RoundingBatchedParameterScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedParameterSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedParameterScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedParameterSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedParameterScheduleQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: BatchedParameterSchedule, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class BatchedParameterScheduleEngine:
    """Runs the batched parameter schedule steps in order and keeps a trace of each."""

    steps: list[BatchedParameterScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedParameterSchedule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedParameterSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_parameter_schedule_engine() -> BatchedParameterScheduleEngine:
    return BatchedParameterScheduleEngine(
        steps=[RoundingBatchedParameterScheduleAdjuster(step=0.05), TieredBatchedParameterScheduleAdjuster(bounds=[851.0, 2240.0, 6600.0], rates=[0.8, 0.89, 0.94]), BatchedParameterScheduleQuantityOffsetAdjuster(weight=0.8)],
        trace=[],
        floor=4.9,
        ceiling=87117.3,
    )


@dataclass
class BatchedParameterScheduleReport:
    """Totals of batched parameter schedules by title."""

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


def build_batched_parameter_schedule_report(
    title: str,
    items: list[BatchedParameterSchedule],
    clock: Clock,
) -> BatchedParameterScheduleReport:
    groups: dict[str, list[BatchedParameterSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedParameterSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedParameterScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedParameterScheduleService:
    """Moves batched parameter schedules through their life cycle and keeps a journal of what it did."""

    store: BatchedParameterScheduleStore
    validator: BatchedParameterScheduleValidator
    clock: Clock
    journal: list[str]
    engine: BatchedParameterScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedParameterScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedParameterScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched parameter schedule {code} not found")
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


def new_batched_parameter_schedule_service(
    store: BatchedParameterScheduleStore,
    clock: Clock,
) -> BatchedParameterScheduleService:
    return BatchedParameterScheduleService(
        store=store,
        validator=default_batched_parameter_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_parameter_schedule_engine(),
    )


def batched_parameter_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35687.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35687.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_batched_parameter_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-parameter-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_parameter_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
