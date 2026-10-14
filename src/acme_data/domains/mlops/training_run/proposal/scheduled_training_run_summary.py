"""Scheduled training run summaries: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledTrainingRunSummaryStatus(StrEnum):
    """Where a scheduled training run summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledTrainingRunSummary:
    """A scheduled training run summary. Its code is unique within a tenant."""

    code: str
    name: str
    score: float
    updated_at: int
    threshold: float
    floor_value: float
    segment: str
    status: ScheduledTrainingRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTrainingRunSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTrainingRunSummaryStatus) -> bool:
        match self.status:
            case ScheduledTrainingRunSummaryStatus.CREATED:
                match next_:
                    case ScheduledTrainingRunSummaryStatus.RETIRED:
                        return True
                return False
            case ScheduledTrainingRunSummaryStatus.VALIDATED:
                match next_:
                    case ScheduledTrainingRunSummaryStatus.PUBLISHED | ScheduledTrainingRunSummaryStatus.RETIRED:
                        return True
                return False
            case ScheduledTrainingRunSummaryStatus.PUBLISHED:
                match next_:
                    case ScheduledTrainingRunSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledTrainingRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled training run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled training run summary'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.floor_value - float(self.updated_at), 2)

    def copy(self) -> ScheduledTrainingRunSummary:
        return ScheduledTrainingRunSummary(
            code=self.code,
            name=self.name,
            score=self.score,
            updated_at=self.updated_at,
            threshold=self.threshold,
            floor_value=self.floor_value,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_training_run_summary(code: str, name: str) -> ScheduledTrainingRunSummary:
    """Starts a scheduled training run summary in status created."""
    return ScheduledTrainingRunSummary(
        code=code,
        name=name,
        score=0.0,
        updated_at=0,
        threshold=0.0,
        floor_value=0.0,
        segment="",
        status=ScheduledTrainingRunSummaryStatus.CREATED,
    )


class ScheduledTrainingRunSummaryRule(Protocol):
    """A rule a scheduled training run summary must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTrainingRunSummary) -> list[str]: ...


@dataclass
class ScheduledTrainingRunSummaryRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledTrainingRunSummary) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTrainingRunSummaryAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: ScheduledTrainingRunSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is below minimum"]
        return []


@dataclass
class ScheduledTrainingRunSummaryRequiredCodeRule:
    message: str

    def check(self, item: ScheduledTrainingRunSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTrainingRunSummaryCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledTrainingRunSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTrainingRunSummaryValidator:
    """Runs every rule of a scheduled training run summary."""

    rules: list[ScheduledTrainingRunSummaryRule]

    def validate(self, item: ScheduledTrainingRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledTrainingRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTrainingRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_training_run_summary_validator() -> ScheduledTrainingRunSummaryValidator:
    return ScheduledTrainingRunSummaryValidator(
        rules=[ScheduledTrainingRunSummaryRequiredSegmentRule(message="scheduled training run summary needs a value"), ScheduledTrainingRunSummaryAllowedSegmentRule(allowed=[]), ScheduledTrainingRunSummaryRequiredCodeRule(message="scheduled training run summary needs an entry"), ScheduledTrainingRunSummaryCodeLengthRule(max_length=80)],
    )


class ScheduledTrainingRunSummaryStore(Protocol):
    """Keeps scheduled training run summaries by code."""

    def find(self, code: str) -> ScheduledTrainingRunSummary | None: ...

    def save(self, item: ScheduledTrainingRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTrainingRunSummary]: ...


@dataclass
class MemoryScheduledTrainingRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTrainingRunSummary]
    order: list[str]

    def find(self, code: str) -> ScheduledTrainingRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTrainingRunSummary) -> None:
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

    def list(self) -> list[ScheduledTrainingRunSummary]:
        out: list[ScheduledTrainingRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_training_run_summary_store() -> ScheduledTrainingRunSummaryStore:
    return MemoryScheduledTrainingRunSummaryStore(items={}, order=[])


@dataclass
class CachedScheduledTrainingRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTrainingRunSummaryStore
    entries: dict[str, ScheduledTrainingRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTrainingRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTrainingRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTrainingRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTrainingRunSummary]:
        return self.inner.list()


def new_cached_scheduled_training_run_summary_store(
    inner: MemoryScheduledTrainingRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTrainingRunSummaryStore:
    return CachedScheduledTrainingRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTrainingRunSummaryQuery:
    """Selects scheduled training run summaries. Empty fields match all."""

    segment: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTrainingRunSummary) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTrainingRunSummary]) -> list[ScheduledTrainingRunSummary]:
        matched: list[ScheduledTrainingRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_training_run_summaries(
    store: ScheduledTrainingRunSummaryStore,
    query: ScheduledTrainingRunSummaryQuery,
) -> list[ScheduledTrainingRunSummary]:
    return query.apply(store.list())


@dataclass
class ScheduledTrainingRunSummaryReport:
    """Totals of scheduled training run summaries by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_training_run_summary_report(
    title: str,
    items: list[ScheduledTrainingRunSummary],
    clock: Clock,
) -> ScheduledTrainingRunSummaryReport:
    groups: dict[str, list[ScheduledTrainingRunSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledTrainingRunSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return ScheduledTrainingRunSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledTrainingRunSummaryService:
    """Moves scheduled training run summaries through their life cycle and keeps a journal of what it did."""

    store: ScheduledTrainingRunSummaryStore
    validator: ScheduledTrainingRunSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled training run summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledTrainingRunSummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled training run summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledTrainingRunSummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_training_run_summary_service(
    store: ScheduledTrainingRunSummaryStore,
    clock: Clock,
) -> ScheduledTrainingRunSummaryService:
    return ScheduledTrainingRunSummaryService(
        store=store,
        validator=default_scheduled_training_run_summary_validator(),
        clock=clock,
        journal=[],
    )


def probe_scheduled_training_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-training-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_training_run_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
