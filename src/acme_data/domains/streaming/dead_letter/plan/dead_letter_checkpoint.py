"""Dead letter checkpoints: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterCheckpointStatus(StrEnum):
    """Where a dead letter checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterCheckpoint:
    """The record of a dead letter checkpoint and its current status."""

    code: str
    title: str
    currency: str
    feature_name: str
    checksum: str
    limit: int
    status: DeadLetterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterCheckpointStatus) -> bool:
        match self.status:
            case DeadLetterCheckpointStatus.PLANNED:
                return next_ == DeadLetterCheckpointStatus.IN_PROGRESS
            case DeadLetterCheckpointStatus.SCHEDULED:
                match next_:
                    case DeadLetterCheckpointStatus.IN_PROGRESS:
                        return True
                return False
            case DeadLetterCheckpointStatus.IN_PROGRESS:
                match next_:
                    case DeadLetterCheckpointStatus.CANCELLED:
                        return True
                return False
            case DeadLetterCheckpointStatus.COMPLETED:
                return next_ == DeadLetterCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: DeadLetterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> DeadLetterCheckpoint:
        return DeadLetterCheckpoint(
            code=self.code,
            title=self.title,
            currency=self.currency,
            feature_name=self.feature_name,
            checksum=self.checksum,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_checkpoint(code: str, title: str) -> DeadLetterCheckpoint:
    """Starts a dead letter checkpoint in status planned."""
    return DeadLetterCheckpoint(
        code=code,
        title=title,
        currency="",
        feature_name="",
        checksum="",
        limit=0,
        status=DeadLetterCheckpointStatus.PLANNED,
    )


class DeadLetterCheckpointRule(Protocol):
    """A rule a dead letter checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterCheckpoint) -> list[str]: ...


@dataclass
class DeadLetterCheckpointRequiredTitleRule:
    message: str

    def check(self, item: DeadLetterCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterCheckpointCurrencyLengthRule:
    max_length: int

    def check(self, item: DeadLetterCheckpoint) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterCheckpointValidator:
    """Runs every rule of a dead letter checkpoint."""

    rules: list[DeadLetterCheckpointRule]

    def validate(self, item: DeadLetterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_checkpoint_validator() -> DeadLetterCheckpointValidator:
    return DeadLetterCheckpointValidator(
        rules=[DeadLetterCheckpointRequiredTitleRule(message="dead letter checkpoint needs this field"), DeadLetterCheckpointCodeLengthRule(max_length=255), DeadLetterCheckpointCurrencyLengthRule(max_length=32)],
    )


class DeadLetterCheckpointStore(Protocol):
    """Keeps dead letter checkpoints by code."""

    def find(self, code: str) -> DeadLetterCheckpoint | None: ...

    def save(self, item: DeadLetterCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterCheckpoint]: ...


@dataclass
class MemoryDeadLetterCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterCheckpoint]
    order: list[str]

    def find(self, code: str) -> DeadLetterCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterCheckpoint) -> None:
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

    def list(self) -> list[DeadLetterCheckpoint]:
        out: list[DeadLetterCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_checkpoint_store() -> DeadLetterCheckpointStore:
    return MemoryDeadLetterCheckpointStore(items={}, order=[])


@dataclass
class CachedDeadLetterCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterCheckpointStore
    entries: dict[str, DeadLetterCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterCheckpoint]:
        return self.inner.list()


def new_cached_dead_letter_checkpoint_store(
    inner: MemoryDeadLetterCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterCheckpointStore:
    return CachedDeadLetterCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterCheckpointQuery:
    """Selects dead letter checkpoints. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterCheckpoint]) -> list[DeadLetterCheckpoint]:
        matched: list[DeadLetterCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_checkpoints(
    store: DeadLetterCheckpointStore,
    query: DeadLetterCheckpointQuery,
) -> list[DeadLetterCheckpoint]:
    return query.apply(store.list())


class DeadLetterCheckpointFactor(Protocol):
    """One step of the dead letter checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterCheckpoint, value: float) -> float: ...


@dataclass
class MinimumDeadLetterCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDeadLetterCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDeadLetterCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeadLetterCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeadLetterCheckpointEngine:
    """Runs the dead letter checkpoint steps in order and keeps a trace of each."""

    steps: list[DeadLetterCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeadLetterCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dead_letter_checkpoint_engine(flags: Registry) -> DeadLetterCheckpointEngine:
    return DeadLetterCheckpointEngine(
        steps=[MinimumDeadLetterCheckpointAdjuster(minimum=14.6), FlaggedDeadLetterCheckpointAdjuster(flags=flags, flag="dead-letter-checkpoint-batched", percent=3.8), PercentDeadLetterCheckpointAdjuster(percent=-6.9), CapDeadLetterCheckpointAdjuster(cap=24474.0)],
        trace=[],
        floor=1.4,
        ceiling=3646.8,
    )


@dataclass
class DeadLetterCheckpointView:
    """How screens and exports show a dead letter checkpoint."""

    code_text: str
    title: str
    currency_text: str
    feature_name: str
    checksum_text: str
    limit: str
    status_label: str


def to_dead_letter_checkpoint_view(item: DeadLetterCheckpoint) -> DeadLetterCheckpointView:
    return DeadLetterCheckpointView(
        code_text=item.code,
        title=item.title,
        currency_text=item.currency,
        feature_name=truncate(item.feature_name, 64),
        checksum_text=item.checksum,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_checkpoint_views(items: list[DeadLetterCheckpoint]) -> list[DeadLetterCheckpointView]:
    views: list[DeadLetterCheckpointView] = []
    for item in items:
        views.append(to_dead_letter_checkpoint_view(item))
    return views


def sum_dead_letter_checkpoint_view(view: DeadLetterCheckpointView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class DeadLetterCheckpointReport:
    """Totals of dead letter checkpoints by title."""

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


def build_dead_letter_checkpoint_report(
    title: str,
    items: list[DeadLetterCheckpoint],
    clock: Clock,
) -> DeadLetterCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_dead_letter_checkpoint(score: float) -> str:
    """Names the band a dead letter checkpoint score falls in."""
    if score < 6.0:
        return "ok"
    if score < 90.0:
        return "watch"
    return "elevated"


def merge_dead_letter_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_dead_letter_checkpoint_code(code: str) -> str:
    """Puts a dead letter checkpoint code in its canonical DLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLC-"):
        return clean
    return f"DLC-{clean.replace(' ', '-')}"
