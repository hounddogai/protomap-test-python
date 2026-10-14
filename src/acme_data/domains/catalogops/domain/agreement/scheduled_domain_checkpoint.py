"""Scheduled domain checkpoints: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDomainCheckpointStatus(StrEnum):
    """Where a scheduled domain checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledDomainCheckpoint:
    """The record of a scheduled domain checkpoint and its current status."""

    code: str
    label: str
    model_id: str
    sample_rate: float
    reviewer: str
    starts_at: int
    summary: str
    job_id: str
    batch_size: int
    status: ScheduledDomainCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDomainCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDomainCheckpointStatus) -> bool:
        match self.status:
            case ScheduledDomainCheckpointStatus.PLANNED:
                return next_ == ScheduledDomainCheckpointStatus.COMPLETED
            case ScheduledDomainCheckpointStatus.SCHEDULED:
                match next_:
                    case ScheduledDomainCheckpointStatus.IN_PROGRESS | ScheduledDomainCheckpointStatus.CANCELLED:
                        return True
                return False
            case ScheduledDomainCheckpointStatus.IN_PROGRESS:
                return next_ == ScheduledDomainCheckpointStatus.COMPLETED or next_ == ScheduledDomainCheckpointStatus.CANCELLED
            case ScheduledDomainCheckpointStatus.COMPLETED:
                match next_:
                    case ScheduledDomainCheckpointStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDomainCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled domain checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.starts_at) + self.sample_rate, 2)

    def copy(self) -> ScheduledDomainCheckpoint:
        return ScheduledDomainCheckpoint(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            sample_rate=self.sample_rate,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            summary=self.summary,
            job_id=self.job_id,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_domain_checkpoint(code: str, label: str) -> ScheduledDomainCheckpoint:
    """Starts a scheduled domain checkpoint in status planned."""
    return ScheduledDomainCheckpoint(
        code=code,
        label=label,
        model_id="",
        sample_rate=0.0,
        reviewer="",
        starts_at=0,
        summary="",
        job_id="",
        batch_size=0,
        status=ScheduledDomainCheckpointStatus.PLANNED,
    )


class ScheduledDomainCheckpointRule(Protocol):
    """A rule a scheduled domain checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDomainCheckpoint) -> list[str]: ...


@dataclass
class ScheduledDomainCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledDomainCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledDomainCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledDomainCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDomainCheckpointRequiredReviewerRule:
    message: str

    def check(self, item: ScheduledDomainCheckpoint) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDomainCheckpointReviewerLengthRule:
    max_length: int

    def check(self, item: ScheduledDomainCheckpoint) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDomainCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledDomainCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDomainCheckpointStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDomainCheckpoint) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDomainCheckpointValidator:
    """Runs every rule of a scheduled domain checkpoint."""

    rules: list[ScheduledDomainCheckpointRule]

    def validate(self, item: ScheduledDomainCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDomainCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDomainCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_domain_checkpoint_validator() -> ScheduledDomainCheckpointValidator:
    return ScheduledDomainCheckpointValidator(
        rules=[ScheduledDomainCheckpointCodePrefixRule(prefix="ACM"), ScheduledDomainCheckpointLabelLengthRule(max_length=32), ScheduledDomainCheckpointRequiredReviewerRule(message="scheduled domain checkpoint needs an entry"), ScheduledDomainCheckpointReviewerLengthRule(max_length=16), ScheduledDomainCheckpointCodeLengthRule(max_length=255), ScheduledDomainCheckpointStartsAtRangeRule(min=255, max=3600)],
    )


class ScheduledDomainCheckpointStore(Protocol):
    """Keeps scheduled domain checkpoints by code."""

    def find(self, code: str) -> ScheduledDomainCheckpoint | None: ...

    def save(self, item: ScheduledDomainCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDomainCheckpoint]: ...


@dataclass
class MemoryScheduledDomainCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDomainCheckpoint]
    order: list[str]

    def find(self, code: str) -> ScheduledDomainCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDomainCheckpoint) -> None:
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

    def list(self) -> list[ScheduledDomainCheckpoint]:
        out: list[ScheduledDomainCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_domain_checkpoint_store() -> ScheduledDomainCheckpointStore:
    return MemoryScheduledDomainCheckpointStore(items={}, order=[])


@dataclass
class CachedScheduledDomainCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDomainCheckpointStore
    entries: dict[str, ScheduledDomainCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDomainCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDomainCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDomainCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDomainCheckpoint]:
        return self.inner.list()


def new_cached_scheduled_domain_checkpoint_store(
    inner: MemoryScheduledDomainCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDomainCheckpointStore:
    return CachedScheduledDomainCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDomainCheckpointQuery:
    """Selects scheduled domain checkpoints. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDomainCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDomainCheckpoint]) -> list[ScheduledDomainCheckpoint]:
        matched: list[ScheduledDomainCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_domain_checkpoints(
    store: ScheduledDomainCheckpointStore,
    query: ScheduledDomainCheckpointQuery,
) -> list[ScheduledDomainCheckpoint]:
    return query.apply(store.list())


class ScheduledDomainCheckpointStep(Protocol):
    """One step of the scheduled domain checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDomainCheckpoint, value: float) -> float: ...


@dataclass
class RoundingScheduledDomainCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDomainCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledDomainCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDomainCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledDomainCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledDomainCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledDomainCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDomainCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledDomainCheckpointEngine:
    """Runs the scheduled domain checkpoint steps in order and keeps a trace of each."""

    steps: list[ScheduledDomainCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledDomainCheckpoint) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledDomainCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_domain_checkpoint_engine() -> ScheduledDomainCheckpointEngine:
    return ScheduledDomainCheckpointEngine(
        steps=[RoundingScheduledDomainCheckpointAdjuster(step=5.0), MinimumScheduledDomainCheckpointAdjuster(minimum=48.5), PercentScheduledDomainCheckpointAdjuster(percent=21.9), CapScheduledDomainCheckpointAdjuster(cap=11084.0)],
        trace=[],
        floor=2.7,
        ceiling=96403.2,
    )


@dataclass
class ScheduledDomainCheckpointReport:
    """Totals of scheduled domain checkpoints by label."""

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


def build_scheduled_domain_checkpoint_report(
    title: str,
    items: list[ScheduledDomainCheckpoint],
    clock: Clock,
) -> ScheduledDomainCheckpointReport:
    groups: dict[str, list[ScheduledDomainCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledDomainCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ScheduledDomainCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledDomainCheckpointService:
    """Moves scheduled domain checkpoints through their life cycle and keeps a journal of what it did."""

    store: ScheduledDomainCheckpointStore
    validator: ScheduledDomainCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledDomainCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled domain checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledDomainCheckpointStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled domain checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledDomainCheckpointStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled domain checkpoint {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_domain_checkpoint_service(
    store: ScheduledDomainCheckpointStore,
    clock: Clock,
) -> ScheduledDomainCheckpointService:
    return ScheduledDomainCheckpointService(
        store=store,
        validator=default_scheduled_domain_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_domain_checkpoint_engine(),
    )


def merge_scheduled_domain_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_domain_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_scheduled_domain_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-domain-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_domain_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
