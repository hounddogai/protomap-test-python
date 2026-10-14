"""Manual view thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualViewThresholdStatus(StrEnum):
    """Where a manual view threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualViewThreshold:
    """One manual view threshold, with what the planners need to act on it."""

    code: str
    name: str
    cost: float
    batch_size: int
    summary: str
    partition: str
    capacity: int
    attempts: int
    status: ManualViewThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualViewThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualViewThresholdStatus) -> bool:
        match self.status:
            case ManualViewThresholdStatus.OPEN:
                return next_ == ManualViewThresholdStatus.ARCHIVED
            case ManualViewThresholdStatus.IN_REVIEW:
                return next_ == ManualViewThresholdStatus.RESOLVED or next_ == ManualViewThresholdStatus.ARCHIVED
            case ManualViewThresholdStatus.RESOLVED:
                match next_:
                    case ManualViewThresholdStatus.REOPENED | ManualViewThresholdStatus.ARCHIVED:
                        return True
                return False
            case ManualViewThresholdStatus.REOPENED:
                match next_:
                    case ManualViewThresholdStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualViewThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual view threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(float(self.batch_size) + self.cost, 2)

    def copy(self) -> ManualViewThreshold:
        return ManualViewThreshold(
            code=self.code,
            name=self.name,
            cost=self.cost,
            batch_size=self.batch_size,
            summary=self.summary,
            partition=self.partition,
            capacity=self.capacity,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_view_threshold(code: str, name: str) -> ManualViewThreshold:
    """Starts a manual view threshold in status open."""
    return ManualViewThreshold(
        code=code,
        name=name,
        cost=0.0,
        batch_size=0,
        summary="",
        partition="",
        capacity=0,
        attempts=0,
        status=ManualViewThresholdStatus.OPEN,
    )


class ManualViewThresholdRule(Protocol):
    """A rule a manual view threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualViewThreshold) -> list[str]: ...


@dataclass
class ManualViewThresholdCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ManualViewThreshold) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualViewThresholdBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualViewThreshold) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ManualViewThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ManualViewThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualViewThresholdRequiredPartitionRule:
    message: str

    def check(self, item: ManualViewThreshold) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualViewThresholdValidator:
    """Runs every rule of a manual view threshold."""

    rules: list[ManualViewThresholdRule]

    def validate(self, item: ManualViewThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualViewThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualViewThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_view_threshold_validator() -> ManualViewThresholdValidator:
    return ManualViewThresholdValidator(
        rules=[ManualViewThresholdCapacityRangeRule(min=120, max=3600), ManualViewThresholdBatchSizeRangeRule(min=32, max=3600), ManualViewThresholdCodePrefixRule(prefix="X"), ManualViewThresholdRequiredPartitionRule(message="manual view threshold needs a value")],
    )


class ManualViewThresholdStore(Protocol):
    """Keeps manual view thresholds by code."""

    def find(self, code: str) -> ManualViewThreshold | None: ...

    def save(self, item: ManualViewThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualViewThreshold]: ...


@dataclass
class MemoryManualViewThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualViewThreshold]
    order: list[str]

    def find(self, code: str) -> ManualViewThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualViewThreshold) -> None:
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

    def list(self) -> list[ManualViewThreshold]:
        out: list[ManualViewThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_view_threshold_store() -> ManualViewThresholdStore:
    return MemoryManualViewThresholdStore(items={}, order=[])


@dataclass
class CachedManualViewThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualViewThresholdStore
    entries: dict[str, ManualViewThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualViewThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualViewThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualViewThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualViewThreshold]:
        return self.inner.list()


def new_cached_manual_view_threshold_store(
    inner: MemoryManualViewThresholdStore,
    ttl: int,
    clock: Clock,
) -> ManualViewThresholdStore:
    return CachedManualViewThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualViewThresholdQuery:
    """Selects manual view thresholds. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualViewThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualViewThreshold]) -> list[ManualViewThreshold]:
        matched: list[ManualViewThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_view_thresholds(
    store: ManualViewThresholdStore,
    query: ManualViewThresholdQuery,
) -> list[ManualViewThreshold]:
    return query.apply(store.list())


class ManualViewThresholdAdjuster(Protocol):
    """One step of the manual view threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualViewThreshold, value: float) -> float: ...


@dataclass
class PercentManualViewThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualViewThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualViewThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualViewThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualViewThresholdAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ManualViewThreshold, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CapManualViewThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualViewThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualViewThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualViewThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualViewThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualViewThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualViewThresholdEngine:
    """Runs the manual view threshold steps in order and keeps a trace of each."""

    steps: list[ManualViewThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualViewThreshold) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[ManualViewThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_view_threshold_engine(flags: Registry) -> ManualViewThresholdEngine:
    return ManualViewThresholdEngine(
        steps=[PercentManualViewThresholdAdjuster(percent=-9.7), MinimumManualViewThresholdAdjuster(minimum=8.0), ManualViewThresholdAttemptsOffsetAdjuster(weight=1.99), CapManualViewThresholdAdjuster(cap=22886.0), FlaggedManualViewThresholdAdjuster(flags=flags, flag="manual-view-threshold-strict", percent=-9.6), RoundingManualViewThresholdAdjuster(step=0.05)],
        trace=[],
        floor=3.1,
        ceiling=73955.2,
    )


@dataclass
class ManualViewThresholdView:
    """How screens and exports show a manual view threshold."""

    code: str
    name: str
    cost: str
    batch_size: str
    summary: str
    partition: str
    capacity: str
    attempts: str
    status_label: str


def to_manual_view_threshold_view(item: ManualViewThreshold) -> ManualViewThresholdView:
    return ManualViewThresholdView(
        code=item.code,
        name=item.name,
        cost=format(item.cost, ".2f"),
        batch_size=str(item.batch_size),
        summary=item.summary,
        partition=item.partition,
        capacity=str(item.capacity),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_manual_view_threshold_views(items: list[ManualViewThreshold]) -> list[ManualViewThresholdView]:
    views: list[ManualViewThresholdView] = []
    for item in items:
        views.append(to_manual_view_threshold_view(item))
    return views


def sum_manual_view_threshold_view(view: ManualViewThresholdView) -> float:
    parsed_cost = float(view.cost)
    parsed_batch_size = int(view.batch_size)
    parsed_capacity = int(view.capacity)
    return parsed_cost + float(parsed_batch_size) + float(parsed_capacity)


@dataclass
class ManualViewThresholdDesk:
    """Moves manual view thresholds through their life cycle and keeps a journal of what it did."""

    store: ManualViewThresholdStore
    validator: ManualViewThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ManualViewThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual view threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualViewThresholdStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual view threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualViewThresholdStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual view threshold {code} not found")
        result = self.engine.evaluate(item)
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


def new_manual_view_threshold_desk(
    store: ManualViewThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ManualViewThresholdDesk:
    return ManualViewThresholdDesk(
        store=store,
        validator=default_manual_view_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_view_threshold_engine(flags),
    )


def manual_view_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40902.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40902.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_view_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-view-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_view_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_view_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
