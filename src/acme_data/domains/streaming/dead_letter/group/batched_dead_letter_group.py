"""Batched dead letter groups: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedDeadLetterGroupStatus(StrEnum):
    """Where a batched dead letter group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedDeadLetterGroup:
    """A batched dead letter group. Its code is unique within a tenant."""

    code: str
    title: str
    freshness_hours: int
    priority: int
    weight: float
    status: BatchedDeadLetterGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDeadLetterGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedDeadLetterGroupStatus) -> bool:
        match self.status:
            case BatchedDeadLetterGroupStatus.IDLE:
                match next_:
                    case BatchedDeadLetterGroupStatus.WARMING | BatchedDeadLetterGroupStatus.READY:
                        return True
                return False
            case BatchedDeadLetterGroupStatus.WARMING:
                return next_ == BatchedDeadLetterGroupStatus.READY or next_ == BatchedDeadLetterGroupStatus.STOPPED
            case BatchedDeadLetterGroupStatus.READY:
                match next_:
                    case BatchedDeadLetterGroupStatus.STOPPED:
                        return True
                return False
            case BatchedDeadLetterGroupStatus.DRAINING:
                return next_ == BatchedDeadLetterGroupStatus.STOPPED
        return False

    def move_to(self, next_: BatchedDeadLetterGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched dead letter group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched dead letter group'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) - float(self.priority), 2)

    def copy(self) -> BatchedDeadLetterGroup:
        return BatchedDeadLetterGroup(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_dead_letter_group(code: str, title: str) -> BatchedDeadLetterGroup:
    """Starts a batched dead letter group in status idle."""
    return BatchedDeadLetterGroup(
        code=code,
        title=title,
        freshness_hours=0,
        priority=0,
        weight=0.0,
        status=BatchedDeadLetterGroupStatus.IDLE,
    )


class BatchedDeadLetterGroupRule(Protocol):
    """A rule a batched dead letter group must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDeadLetterGroup) -> list[str]: ...


@dataclass
class BatchedDeadLetterGroupCodePrefixRule:
    prefix: str

    def check(self, item: BatchedDeadLetterGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedDeadLetterGroupWeightRangeRule:
    min: float
    max: float

    def check(self, item: BatchedDeadLetterGroup) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class BatchedDeadLetterGroupCodeLengthRule:
    max_length: int

    def check(self, item: BatchedDeadLetterGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDeadLetterGroupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: BatchedDeadLetterGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class BatchedDeadLetterGroupValidator:
    """Runs every rule of a batched dead letter group."""

    rules: list[BatchedDeadLetterGroupRule]

    def validate(self, item: BatchedDeadLetterGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDeadLetterGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDeadLetterGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_dead_letter_group_validator() -> BatchedDeadLetterGroupValidator:
    return BatchedDeadLetterGroupValidator(
        rules=[BatchedDeadLetterGroupCodePrefixRule(prefix="OPS"), BatchedDeadLetterGroupWeightRangeRule(min=4.3, max=3873.7), BatchedDeadLetterGroupCodeLengthRule(max_length=255), BatchedDeadLetterGroupAllowedTitleRule(allowed=["seasonal", "scheduled"])],
    )


class BatchedDeadLetterGroupStore(Protocol):
    """Keeps batched dead letter groups by code."""

    def find(self, code: str) -> BatchedDeadLetterGroup | None: ...

    def save(self, item: BatchedDeadLetterGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDeadLetterGroup]: ...


@dataclass
class MemoryBatchedDeadLetterGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDeadLetterGroup]
    order: list[str]

    def find(self, code: str) -> BatchedDeadLetterGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDeadLetterGroup) -> None:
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

    def list(self) -> list[BatchedDeadLetterGroup]:
        out: list[BatchedDeadLetterGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_dead_letter_group_store() -> BatchedDeadLetterGroupStore:
    return MemoryBatchedDeadLetterGroupStore(items={}, order=[])


@dataclass
class CachedBatchedDeadLetterGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDeadLetterGroupStore
    entries: dict[str, BatchedDeadLetterGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDeadLetterGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDeadLetterGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDeadLetterGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDeadLetterGroup]:
        return self.inner.list()


def new_cached_batched_dead_letter_group_store(
    inner: MemoryBatchedDeadLetterGroupStore,
    ttl: int,
    clock: Clock,
) -> BatchedDeadLetterGroupStore:
    return CachedBatchedDeadLetterGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDeadLetterGroupQuery:
    """Selects batched dead letter groups. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDeadLetterGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDeadLetterGroup]) -> list[BatchedDeadLetterGroup]:
        matched: list[BatchedDeadLetterGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_dead_letter_groups(
    store: BatchedDeadLetterGroupStore,
    query: BatchedDeadLetterGroupQuery,
) -> list[BatchedDeadLetterGroup]:
    return query.apply(store.list())


class BatchedDeadLetterGroupAdjuster(Protocol):
    """One step of the batched dead letter group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDeadLetterGroup, value: float) -> float: ...


@dataclass
class RoundingBatchedDeadLetterGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDeadLetterGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedDeadLetterGroupWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: BatchedDeadLetterGroup, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentBatchedDeadLetterGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDeadLetterGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedDeadLetterGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedDeadLetterGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleBatchedDeadLetterGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedDeadLetterGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedDeadLetterGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedDeadLetterGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedDeadLetterGroupEngine:
    """Runs the batched dead letter group steps in order and keeps a trace of each."""

    steps: list[BatchedDeadLetterGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedDeadLetterGroup) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[BatchedDeadLetterGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_dead_letter_group_engine(flags: Registry) -> BatchedDeadLetterGroupEngine:
    return BatchedDeadLetterGroupEngine(
        steps=[RoundingBatchedDeadLetterGroupAdjuster(step=1.0), BatchedDeadLetterGroupWeightOffsetAdjuster(weight=1.98), PercentBatchedDeadLetterGroupAdjuster(percent=22.2), MinimumBatchedDeadLetterGroupAdjuster(minimum=13.7), TitleBatchedDeadLetterGroupAdjuster(factors={"retail": 1.36}), FlaggedBatchedDeadLetterGroupAdjuster(flags=flags, flag="batched-dead-letter-group-primary", percent=1.1)],
        trace=[],
        floor=3.9,
        ceiling=18575.6,
    )


@dataclass
class BatchedDeadLetterGroupView:
    """How screens and exports show a batched dead letter group."""

    code_text: str
    title: str
    freshness_hours_text: str
    priority: str
    weight_text: str
    status_label: str


def to_batched_dead_letter_group_view(item: BatchedDeadLetterGroup) -> BatchedDeadLetterGroupView:
    return BatchedDeadLetterGroupView(
        code_text=item.code,
        title=truncate(item.title, 40),
        freshness_hours_text=str(item.freshness_hours),
        priority=str(item.priority),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_dead_letter_group_views(items: list[BatchedDeadLetterGroup]) -> list[BatchedDeadLetterGroupView]:
    views: list[BatchedDeadLetterGroupView] = []
    for item in items:
        views.append(to_batched_dead_letter_group_view(item))
    return views


def sum_batched_dead_letter_group_view(view: BatchedDeadLetterGroupView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_priority = int(view.priority)
    parsed_weight = float(view.weight_text)
    return float(parsed_freshness_hours) + float(parsed_priority) + parsed_weight


def classify_batched_dead_letter_group(score: float) -> str:
    """Names the band a batched dead letter group score falls in."""
    if score < 41.7:
        return "minimal"
    if score < 64.3:
        return "low"
    if score < 88.8:
        return "ok"
    return "critical"


def batched_dead_letter_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
