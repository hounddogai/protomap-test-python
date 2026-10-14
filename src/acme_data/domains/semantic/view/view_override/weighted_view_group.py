"""Weighted view groups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedViewGroupStatus(StrEnum):
    """Where a weighted view group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedViewGroup:
    """A weighted view group. Its code is unique within a tenant."""

    code: str
    title: str
    revision: int
    visible: bool
    accuracy: float
    status: WeightedViewGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewGroupStatus) -> bool:
        match self.status:
            case WeightedViewGroupStatus.NEW:
                match next_:
                    case WeightedViewGroupStatus.DONE:
                        return True
                return False
            case WeightedViewGroupStatus.QUEUED:
                return next_ == WeightedViewGroupStatus.DONE or next_ == WeightedViewGroupStatus.FAILED
            case WeightedViewGroupStatus.RUNNING:
                return next_ == WeightedViewGroupStatus.DONE or next_ == WeightedViewGroupStatus.FAILED
            case WeightedViewGroupStatus.DONE:
                return next_ == WeightedViewGroupStatus.FAILED
        return False

    def move_to(self, next_: WeightedViewGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'weighted view group'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.revision) * self.accuracy, 2)

    def copy(self) -> WeightedViewGroup:
        return WeightedViewGroup(
            code=self.code,
            title=self.title,
            revision=self.revision,
            visible=self.visible,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_view_group(code: str, title: str) -> WeightedViewGroup:
    """Starts a weighted view group in status new."""
    return WeightedViewGroup(
        code=code,
        title=title,
        revision=0,
        visible=False,
        accuracy=0.0,
        status=WeightedViewGroupStatus.NEW,
    )


class WeightedViewGroupRule(Protocol):
    """A rule a weighted view group must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewGroup) -> list[str]: ...


@dataclass
class WeightedViewGroupCodeLengthRule:
    max_length: int

    def check(self, item: WeightedViewGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewGroupTitleLengthRule:
    max_length: int

    def check(self, item: WeightedViewGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewGroupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedViewGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class WeightedViewGroupValidator:
    """Runs every rule of a weighted view group."""

    rules: list[WeightedViewGroupRule]

    def validate(self, item: WeightedViewGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedViewGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_group_validator() -> WeightedViewGroupValidator:
    return WeightedViewGroupValidator(
        rules=[WeightedViewGroupCodeLengthRule(max_length=120), WeightedViewGroupTitleLengthRule(max_length=255), WeightedViewGroupAllowedTitleRule(allowed=[])],
    )


class WeightedViewGroupStore(Protocol):
    """Keeps weighted view groups by code."""

    def find(self, code: str) -> WeightedViewGroup | None: ...

    def save(self, item: WeightedViewGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedViewGroup]: ...


@dataclass
class MemoryWeightedViewGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedViewGroup]
    order: list[str]

    def find(self, code: str) -> WeightedViewGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedViewGroup) -> None:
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

    def list(self) -> list[WeightedViewGroup]:
        out: list[WeightedViewGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_view_group_store() -> WeightedViewGroupStore:
    return MemoryWeightedViewGroupStore(items={}, order=[])


@dataclass
class CachedWeightedViewGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedViewGroupStore
    entries: dict[str, WeightedViewGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedViewGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedViewGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedViewGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedViewGroup]:
        return self.inner.list()


def new_cached_weighted_view_group_store(
    inner: MemoryWeightedViewGroupStore,
    ttl: int,
    clock: Clock,
) -> WeightedViewGroupStore:
    return CachedWeightedViewGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class WeightedViewGroupQuery:
    """Selects weighted view groups. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedViewGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedViewGroup]) -> list[WeightedViewGroup]:
        matched: list[WeightedViewGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_view_groups(
    store: WeightedViewGroupStore,
    query: WeightedViewGroupQuery,
) -> list[WeightedViewGroup]:
    return query.apply(store.list())


class WeightedViewGroupModifier(Protocol):
    """One step of the weighted view group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewGroup, value: float) -> float: ...


@dataclass
class TieredWeightedViewGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedViewGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWeightedViewGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedViewGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedViewGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedViewGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedViewGroupEngine:
    """Runs the weighted view group steps in order and keeps a trace of each."""

    steps: list[WeightedViewGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedViewGroup) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[WeightedViewGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_view_group_engine(flags: Registry) -> WeightedViewGroupEngine:
    return WeightedViewGroupEngine(
        steps=[TieredWeightedViewGroupAdjuster(bounds=[843.0, 878.0, 6971.0, 9162.0], rates=[1.15, 1.04, 1.19, 0.84]), PercentWeightedViewGroupAdjuster(percent=23.4), FlaggedWeightedViewGroupAdjuster(flags=flags, flag="weighted-view-group-scheduled", percent=8.5)],
        trace=[],
        floor=3.1,
        ceiling=8142.2,
    )


@dataclass
class WeightedViewGroupManager:
    """Moves weighted view groups through their life cycle and keeps a journal of what it did."""

    store: WeightedViewGroupStore
    validator: WeightedViewGroupValidator
    clock: Clock
    journal: list[str]
    engine: WeightedViewGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view group {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedViewGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedViewGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_weighted_view_group_manager(
    store: WeightedViewGroupStore,
    clock: Clock,
    flags: Registry,
) -> WeightedViewGroupManager:
    return WeightedViewGroupManager(
        store=store,
        validator=default_weighted_view_group_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_view_group_engine(flags),
    )


def probe_weighted_view_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-view-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_view_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_weighted_view_group(score: float) -> str:
    """Names the band a weighted view group score falls in."""
    if score < 23.0:
        return "low"
    if score < 71.4:
        return "critical"
    if score < 89.3:
        return "medium"
    return "high"


def normalize_weighted_view_group_code(code: str) -> str:
    """Puts a weighted view group code in its canonical WVG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WVG-"):
        return clean
    return f"WVG-{clean.replace(' ', '-')}"
