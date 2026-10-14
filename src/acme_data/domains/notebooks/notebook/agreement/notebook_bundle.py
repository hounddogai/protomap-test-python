"""Notebook bundles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class NotebookBundleStatus(StrEnum):
    """Where a notebook bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class NotebookBundle:
    """A notebook bundle. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    floor_value: float
    priority: int
    partition: str
    attempts: int
    external_ref: str
    checksum: str
    status: NotebookBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: NotebookBundleStatus) -> bool:
        match self.status:
            case NotebookBundleStatus.IDLE:
                return next_ == NotebookBundleStatus.DRAINING
            case NotebookBundleStatus.WARMING:
                match next_:
                    case NotebookBundleStatus.READY | NotebookBundleStatus.DRAINING:
                        return True
                return False
            case NotebookBundleStatus.READY:
                return next_ == NotebookBundleStatus.DRAINING or next_ == NotebookBundleStatus.STOPPED
            case NotebookBundleStatus.DRAINING:
                match next_:
                    case NotebookBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'notebook bundle'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.priority) + self.floor_value, 2)

    def copy(self) -> NotebookBundle:
        return NotebookBundle(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            floor_value=self.floor_value,
            priority=self.priority,
            partition=self.partition,
            attempts=self.attempts,
            external_ref=self.external_ref,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_bundle(code: str, name: str) -> NotebookBundle:
    """Starts a notebook bundle in status idle."""
    return NotebookBundle(
        code=code,
        name=name,
        updated_at=0,
        floor_value=0.0,
        priority=0,
        partition="",
        attempts=0,
        external_ref="",
        checksum="",
        status=NotebookBundleStatus.IDLE,
    )


class NotebookBundleRule(Protocol):
    """A rule a notebook bundle must pass. Check returns its problems, or none."""

    def check(self, item: NotebookBundle) -> list[str]: ...


@dataclass
class NotebookBundleRequiredExternalRefRule:
    message: str

    def check(self, item: NotebookBundle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBundleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookBundle) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookBundlePartitionLengthRule:
    max_length: int

    def check(self, item: NotebookBundle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookBundleRequiredCodeRule:
    message: str

    def check(self, item: NotebookBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBundleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: NotebookBundle) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class NotebookBundleValidator:
    """Runs every rule of a notebook bundle."""

    rules: list[NotebookBundleRule]

    def validate(self, item: NotebookBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_bundle_validator() -> NotebookBundleValidator:
    return NotebookBundleValidator(
        rules=[NotebookBundleRequiredExternalRefRule(message="notebook bundle needs a value"), NotebookBundleUpdatedAtRangeRule(min=64, max=80), NotebookBundlePartitionLengthRule(max_length=32), NotebookBundleRequiredCodeRule(message="notebook bundle needs an entry"), NotebookBundleFloorValueRangeRule(min=7.8, max=3540.1)],
    )


class NotebookBundleStore(Protocol):
    """Keeps notebook bundles by code."""

    def find(self, code: str) -> NotebookBundle | None: ...

    def save(self, item: NotebookBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookBundle]: ...


@dataclass
class MemoryNotebookBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookBundle]
    order: list[str]

    def find(self, code: str) -> NotebookBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookBundle) -> None:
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

    def list(self) -> list[NotebookBundle]:
        out: list[NotebookBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_bundle_store() -> NotebookBundleStore:
    return MemoryNotebookBundleStore(items={}, order=[])


@dataclass
class CachedNotebookBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookBundleStore
    entries: dict[str, NotebookBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookBundle]:
        return self.inner.list()


def new_cached_notebook_bundle_store(
    inner: MemoryNotebookBundleStore,
    ttl: int,
    clock: Clock,
) -> NotebookBundleStore:
    return CachedNotebookBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookBundleQuery:
    """Selects notebook bundles. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookBundle]) -> list[NotebookBundle]:
        matched: list[NotebookBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_bundles(store: NotebookBundleStore, query: NotebookBundleQuery) -> list[NotebookBundle]:
    return query.apply(store.list())


class NotebookBundleFactor(Protocol):
    """One step of the notebook bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookBundle, value: float) -> float: ...


@dataclass
class NotebookBundlePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: NotebookBundle, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumNotebookBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentNotebookBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingNotebookBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedNotebookBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameNotebookBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: NotebookBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class NotebookBundleEngine:
    """Runs the notebook bundle steps in order and keeps a trace of each."""

    steps: list[NotebookBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookBundle) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_bundle_engine(flags: Registry) -> NotebookBundleEngine:
    return NotebookBundleEngine(
        steps=[NotebookBundlePriorityOffsetAdjuster(weight=1.17), MinimumNotebookBundleAdjuster(minimum=31.0), PercentNotebookBundleAdjuster(percent=17.3), RoundingNotebookBundleAdjuster(step=0.1), FlaggedNotebookBundleAdjuster(flags=flags, flag="notebook-bundle-seasonal", percent=4.9), NameNotebookBundleAdjuster(factors={"online": 0.91, "west": 1.18, "central": 1.01})],
        trace=[],
        floor=1.1,
        ceiling=84194.9,
    )


@dataclass
class NotebookBundleView:
    """How screens and exports show a notebook bundle."""

    code_text: str
    name: str
    updated_at: str
    floor_value_text: str
    priority: str
    partition_text: str
    attempts: str
    external_ref: str
    checksum_text: str
    status_label: str


def to_notebook_bundle_view(item: NotebookBundle) -> NotebookBundleView:
    return NotebookBundleView(
        code_text=truncate(item.code, 120),
        name=truncate(item.name, 120),
        updated_at=str(item.updated_at),
        floor_value_text=format(item.floor_value, ".2f"),
        priority=str(item.priority),
        partition_text=truncate(item.partition, 64),
        attempts=str(item.attempts),
        external_ref=item.external_ref,
        checksum_text=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_notebook_bundle_views(items: list[NotebookBundle]) -> list[NotebookBundleView]:
    views: list[NotebookBundleView] = []
    for item in items:
        views.append(to_notebook_bundle_view(item))
    return views


def sum_notebook_bundle_view(view: NotebookBundleView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_floor_value = float(view.floor_value_text)
    parsed_priority = int(view.priority)
    return float(parsed_updated_at) + parsed_floor_value + float(parsed_priority)


@dataclass
class NotebookBundleManager:
    """Moves notebook bundles through their life cycle and keeps a journal of what it did."""

    store: NotebookBundleStore
    validator: NotebookBundleValidator
    clock: Clock
    journal: list[str]
    engine: NotebookBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookBundleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookBundleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook bundle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_bundle_manager(store: NotebookBundleStore, clock: Clock, flags: Registry) -> NotebookBundleManager:
    return NotebookBundleManager(
        store=store,
        validator=default_notebook_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_bundle_engine(flags),
    )


def classify_notebook_bundle(score: float) -> str:
    """Names the band a notebook bundle score falls in."""
    if score < 14.7:
        return "elevated"
    if score < 82.6:
        return "medium"
    if score < 92.4:
        return "watch"
    return "minimal"


def merge_notebook_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def notebook_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
