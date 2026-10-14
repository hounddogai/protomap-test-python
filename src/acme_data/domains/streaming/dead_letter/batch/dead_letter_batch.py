"""Dead letter batches: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterBatchStatus(StrEnum):
    """Where a dead letter batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterBatch:
    """One dead letter batch, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    ratio: float
    grace_days: int
    sample_rate: float
    status: DeadLetterBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterBatchStatus) -> bool:
        match self.status:
            case DeadLetterBatchStatus.PLANNED:
                return next_ == DeadLetterBatchStatus.COMPLETED or next_ == DeadLetterBatchStatus.CANCELLED
            case DeadLetterBatchStatus.SCHEDULED:
                match next_:
                    case DeadLetterBatchStatus.IN_PROGRESS | DeadLetterBatchStatus.COMPLETED:
                        return True
                return False
            case DeadLetterBatchStatus.IN_PROGRESS:
                match next_:
                    case DeadLetterBatchStatus.COMPLETED | DeadLetterBatchStatus.CANCELLED:
                        return True
                return False
            case DeadLetterBatchStatus.COMPLETED:
                match next_:
                    case DeadLetterBatchStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) + self.ratio, 2)

    def copy(self) -> DeadLetterBatch:
        return DeadLetterBatch(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            ratio=self.ratio,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dead_letter_batch(code: str, label: str) -> DeadLetterBatch:
    """Starts a dead letter batch in status planned."""
    return DeadLetterBatch(
        code=code,
        label=label,
        duration_minutes=0,
        ratio=0.0,
        grace_days=0,
        sample_rate=0.0,
        status=DeadLetterBatchStatus.PLANNED,
    )


class DeadLetterBatchRule(Protocol):
    """A rule a dead letter batch must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterBatch) -> list[str]: ...


@dataclass
class DeadLetterBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeadLetterBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class DeadLetterBatchRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterBatch) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterBatchLabelLengthRule:
    max_length: int

    def check(self, item: DeadLetterBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterBatchSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterBatch) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterBatchCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterBatchValidator:
    """Runs every rule of a dead letter batch."""

    rules: list[DeadLetterBatchRule]

    def validate(self, item: DeadLetterBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_batch_validator() -> DeadLetterBatchValidator:
    return DeadLetterBatchValidator(
        rules=[DeadLetterBatchAllowedCodeRule(allowed=["pending", "legacy", "strict"]), DeadLetterBatchRatioRangeRule(min=1.4, max=1967.7), DeadLetterBatchLabelLengthRule(max_length=86400), DeadLetterBatchSampleRateRangeRule(min=7.9, max=532.1), DeadLetterBatchCodePrefixRule(prefix="Q")],
    )


class DeadLetterBatchStore(Protocol):
    """Keeps dead letter batches by code."""

    def find(self, code: str) -> DeadLetterBatch | None: ...

    def save(self, item: DeadLetterBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterBatch]: ...


@dataclass
class MemoryDeadLetterBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterBatch]
    order: list[str]

    def find(self, code: str) -> DeadLetterBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterBatch) -> None:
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

    def list(self) -> list[DeadLetterBatch]:
        out: list[DeadLetterBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_batch_store() -> DeadLetterBatchStore:
    return MemoryDeadLetterBatchStore(items={}, order=[])


@dataclass
class CachedDeadLetterBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterBatchStore
    entries: dict[str, DeadLetterBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterBatch]:
        return self.inner.list()


def new_cached_dead_letter_batch_store(
    inner: MemoryDeadLetterBatchStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterBatchStore:
    return CachedDeadLetterBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterBatchQuery:
    """Selects dead letter batches. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterBatch]) -> list[DeadLetterBatch]:
        matched: list[DeadLetterBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_batches(store: DeadLetterBatchStore, query: DeadLetterBatchQuery) -> list[DeadLetterBatch]:
    return query.apply(store.list())


class DeadLetterBatchFactor(Protocol):
    """One step of the dead letter batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterBatch, value: float) -> float: ...


@dataclass
class TieredDeadLetterBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDeadLetterBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterBatchSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: DeadLetterBatch, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PercentDeadLetterBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterBatchEngine:
    """Runs the dead letter batch steps in order and keeps a trace of each."""

    steps: list[DeadLetterBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterBatch) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[DeadLetterBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_batch_engine(flags: Registry) -> DeadLetterBatchEngine:
    return DeadLetterBatchEngine(
        steps=[TieredDeadLetterBatchAdjuster(bounds=[149.0, 640.0, 3991.0, 7800.0], rates=[0.88, 1.15, 0.96, 1.01]), FlaggedDeadLetterBatchAdjuster(flags=flags, flag="dead-letter-batch-scheduled", percent=6.3), DeadLetterBatchSampleRateOffsetAdjuster(weight=0.87), PercentDeadLetterBatchAdjuster(percent=16.9)],
        trace=[],
        floor=2.9,
        ceiling=24602.6,
    )


@dataclass
class DeadLetterBatchView:
    """How screens and exports show a dead letter batch."""

    code: str
    label_text: str
    duration_minutes: str
    ratio: str
    grace_days_text: str
    sample_rate: str
    status_label: str


def to_dead_letter_batch_view(item: DeadLetterBatch) -> DeadLetterBatchView:
    return DeadLetterBatchView(
        code=truncate(item.code, 64),
        label_text=item.label,
        duration_minutes=str(item.duration_minutes),
        ratio=format(item.ratio, ".2f"),
        grace_days_text=str(item.grace_days),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_batch_views(items: list[DeadLetterBatch]) -> list[DeadLetterBatchView]:
    views: list[DeadLetterBatchView] = []
    for item in items:
        views.append(to_dead_letter_batch_view(item))
    return views


def sum_dead_letter_batch_view(view: DeadLetterBatchView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ratio = float(view.ratio)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_duration_minutes) + parsed_ratio + float(parsed_grace_days)


@dataclass
class DeadLetterBatchReport:
    """Totals of dead letter batches by label."""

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


def build_dead_letter_batch_report(title: str, items: list[DeadLetterBatch], clock: Clock) -> DeadLetterBatchReport:
    groups: dict[str, list[DeadLetterBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return DeadLetterBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterBatchCoordinator:
    """Moves dead letter batches through their life cycle and keeps a journal of what it did."""

    store: DeadLetterBatchStore
    validator: DeadLetterBatchValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterBatchStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterBatchStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter batch {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_dead_letter_batch_coordinator(
    store: DeadLetterBatchStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterBatchCoordinator:
    return DeadLetterBatchCoordinator(
        store=store,
        validator=default_dead_letter_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_batch_engine(flags),
    )


def classify_dead_letter_batch(score: float) -> str:
    """Names the band a dead letter batch score falls in."""
    if score < 50.8:
        return "watch"
    if score < 64.2:
        return "minimal"
    if score < 65.7:
        return "ok"
    return "elevated"


def dead_letter_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41378.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41378.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_dead_letter_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
