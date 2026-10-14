"""Notebook batches: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookBatchStatus(StrEnum):
    """Where a notebook batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class NotebookBatch:
    """A notebook batch. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    row_count: int
    updated_at: int
    sequence: int
    status: NotebookBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: NotebookBatchStatus) -> bool:
        match self.status:
            case NotebookBatchStatus.NEW:
                match next_:
                    case NotebookBatchStatus.DONE | NotebookBatchStatus.FAILED:
                        return True
                return False
            case NotebookBatchStatus.QUEUED:
                return next_ == NotebookBatchStatus.DONE or next_ == NotebookBatchStatus.FAILED
            case NotebookBatchStatus.RUNNING:
                match next_:
                    case NotebookBatchStatus.FAILED:
                        return True
                return False
            case NotebookBatchStatus.DONE:
                return next_ == NotebookBatchStatus.FAILED
        return False

    def move_to(self, next_: NotebookBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'notebook batch'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.row_count) * float(self.updated_at), 2)

    def copy(self) -> NotebookBatch:
        return NotebookBatch(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            row_count=self.row_count,
            updated_at=self.updated_at,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_batch(code: str, title: str) -> NotebookBatch:
    """Starts a notebook batch in status new."""
    return NotebookBatch(
        code=code,
        title=title,
        model_id="",
        row_count=0,
        updated_at=0,
        sequence=0,
        status=NotebookBatchStatus.NEW,
    )


class NotebookBatchRule(Protocol):
    """A rule a notebook batch must pass. Check returns its problems, or none."""

    def check(self, item: NotebookBatch) -> list[str]: ...


@dataclass
class NotebookBatchRequiredCodeRule:
    message: str

    def check(self, item: NotebookBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBatchAllowedTitleRule:
    allowed: list[str]

    def check(self, item: NotebookBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class NotebookBatchModelIdLengthRule:
    max_length: int

    def check(self, item: NotebookBatch) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookBatchRequiredModelIdRule:
    message: str

    def check(self, item: NotebookBatch) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBatchRequiredTitleRule:
    message: str

    def check(self, item: NotebookBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookBatchCodePrefixRule:
    prefix: str

    def check(self, item: NotebookBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookBatchValidator:
    """Runs every rule of a notebook batch."""

    rules: list[NotebookBatchRule]

    def validate(self, item: NotebookBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_batch_validator() -> NotebookBatchValidator:
    return NotebookBatchValidator(
        rules=[NotebookBatchRequiredCodeRule(message="notebook batch needs an entry"), NotebookBatchAllowedTitleRule(allowed=["legacy"]), NotebookBatchModelIdLengthRule(max_length=32), NotebookBatchRequiredModelIdRule(message="notebook batch needs a value"), NotebookBatchRequiredTitleRule(message="notebook batch needs this field"), NotebookBatchCodePrefixRule(prefix="ACM")],
    )


class NotebookBatchStore(Protocol):
    """Keeps notebook batches by code."""

    def find(self, code: str) -> NotebookBatch | None: ...

    def save(self, item: NotebookBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookBatch]: ...


@dataclass
class MemoryNotebookBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookBatch]
    order: list[str]

    def find(self, code: str) -> NotebookBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookBatch) -> None:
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

    def list(self) -> list[NotebookBatch]:
        out: list[NotebookBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_batch_store() -> NotebookBatchStore:
    return MemoryNotebookBatchStore(items={}, order=[])


@dataclass
class CachedNotebookBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookBatchStore
    entries: dict[str, NotebookBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookBatch]:
        return self.inner.list()


def new_cached_notebook_batch_store(inner: MemoryNotebookBatchStore, ttl: int, clock: Clock) -> NotebookBatchStore:
    return CachedNotebookBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookBatchQuery:
    """Selects notebook batches. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookBatch]) -> list[NotebookBatch]:
        matched: list[NotebookBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_batches(store: NotebookBatchStore, query: NotebookBatchQuery) -> list[NotebookBatch]:
    return query.apply(store.list())


class NotebookBatchFactor(Protocol):
    """One step of the notebook batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookBatch, value: float) -> float: ...


@dataclass
class NotebookBatchRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: NotebookBatch, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class FlaggedNotebookBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentNotebookBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookBatchEngine:
    """Runs the notebook batch steps in order and keeps a trace of each."""

    steps: list[NotebookBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: NotebookBatch) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_notebook_batch_engine(flags: Registry) -> NotebookBatchEngine:
    return NotebookBatchEngine(
        steps=[NotebookBatchRowCountOffsetAdjuster(weight=1.87), FlaggedNotebookBatchAdjuster(flags=flags, flag="notebook-batch-adaptive", percent=4.4), TieredNotebookBatchAdjuster(bounds=[1935.0, 3637.0, 5896.0], rates=[1.14, 1.06, 1.17]), PercentNotebookBatchAdjuster(percent=18.7)],
        trace=[],
        floor=2.0,
        ceiling=80407.4,
    )


@dataclass
class NotebookBatchView:
    """How screens and exports show a notebook batch."""

    code: str
    title: str
    model_id: str
    row_count: str
    updated_at: str
    sequence: str
    status_label: str


def to_notebook_batch_view(item: NotebookBatch) -> NotebookBatchView:
    return NotebookBatchView(
        code=truncate(item.code, 80),
        title=item.title,
        model_id=item.model_id,
        row_count=str(item.row_count),
        updated_at=str(item.updated_at),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_batch_views(items: list[NotebookBatch]) -> list[NotebookBatchView]:
    views: list[NotebookBatchView] = []
    for item in items:
        views.append(to_notebook_batch_view(item))
    return views


def sum_notebook_batch_view(view: NotebookBatchView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_updated_at = int(view.updated_at)
    parsed_sequence = int(view.sequence)
    return float(parsed_row_count) + float(parsed_updated_at) + float(parsed_sequence)


@dataclass
class NotebookBatchReport:
    """Totals of notebook batches by title."""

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


def build_notebook_batch_report(title: str, items: list[NotebookBatch], clock: Clock) -> NotebookBatchReport:
    groups: dict[str, list[NotebookBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return NotebookBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookBatchWorkflow:
    """Moves notebook batches through their life cycle and keeps a journal of what it did."""

    store: NotebookBatchStore
    validator: NotebookBatchValidator
    clock: Clock
    journal: list[str]
    engine: NotebookBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook batch {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_notebook_batch_workflow(store: NotebookBatchStore, clock: Clock, flags: Registry) -> NotebookBatchWorkflow:
    return NotebookBatchWorkflow(
        store=store,
        validator=default_notebook_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_batch_engine(flags),
    )


def notebook_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84344.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84344.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_notebook_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_notebook_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
