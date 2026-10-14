"""Default classification slots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultClassificationSlotStatus(StrEnum):
    """Where a default classification slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultClassificationSlot:
    """The record of a default classification slot and its current status."""

    code: str
    label: str
    maximum: float
    approved: bool
    row_count: int
    created_at: int
    accuracy: float
    ends_at: int
    column: str
    revision: int
    phone: str
    status: DefaultClassificationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationSlotStatus) -> bool:
        match self.status:
            case DefaultClassificationSlotStatus.PLANNED:
                return next_ == DefaultClassificationSlotStatus.IN_PROGRESS or next_ == DefaultClassificationSlotStatus.COMPLETED
            case DefaultClassificationSlotStatus.SCHEDULED:
                return next_ == DefaultClassificationSlotStatus.IN_PROGRESS or next_ == DefaultClassificationSlotStatus.CANCELLED
            case DefaultClassificationSlotStatus.IN_PROGRESS:
                match next_:
                    case DefaultClassificationSlotStatus.CANCELLED:
                        return True
                return False
            case DefaultClassificationSlotStatus.COMPLETED:
                match next_:
                    case DefaultClassificationSlotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultClassificationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.created_at) * self.maximum, 2)

    def copy(self) -> DefaultClassificationSlot:
        return DefaultClassificationSlot(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            approved=self.approved,
            row_count=self.row_count,
            created_at=self.created_at,
            accuracy=self.accuracy,
            ends_at=self.ends_at,
            column=self.column,
            revision=self.revision,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_classification_slot(code: str, label: str) -> DefaultClassificationSlot:
    """Starts a default classification slot in status planned."""
    return DefaultClassificationSlot(
        code=code,
        label=label,
        maximum=0.0,
        approved=False,
        row_count=0,
        created_at=0,
        accuracy=0.0,
        ends_at=0,
        column="",
        revision=0,
        phone="",
        status=DefaultClassificationSlotStatus.PLANNED,
    )


class DefaultClassificationSlotRule(Protocol):
    """A rule a default classification slot must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationSlot) -> list[str]: ...


@dataclass
class DefaultClassificationSlotRequiredLabelRule:
    message: str

    def check(self, item: DefaultClassificationSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationSlotMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultClassificationSlot) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultClassificationSlotRequiredColumnRule:
    message: str

    def check(self, item: DefaultClassificationSlot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationSlotLabelLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationSlotValidator:
    """Runs every rule of a default classification slot."""

    rules: list[DefaultClassificationSlotRule]

    def validate(self, item: DefaultClassificationSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultClassificationSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_slot_validator() -> DefaultClassificationSlotValidator:
    return DefaultClassificationSlotValidator(
        rules=[DefaultClassificationSlotRequiredLabelRule(message="default classification slot needs an entry"), DefaultClassificationSlotMaximumRangeRule(min=3.7, max=1926.3), DefaultClassificationSlotRequiredColumnRule(message="default classification slot needs a value"), DefaultClassificationSlotLabelLengthRule(max_length=3600)],
    )


class DefaultClassificationSlotStore(Protocol):
    """Keeps default classification slots by code."""

    def find(self, code: str) -> DefaultClassificationSlot | None: ...

    def save(self, item: DefaultClassificationSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultClassificationSlot]: ...


@dataclass
class MemoryDefaultClassificationSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultClassificationSlot]
    order: list[str]

    def find(self, code: str) -> DefaultClassificationSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultClassificationSlot) -> None:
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

    def list(self) -> list[DefaultClassificationSlot]:
        out: list[DefaultClassificationSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_classification_slot_store() -> DefaultClassificationSlotStore:
    return MemoryDefaultClassificationSlotStore(items={}, order=[])


@dataclass
class CachedDefaultClassificationSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultClassificationSlotStore
    entries: dict[str, DefaultClassificationSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultClassificationSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultClassificationSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultClassificationSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultClassificationSlot]:
        return self.inner.list()


def new_cached_default_classification_slot_store(
    inner: MemoryDefaultClassificationSlotStore,
    ttl: int,
    clock: Clock,
) -> DefaultClassificationSlotStore:
    return CachedDefaultClassificationSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultClassificationSlotQuery:
    """Selects default classification slots. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultClassificationSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultClassificationSlot]) -> list[DefaultClassificationSlot]:
        matched: list[DefaultClassificationSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_classification_slots(
    store: DefaultClassificationSlotStore,
    query: DefaultClassificationSlotQuery,
) -> list[DefaultClassificationSlot]:
    return query.apply(store.list())


class DefaultClassificationSlotStep(Protocol):
    """One step of the default classification slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultClassificationSlot, value: float) -> float: ...


@dataclass
class CapDefaultClassificationSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultClassificationSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultClassificationSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultClassificationSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultClassificationSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultClassificationSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultClassificationSlotRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: DefaultClassificationSlot, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedDefaultClassificationSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultClassificationSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultClassificationSlotEngine:
    """Runs the default classification slot steps in order and keeps a trace of each."""

    steps: list[DefaultClassificationSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultClassificationSlot) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[DefaultClassificationSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_classification_slot_engine(flags: Registry) -> DefaultClassificationSlotEngine:
    return DefaultClassificationSlotEngine(
        steps=[CapDefaultClassificationSlotAdjuster(cap=29261.0), RoundingDefaultClassificationSlotAdjuster(step=0.5), MinimumDefaultClassificationSlotAdjuster(minimum=35.4), DefaultClassificationSlotRevisionOffsetAdjuster(weight=0.4), FlaggedDefaultClassificationSlotAdjuster(flags=flags, flag="default-classification-slot-weighted", percent=9.2)],
        trace=[],
        floor=0.7,
        ceiling=70399.3,
    )


@dataclass
class DefaultClassificationSlotView:
    """How screens and exports show a default classification slot."""

    code: str
    label: str
    maximum: str
    approved: str
    row_count: str
    created_at: str
    accuracy: str
    ends_at: str
    column: str
    revision: str
    phone: str
    status_label: str


def to_default_classification_slot_view(item: DefaultClassificationSlot) -> DefaultClassificationSlotView:
    return DefaultClassificationSlotView(
        code=truncate(item.code, 40),
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        approved=f"{item.approved}",
        row_count=str(item.row_count),
        created_at=str(item.created_at),
        accuracy=format(item.accuracy, ".2f"),
        ends_at=str(item.ends_at),
        column=truncate(item.column, 40),
        revision=str(item.revision),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_default_classification_slot_views(
    items: list[DefaultClassificationSlot],
) -> list[DefaultClassificationSlotView]:
    views: list[DefaultClassificationSlotView] = []
    for item in items:
        views.append(to_default_classification_slot_view(item))
    return views


def sum_default_classification_slot_view(view: DefaultClassificationSlotView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_row_count = int(view.row_count)
    parsed_created_at = int(view.created_at)
    return parsed_maximum + float(parsed_row_count) + float(parsed_created_at)


@dataclass
class DefaultClassificationSlotReport:
    """Totals of default classification slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_classification_slot_report(
    title: str,
    items: list[DefaultClassificationSlot],
    clock: Clock,
) -> DefaultClassificationSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultClassificationSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultClassificationSlotCoordinator:
    """Moves default classification slots through their life cycle and keeps a journal of what it did."""

    store: DefaultClassificationSlotStore
    validator: DefaultClassificationSlotValidator
    clock: Clock
    journal: list[str]
    engine: DefaultClassificationSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultClassificationSlotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultClassificationSlotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_default_classification_slot_coordinator(
    store: DefaultClassificationSlotStore,
    clock: Clock,
    flags: Registry,
) -> DefaultClassificationSlotCoordinator:
    return DefaultClassificationSlotCoordinator(
        store=store,
        validator=default_default_classification_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_default_classification_slot_engine(flags),
    )


def probe_default_classification_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-classification-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_classification_slot(score: float) -> str:
    """Names the band a default classification slot score falls in."""
    if score < 11.2:
        return "medium"
    if score < 67.2:
        return "low"
    return "watch"
