"""Join path batches: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class JoinPathBatchStatus(StrEnum):
    """Where a join path batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class JoinPathBatch:
    """One join path batch, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    bytes_scanned: int
    description: str
    approved: bool
    null_ratio: float
    status: JoinPathBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: JoinPathBatchStatus) -> bool:
        match self.status:
            case JoinPathBatchStatus.DRAFT:
                match next_:
                    case JoinPathBatchStatus.SUSPENDED | JoinPathBatchStatus.CLOSED:
                        return True
                return False
            case JoinPathBatchStatus.PENDING:
                return next_ == JoinPathBatchStatus.ACTIVE or next_ == JoinPathBatchStatus.SUSPENDED
            case JoinPathBatchStatus.ACTIVE:
                match next_:
                    case JoinPathBatchStatus.CLOSED:
                        return True
                return False
            case JoinPathBatchStatus.SUSPENDED:
                match next_:
                    case JoinPathBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'join path batch'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.created_at) - float(self.bytes_scanned), 2)

    def copy(self) -> JoinPathBatch:
        return JoinPathBatch(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            approved=self.approved,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_batch(code: str, label: str) -> JoinPathBatch:
    """Starts a join path batch in status draft."""
    return JoinPathBatch(
        code=code,
        label=label,
        created_at=0,
        bytes_scanned=0,
        description="",
        approved=False,
        null_ratio=0.0,
        status=JoinPathBatchStatus.DRAFT,
    )


class JoinPathBatchRule(Protocol):
    """A rule a join path batch must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathBatch) -> list[str]: ...


@dataclass
class JoinPathBatchCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathBatch) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathBatchRequiredLabelRule:
    message: str

    def check(self, item: JoinPathBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathBatchApprovedGuardRule:
    limit: int

    def check(self, item: JoinPathBatch) -> list[str]:
        if item.approved and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class JoinPathBatchDescriptionLengthRule:
    max_length: int

    def check(self, item: JoinPathBatch) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathBatchValidator:
    """Runs every rule of a join path batch."""

    rules: list[JoinPathBatchRule]

    def validate(self, item: JoinPathBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_batch_validator() -> JoinPathBatchValidator:
    return JoinPathBatchValidator(
        rules=[JoinPathBatchCreatedAtRangeRule(min=64, max=3600), JoinPathBatchRequiredLabelRule(message="join path batch needs this field"), JoinPathBatchApprovedGuardRule(limit=16), JoinPathBatchDescriptionLengthRule(max_length=64)],
    )


class JoinPathBatchStore(Protocol):
    """Keeps join path batches by code."""

    def find(self, code: str) -> JoinPathBatch | None: ...

    def save(self, item: JoinPathBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathBatch]: ...


@dataclass
class MemoryJoinPathBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathBatch]
    order: list[str]

    def find(self, code: str) -> JoinPathBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathBatch) -> None:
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

    def list(self) -> list[JoinPathBatch]:
        out: list[JoinPathBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_batch_store() -> JoinPathBatchStore:
    return MemoryJoinPathBatchStore(items={}, order=[])


@dataclass
class CachedJoinPathBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathBatchStore
    entries: dict[str, JoinPathBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathBatch]:
        return self.inner.list()


def new_cached_join_path_batch_store(inner: MemoryJoinPathBatchStore, ttl: int, clock: Clock) -> JoinPathBatchStore:
    return CachedJoinPathBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathBatchQuery:
    """Selects join path batches. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathBatch]) -> list[JoinPathBatch]:
        matched: list[JoinPathBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_batches(store: JoinPathBatchStore, query: JoinPathBatchQuery) -> list[JoinPathBatch]:
    return query.apply(store.list())


class JoinPathBatchStep(Protocol):
    """One step of the join path batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathBatch, value: float) -> float: ...


@dataclass
class PercentJoinPathBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathBatchNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: JoinPathBatch, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedJoinPathBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumJoinPathBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapJoinPathBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredJoinPathBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class JoinPathBatchEngine:
    """Runs the join path batch steps in order and keeps a trace of each."""

    steps: list[JoinPathBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: JoinPathBatch) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_join_path_batch_engine(flags: Registry) -> JoinPathBatchEngine:
    return JoinPathBatchEngine(
        steps=[PercentJoinPathBatchAdjuster(percent=14.3), JoinPathBatchNullRatioOffsetAdjuster(weight=1.89), FlaggedJoinPathBatchAdjuster(flags=flags, flag="join-path-batch-global", percent=-4.7), MinimumJoinPathBatchAdjuster(minimum=19.6), CapJoinPathBatchAdjuster(cap=10735.0), TieredJoinPathBatchAdjuster(bounds=[1880.0, 4531.0], rates=[1.09, 1.05])],
        trace=[],
        floor=4.1,
        ceiling=58711.6,
    )


@dataclass
class JoinPathBatchView:
    """How screens and exports show a join path batch."""

    code: str
    label_text: str
    created_at: str
    bytes_scanned_text: str
    description: str
    approved_text: str
    null_ratio: str
    status_label: str


def to_join_path_batch_view(item: JoinPathBatch) -> JoinPathBatchView:
    return JoinPathBatchView(
        code=truncate(item.code, 40),
        label_text=item.label,
        created_at=str(item.created_at),
        bytes_scanned_text=str(item.bytes_scanned),
        description=item.description,
        approved_text=f"{item.approved}",
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_batch_views(items: list[JoinPathBatch]) -> list[JoinPathBatchView]:
    views: list[JoinPathBatchView] = []
    for item in items:
        views.append(to_join_path_batch_view(item))
    return views


def sum_join_path_batch_view(view: JoinPathBatchView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_created_at) + float(parsed_bytes_scanned) + parsed_null_ratio


@dataclass
class JoinPathBatchReport:
    """Totals of join path batches by label."""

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


def build_join_path_batch_report(title: str, items: list[JoinPathBatch], clock: Clock) -> JoinPathBatchReport:
    groups: dict[str, list[JoinPathBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[JoinPathBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return JoinPathBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class JoinPathBatchService:
    """Moves join path batches through their life cycle and keeps a journal of what it did."""

    store: JoinPathBatchStore
    validator: JoinPathBatchValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path batch {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_join_path_batch_service(store: JoinPathBatchStore, clock: Clock, flags: Registry) -> JoinPathBatchService:
    return JoinPathBatchService(
        store=store,
        validator=default_join_path_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_batch_engine(flags),
    )


def join_path_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_join_path_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
