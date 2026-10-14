"""Join path summaries: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathSummaryStatus(StrEnum):
    """Where a join path summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathSummary:
    """One join path summary, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    threshold: float
    reviewer: str
    attempts: int
    updated_at: int
    batch_size: int
    status: JoinPathSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathSummaryStatus) -> bool:
        match self.status:
            case JoinPathSummaryStatus.PLANNED:
                match next_:
                    case JoinPathSummaryStatus.SCHEDULED | JoinPathSummaryStatus.IN_PROGRESS:
                        return True
                return False
            case JoinPathSummaryStatus.SCHEDULED:
                match next_:
                    case JoinPathSummaryStatus.COMPLETED:
                        return True
                return False
            case JoinPathSummaryStatus.IN_PROGRESS:
                return next_ == JoinPathSummaryStatus.CANCELLED
            case JoinPathSummaryStatus.COMPLETED:
                match next_:
                    case JoinPathSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(self.threshold * float(self.attempts), 2)

    def copy(self) -> JoinPathSummary:
        return JoinPathSummary(
            code=self.code,
            name=self.name,
            version=self.version,
            threshold=self.threshold,
            reviewer=self.reviewer,
            attempts=self.attempts,
            updated_at=self.updated_at,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_join_path_summary(code: str, name: str) -> JoinPathSummary:
    """Starts a join path summary in status planned."""
    return JoinPathSummary(
        code=code,
        name=name,
        version=0,
        threshold=0.0,
        reviewer="",
        attempts=0,
        updated_at=0,
        batch_size=0,
        status=JoinPathSummaryStatus.PLANNED,
    )


class JoinPathSummaryRule(Protocol):
    """A rule a join path summary must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathSummary) -> list[str]: ...


@dataclass
class JoinPathSummaryThresholdRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathSummary) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathSummaryCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathSummaryRequiredNameRule:
    message: str

    def check(self, item: JoinPathSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathSummaryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathSummary) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class JoinPathSummaryNameLengthRule:
    max_length: int

    def check(self, item: JoinPathSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathSummaryRequiredCodeRule:
    message: str

    def check(self, item: JoinPathSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathSummaryValidator:
    """Runs every rule of a join path summary."""

    rules: list[JoinPathSummaryRule]

    def validate(self, item: JoinPathSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_summary_validator() -> JoinPathSummaryValidator:
    return JoinPathSummaryValidator(
        rules=[JoinPathSummaryThresholdRangeRule(min=4.3, max=4078.8), JoinPathSummaryCodeLengthRule(max_length=86400), JoinPathSummaryRequiredNameRule(message="join path summary needs this field"), JoinPathSummaryUpdatedAtRangeRule(min=16, max=16), JoinPathSummaryNameLengthRule(max_length=64), JoinPathSummaryRequiredCodeRule(message="join path summary needs an entry")],
    )


class JoinPathSummaryStore(Protocol):
    """Keeps join path summaries by code."""

    def find(self, code: str) -> JoinPathSummary | None: ...

    def save(self, item: JoinPathSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathSummary]: ...


@dataclass
class MemoryJoinPathSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathSummary]
    order: list[str]

    def find(self, code: str) -> JoinPathSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathSummary) -> None:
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

    def list(self) -> list[JoinPathSummary]:
        out: list[JoinPathSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_summary_store() -> JoinPathSummaryStore:
    return MemoryJoinPathSummaryStore(items={}, order=[])


@dataclass
class CachedJoinPathSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathSummaryStore
    entries: dict[str, JoinPathSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathSummary]:
        return self.inner.list()


def new_cached_join_path_summary_store(
    inner: MemoryJoinPathSummaryStore,
    ttl: int,
    clock: Clock,
) -> JoinPathSummaryStore:
    return CachedJoinPathSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathSummaryQuery:
    """Selects join path summaries. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathSummary]) -> list[JoinPathSummary]:
        matched: list[JoinPathSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_summaries(store: JoinPathSummaryStore, query: JoinPathSummaryQuery) -> list[JoinPathSummary]:
    return query.apply(store.list())


class JoinPathSummaryModifier(Protocol):
    """One step of the join path summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathSummary, value: float) -> float: ...


@dataclass
class NameJoinPathSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: JoinPathSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingJoinPathSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapJoinPathSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathSummaryEngine:
    """Runs the join path summary steps in order and keeps a trace of each."""

    steps: list[JoinPathSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: JoinPathSummary) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[JoinPathSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_join_path_summary_engine() -> JoinPathSummaryEngine:
    return JoinPathSummaryEngine(
        steps=[NameJoinPathSummaryAdjuster(factors={"retail": 0.7}), RoundingJoinPathSummaryAdjuster(step=0.5), CapJoinPathSummaryAdjuster(cap=29959.0)],
        trace=[],
        floor=2.9,
        ceiling=34753.2,
    )


@dataclass
class JoinPathSummaryView:
    """How screens and exports show a join path summary."""

    code: str
    name: str
    version_text: str
    threshold_text: str
    reviewer: str
    attempts: str
    updated_at: str
    batch_size: str
    status_label: str


def to_join_path_summary_view(item: JoinPathSummary) -> JoinPathSummaryView:
    return JoinPathSummaryView(
        code=item.code,
        name=item.name,
        version_text=str(item.version),
        threshold_text=format(item.threshold, ".2f"),
        reviewer=item.reviewer,
        attempts=str(item.attempts),
        updated_at=str(item.updated_at),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_summary_views(items: list[JoinPathSummary]) -> list[JoinPathSummaryView]:
    views: list[JoinPathSummaryView] = []
    for item in items:
        views.append(to_join_path_summary_view(item))
    return views


def sum_join_path_summary_view(view: JoinPathSummaryView) -> float:
    parsed_version = int(view.version_text)
    parsed_threshold = float(view.threshold_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_version) + parsed_threshold + float(parsed_attempts)


@dataclass
class JoinPathSummaryReport:
    """Totals of join path summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_join_path_summary_report(title: str, items: list[JoinPathSummary], clock: Clock) -> JoinPathSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def join_path_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_join_path_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def join_path_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
