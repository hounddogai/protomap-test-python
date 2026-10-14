"""Default cursor batches: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultCursorBatchStatus(StrEnum):
    """Where a default cursor batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultCursorBatch:
    """One default cursor batch, with what the planners need to act on it."""

    code: str
    label: str
    sequence: int
    duration_minutes: int
    threshold: float
    status: DefaultCursorBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCursorBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultCursorBatchStatus) -> bool:
        match self.status:
            case DefaultCursorBatchStatus.PROPOSED:
                match next_:
                    case DefaultCursorBatchStatus.REJECTED:
                        return True
                return False
            case DefaultCursorBatchStatus.APPROVED:
                match next_:
                    case DefaultCursorBatchStatus.REJECTED:
                        return True
                return False
            case DefaultCursorBatchStatus.REJECTED:
                match next_:
                    case DefaultCursorBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCursorBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cursor batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.threshold * float(self.sequence), 2)

    def copy(self) -> DefaultCursorBatch:
        return DefaultCursorBatch(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            duration_minutes=self.duration_minutes,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_cursor_batch(code: str, label: str) -> DefaultCursorBatch:
    """Starts a default cursor batch in status proposed."""
    return DefaultCursorBatch(
        code=code,
        label=label,
        sequence=0,
        duration_minutes=0,
        threshold=0.0,
        status=DefaultCursorBatchStatus.PROPOSED,
    )


class DefaultCursorBatchRule(Protocol):
    """A rule a default cursor batch must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCursorBatch) -> list[str]: ...


@dataclass
class DefaultCursorBatchRequiredCodeRule:
    message: str

    def check(self, item: DefaultCursorBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCursorBatchThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DefaultCursorBatch) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCursorBatchSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCursorBatch) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCursorBatchCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCursorBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCursorBatchCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCursorBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCursorBatchDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCursorBatch) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class DefaultCursorBatchValidator:
    """Runs every rule of a default cursor batch."""

    rules: list[DefaultCursorBatchRule]

    def validate(self, item: DefaultCursorBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCursorBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCursorBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cursor_batch_validator() -> DefaultCursorBatchValidator:
    return DefaultCursorBatchValidator(
        rules=[DefaultCursorBatchRequiredCodeRule(message="default cursor batch needs a value"), DefaultCursorBatchThresholdRangeRule(min=5.6, max=258.0), DefaultCursorBatchSequenceRangeRule(min=120, max=1000), DefaultCursorBatchCodeLengthRule(max_length=64), DefaultCursorBatchCodePrefixRule(prefix="REF"), DefaultCursorBatchDurationMinutesRangeRule(min=16, max=3600)],
    )


class DefaultCursorBatchStore(Protocol):
    """Keeps default cursor batches by code."""

    def find(self, code: str) -> DefaultCursorBatch | None: ...

    def save(self, item: DefaultCursorBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCursorBatch]: ...


@dataclass
class MemoryDefaultCursorBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCursorBatch]
    order: list[str]

    def find(self, code: str) -> DefaultCursorBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCursorBatch) -> None:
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

    def list(self) -> list[DefaultCursorBatch]:
        out: list[DefaultCursorBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cursor_batch_store() -> DefaultCursorBatchStore:
    return MemoryDefaultCursorBatchStore(items={}, order=[])


@dataclass
class CachedDefaultCursorBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCursorBatchStore
    entries: dict[str, DefaultCursorBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCursorBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCursorBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCursorBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCursorBatch]:
        return self.inner.list()


def new_cached_default_cursor_batch_store(
    inner: MemoryDefaultCursorBatchStore,
    ttl: int,
    clock: Clock,
) -> DefaultCursorBatchStore:
    return CachedDefaultCursorBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCursorBatchQuery:
    """Selects default cursor batches. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCursorBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCursorBatch]) -> list[DefaultCursorBatch]:
        matched: list[DefaultCursorBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cursor_batches(
    store: DefaultCursorBatchStore,
    query: DefaultCursorBatchQuery,
) -> list[DefaultCursorBatch]:
    return query.apply(store.list())


class DefaultCursorBatchStep(Protocol):
    """One step of the default cursor batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCursorBatch, value: float) -> float: ...


@dataclass
class CapDefaultCursorBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCursorBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultCursorBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCursorBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultCursorBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCursorBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultCursorBatchEngine:
    """Runs the default cursor batch steps in order and keeps a trace of each."""

    steps: list[DefaultCursorBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultCursorBatch) -> float:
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

    def evaluate_all(self, items: list[DefaultCursorBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_cursor_batch_engine(flags: Registry) -> DefaultCursorBatchEngine:
    return DefaultCursorBatchEngine(
        steps=[CapDefaultCursorBatchAdjuster(cap=42902.0), FlaggedDefaultCursorBatchAdjuster(flags=flags, flag="default-cursor-batch-weighted", percent=3.2), RoundingDefaultCursorBatchAdjuster(step=0.1)],
        trace=[],
        floor=4.6,
        ceiling=94976.6,
    )


@dataclass
class DefaultCursorBatchReport:
    """Totals of default cursor batches by label."""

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


def build_default_cursor_batch_report(
    title: str,
    items: list[DefaultCursorBatch],
    clock: Clock,
) -> DefaultCursorBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultCursorBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultCursorBatchCoordinator:
    """Moves default cursor batches through their life cycle and keeps a journal of what it did."""

    store: DefaultCursorBatchStore
    validator: DefaultCursorBatchValidator
    clock: Clock
    journal: list[str]
    engine: DefaultCursorBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCursorBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCursorBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor batch {code} not found")
        result = self.engine.evaluate(item)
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


def new_default_cursor_batch_coordinator(
    store: DefaultCursorBatchStore,
    clock: Clock,
    flags: Registry,
) -> DefaultCursorBatchCoordinator:
    return DefaultCursorBatchCoordinator(
        store=store,
        validator=default_default_cursor_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_default_cursor_batch_engine(flags),
    )


def probe_default_cursor_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cursor-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def default_cursor_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def default_cursor_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_cursor_batch(score: float) -> str:
    """Names the band a default cursor batch score falls in."""
    if score < 15.1:
        return "minimal"
    if score < 33.5:
        return "watch"
    return "ok"
