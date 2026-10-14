"""Backfill summaries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BackfillSummaryStatus(StrEnum):
    """Where a backfill summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BackfillSummary:
    """A backfill summary. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    dataset_id: str
    owner_team: str
    accuracy: float
    status: BackfillSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BackfillSummaryStatus) -> bool:
        match self.status:
            case BackfillSummaryStatus.IDLE:
                return next_ == BackfillSummaryStatus.STOPPED
            case BackfillSummaryStatus.WARMING:
                return next_ == BackfillSummaryStatus.DRAINING or next_ == BackfillSummaryStatus.STOPPED
            case BackfillSummaryStatus.READY:
                match next_:
                    case BackfillSummaryStatus.DRAINING | BackfillSummaryStatus.STOPPED:
                        return True
                return False
            case BackfillSummaryStatus.DRAINING:
                return next_ == BackfillSummaryStatus.STOPPED
        return False

    def move_to(self, next_: BackfillSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> BackfillSummary:
        return BackfillSummary(
            code=self.code,
            title=self.title,
            tags=self.tags,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_backfill_summary(code: str, title: str) -> BackfillSummary:
    """Starts a backfill summary in status idle."""
    return BackfillSummary(
        code=code,
        title=title,
        tags=[],
        dataset_id="",
        owner_team="",
        accuracy=0.0,
        status=BackfillSummaryStatus.IDLE,
    )


class BackfillSummaryRule(Protocol):
    """A rule a backfill summary must pass. Check returns its problems, or none."""

    def check(self, item: BackfillSummary) -> list[str]: ...


@dataclass
class BackfillSummaryOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BackfillSummary) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillSummaryRequiredTitleRule:
    message: str

    def check(self, item: BackfillSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillSummaryCodePrefixRule:
    prefix: str

    def check(self, item: BackfillSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillSummaryValidator:
    """Runs every rule of a backfill summary."""

    rules: list[BackfillSummaryRule]

    def validate(self, item: BackfillSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_summary_validator() -> BackfillSummaryValidator:
    return BackfillSummaryValidator(
        rules=[BackfillSummaryOwnerTeamLengthRule(max_length=255), BackfillSummaryRequiredTitleRule(message="backfill summary needs this field"), BackfillSummaryCodePrefixRule(prefix="REF")],
    )


class BackfillSummaryStore(Protocol):
    """Keeps backfill summaries by code."""

    def find(self, code: str) -> BackfillSummary | None: ...

    def save(self, item: BackfillSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillSummary]: ...


@dataclass
class MemoryBackfillSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillSummary]
    order: list[str]

    def find(self, code: str) -> BackfillSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillSummary) -> None:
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

    def list(self) -> list[BackfillSummary]:
        out: list[BackfillSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_summary_store() -> BackfillSummaryStore:
    return MemoryBackfillSummaryStore(items={}, order=[])


@dataclass
class CachedBackfillSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillSummaryStore
    entries: dict[str, BackfillSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillSummary]:
        return self.inner.list()


def new_cached_backfill_summary_store(
    inner: MemoryBackfillSummaryStore,
    ttl: int,
    clock: Clock,
) -> BackfillSummaryStore:
    return CachedBackfillSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillSummaryQuery:
    """Selects backfill summaries. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillSummary) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillSummary]) -> list[BackfillSummary]:
        matched: list[BackfillSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_summaries(store: BackfillSummaryStore, query: BackfillSummaryQuery) -> list[BackfillSummary]:
    return query.apply(store.list())


class BackfillSummaryStep(Protocol):
    """One step of the backfill summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillSummary, value: float) -> float: ...


@dataclass
class OwnerTeamBackfillSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BackfillSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBackfillSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBackfillSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillSummaryAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: BackfillSummary, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapBackfillSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillSummaryEngine:
    """Runs the backfill summary steps in order and keeps a trace of each."""

    steps: list[BackfillSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BackfillSummary) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_backfill_summary_engine() -> BackfillSummaryEngine:
    return BackfillSummaryEngine(
        steps=[OwnerTeamBackfillSummaryAdjuster(factors={"east": 0.78, "west": 1.19, "south": 0.8}), RoundingBackfillSummaryAdjuster(step=0.5), PercentBackfillSummaryAdjuster(percent=-14.0), BackfillSummaryAccuracyOffsetAdjuster(weight=1.29), CapBackfillSummaryAdjuster(cap=49816.0)],
        trace=[],
        floor=2.9,
        ceiling=61825.3,
    )


@dataclass
class BackfillSummaryCoordinator:
    """Moves backfill summaries through their life cycle and keeps a journal of what it did."""

    store: BackfillSummaryStore
    validator: BackfillSummaryValidator
    clock: Clock
    journal: list[str]
    engine: BackfillSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillSummaryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillSummaryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill summary {code} not found")
        result = self.engine.run(item)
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


def new_backfill_summary_coordinator(store: BackfillSummaryStore, clock: Clock) -> BackfillSummaryCoordinator:
    return BackfillSummaryCoordinator(
        store=store,
        validator=default_backfill_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_summary_engine(),
    )


def backfill_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def backfill_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
