"""Backfill checkpoints: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BackfillCheckpointStatus(StrEnum):
    """Where a backfill checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillCheckpoint:
    """One backfill checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    window_days: int
    dataset_id: str
    row_count: int
    pinned: bool
    priority: int
    external_ref: str
    discount: float
    name: str
    expires_at: int
    status: BackfillCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillCheckpointStatus) -> bool:
        match self.status:
            case BackfillCheckpointStatus.CREATED:
                return next_ == BackfillCheckpointStatus.RETIRED
            case BackfillCheckpointStatus.VALIDATED:
                match next_:
                    case BackfillCheckpointStatus.PUBLISHED:
                        return True
                return False
            case BackfillCheckpointStatus.PUBLISHED:
                match next_:
                    case BackfillCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'backfill checkpoint'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) + float(self.expires_at), 2)

    def copy(self) -> BackfillCheckpoint:
        return BackfillCheckpoint(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            pinned=self.pinned,
            priority=self.priority,
            external_ref=self.external_ref,
            discount=self.discount,
            name=self.name,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_backfill_checkpoint(code: str, label: str) -> BackfillCheckpoint:
    """Starts a backfill checkpoint in status created."""
    return BackfillCheckpoint(
        code=code,
        label=label,
        window_days=0,
        dataset_id="",
        row_count=0,
        pinned=False,
        priority=0,
        external_ref="",
        discount=0.0,
        name="",
        expires_at=0,
        status=BackfillCheckpointStatus.CREATED,
    )


class BackfillCheckpointRule(Protocol):
    """A rule a backfill checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: BackfillCheckpoint) -> list[str]: ...


@dataclass
class BackfillCheckpointExternalRefLengthRule:
    max_length: int

    def check(self, item: BackfillCheckpoint) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: BackfillCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillCheckpointRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BackfillCheckpoint) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class BackfillCheckpointValidator:
    """Runs every rule of a backfill checkpoint."""

    rules: list[BackfillCheckpointRule]

    def validate(self, item: BackfillCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_checkpoint_validator() -> BackfillCheckpointValidator:
    return BackfillCheckpointValidator(
        rules=[BackfillCheckpointExternalRefLengthRule(max_length=1000), BackfillCheckpointCodeLengthRule(max_length=86400), BackfillCheckpointRowCountRangeRule(min=1000, max=86400)],
    )


class BackfillCheckpointStore(Protocol):
    """Keeps backfill checkpoints by code."""

    def find(self, code: str) -> BackfillCheckpoint | None: ...

    def save(self, item: BackfillCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillCheckpoint]: ...


@dataclass
class MemoryBackfillCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillCheckpoint]
    order: list[str]

    def find(self, code: str) -> BackfillCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillCheckpoint) -> None:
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

    def list(self) -> list[BackfillCheckpoint]:
        out: list[BackfillCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_checkpoint_store() -> BackfillCheckpointStore:
    return MemoryBackfillCheckpointStore(items={}, order=[])


@dataclass
class CachedBackfillCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillCheckpointStore
    entries: dict[str, BackfillCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillCheckpoint]:
        return self.inner.list()


def new_cached_backfill_checkpoint_store(
    inner: MemoryBackfillCheckpointStore,
    ttl: int,
    clock: Clock,
) -> BackfillCheckpointStore:
    return CachedBackfillCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BackfillCheckpointQuery:
    """Selects backfill checkpoints. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillCheckpoint]) -> list[BackfillCheckpoint]:
        matched: list[BackfillCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_checkpoints(
    store: BackfillCheckpointStore,
    query: BackfillCheckpointQuery,
) -> list[BackfillCheckpoint]:
    return query.apply(store.list())


class BackfillCheckpointModifier(Protocol):
    """One step of the backfill checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedBackfillCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBackfillCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBackfillCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBackfillCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillCheckpointEngine:
    """Runs the backfill checkpoint steps in order and keeps a trace of each."""

    steps: list[BackfillCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BackfillCheckpoint) -> float:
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

    def evaluate_all(self, items: list[BackfillCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_backfill_checkpoint_engine(flags: Registry) -> BackfillCheckpointEngine:
    return BackfillCheckpointEngine(
        steps=[FlaggedBackfillCheckpointAdjuster(flags=flags, flag="backfill-checkpoint-pending", percent=-9.7), TieredBackfillCheckpointAdjuster(bounds=[443.0, 6722.0, 7846.0], rates=[0.95, 0.99, 0.88]), RoundingBackfillCheckpointAdjuster(step=0.25), PercentBackfillCheckpointAdjuster(percent=-6.3)],
        trace=[],
        floor=2.9,
        ceiling=65902.9,
    )


@dataclass
class BackfillCheckpointView:
    """How screens and exports show a backfill checkpoint."""

    code: str
    label: str
    window_days: str
    dataset_id: str
    row_count_text: str
    pinned: str
    priority_text: str
    external_ref: str
    discount: str
    name_text: str
    expires_at: str
    status_label: str


def to_backfill_checkpoint_view(item: BackfillCheckpoint) -> BackfillCheckpointView:
    return BackfillCheckpointView(
        code=truncate(item.code, 80),
        label=item.label,
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        row_count_text=str(item.row_count),
        pinned=f"{item.pinned}",
        priority_text=str(item.priority),
        external_ref=item.external_ref,
        discount=format(item.discount, ".2f"),
        name_text=truncate(item.name, 80),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_checkpoint_views(items: list[BackfillCheckpoint]) -> list[BackfillCheckpointView]:
    views: list[BackfillCheckpointView] = []
    for item in items:
        views.append(to_backfill_checkpoint_view(item))
    return views


def sum_backfill_checkpoint_view(view: BackfillCheckpointView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_row_count = int(view.row_count_text)
    parsed_priority = int(view.priority_text)
    return float(parsed_window_days) + float(parsed_row_count) + float(parsed_priority)


@dataclass
class BackfillCheckpointDesk:
    """Moves backfill checkpoints through their life cycle and keeps a journal of what it did."""

    store: BackfillCheckpointStore
    validator: BackfillCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: BackfillCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillCheckpointStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillCheckpointStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill checkpoint {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_backfill_checkpoint_desk(
    store: BackfillCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> BackfillCheckpointDesk:
    return BackfillCheckpointDesk(
        store=store,
        validator=default_backfill_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_checkpoint_engine(flags),
    )


def backfill_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def backfill_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_backfill_checkpoint_code(code: str) -> str:
    """Puts a backfill checkpoint code in its canonical BC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BC-"):
        return clean
    return f"BC-{clean.replace(' ', '-')}"
