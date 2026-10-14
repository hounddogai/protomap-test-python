"""Scheduled topic summaries: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledTopicSummaryStatus(StrEnum):
    """Where a scheduled topic summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledTopicSummary:
    """A scheduled topic summary. Its code is unique within a tenant."""

    code: str
    label: str
    reviewer: str
    checksum: str
    starts_at: int
    status: ScheduledTopicSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTopicSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTopicSummaryStatus) -> bool:
        match self.status:
            case ScheduledTopicSummaryStatus.OPEN:
                return next_ == ScheduledTopicSummaryStatus.IN_REVIEW or next_ == ScheduledTopicSummaryStatus.ARCHIVED
            case ScheduledTopicSummaryStatus.IN_REVIEW:
                match next_:
                    case ScheduledTopicSummaryStatus.RESOLVED | ScheduledTopicSummaryStatus.ARCHIVED:
                        return True
                return False
            case ScheduledTopicSummaryStatus.RESOLVED:
                return next_ == ScheduledTopicSummaryStatus.REOPENED
            case ScheduledTopicSummaryStatus.REOPENED:
                match next_:
                    case ScheduledTopicSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledTopicSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled topic summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> ScheduledTopicSummary:
        return ScheduledTopicSummary(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            checksum=self.checksum,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_topic_summary(code: str, label: str) -> ScheduledTopicSummary:
    """Starts a scheduled topic summary in status open."""
    return ScheduledTopicSummary(
        code=code,
        label=label,
        reviewer="",
        checksum="",
        starts_at=0,
        status=ScheduledTopicSummaryStatus.OPEN,
    )


class ScheduledTopicSummaryRule(Protocol):
    """A rule a scheduled topic summary must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTopicSummary) -> list[str]: ...


@dataclass
class ScheduledTopicSummaryRequiredReviewerRule:
    message: str

    def check(self, item: ScheduledTopicSummary) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTopicSummaryChecksumLengthRule:
    max_length: int

    def check(self, item: ScheduledTopicSummary) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTopicSummaryRequiredCodeRule:
    message: str

    def check(self, item: ScheduledTopicSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTopicSummaryCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledTopicSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTopicSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledTopicSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledTopicSummaryValidator:
    """Runs every rule of a scheduled topic summary."""

    rules: list[ScheduledTopicSummaryRule]

    def validate(self, item: ScheduledTopicSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledTopicSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTopicSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_topic_summary_validator() -> ScheduledTopicSummaryValidator:
    return ScheduledTopicSummaryValidator(
        rules=[ScheduledTopicSummaryRequiredReviewerRule(message="scheduled topic summary needs a value"), ScheduledTopicSummaryChecksumLengthRule(max_length=1000), ScheduledTopicSummaryRequiredCodeRule(message="scheduled topic summary needs this field"), ScheduledTopicSummaryCodeLengthRule(max_length=86400), ScheduledTopicSummaryCodePrefixRule(prefix="X")],
    )


class ScheduledTopicSummaryStore(Protocol):
    """Keeps scheduled topic summaries by code."""

    def find(self, code: str) -> ScheduledTopicSummary | None: ...

    def save(self, item: ScheduledTopicSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTopicSummary]: ...


@dataclass
class MemoryScheduledTopicSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTopicSummary]
    order: list[str]

    def find(self, code: str) -> ScheduledTopicSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTopicSummary) -> None:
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

    def list(self) -> list[ScheduledTopicSummary]:
        out: list[ScheduledTopicSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_topic_summary_store() -> ScheduledTopicSummaryStore:
    return MemoryScheduledTopicSummaryStore(items={}, order=[])


@dataclass
class CachedScheduledTopicSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTopicSummaryStore
    entries: dict[str, ScheduledTopicSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTopicSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTopicSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTopicSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTopicSummary]:
        return self.inner.list()


def new_cached_scheduled_topic_summary_store(
    inner: MemoryScheduledTopicSummaryStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTopicSummaryStore:
    return CachedScheduledTopicSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTopicSummaryQuery:
    """Selects scheduled topic summaries. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTopicSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTopicSummary]) -> list[ScheduledTopicSummary]:
        matched: list[ScheduledTopicSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_topic_summaries(
    store: ScheduledTopicSummaryStore,
    query: ScheduledTopicSummaryQuery,
) -> list[ScheduledTopicSummary]:
    return query.apply(store.list())


class ScheduledTopicSummaryFactor(Protocol):
    """One step of the scheduled topic summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTopicSummary, value: float) -> float: ...


@dataclass
class PercentScheduledTopicSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledTopicSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledTopicSummaryStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ScheduledTopicSummary, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumScheduledTopicSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledTopicSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledTopicSummaryEngine:
    """Runs the scheduled topic summary steps in order and keeps a trace of each."""

    steps: list[ScheduledTopicSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledTopicSummary) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledTopicSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_topic_summary_engine() -> ScheduledTopicSummaryEngine:
    return ScheduledTopicSummaryEngine(
        steps=[PercentScheduledTopicSummaryAdjuster(percent=-9.2), ScheduledTopicSummaryStartsAtOffsetAdjuster(weight=1.97), MinimumScheduledTopicSummaryAdjuster(minimum=40.8)],
        trace=[],
        floor=0.5,
        ceiling=46996.1,
    )


@dataclass
class ScheduledTopicSummaryView:
    """How screens and exports show a scheduled topic summary."""

    code: str
    label_text: str
    reviewer: str
    checksum: str
    starts_at: str
    status_label: str


def to_scheduled_topic_summary_view(item: ScheduledTopicSummary) -> ScheduledTopicSummaryView:
    return ScheduledTopicSummaryView(
        code=item.code,
        label_text=item.label,
        reviewer=item.reviewer,
        checksum=item.checksum,
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_topic_summary_views(items: list[ScheduledTopicSummary]) -> list[ScheduledTopicSummaryView]:
    views: list[ScheduledTopicSummaryView] = []
    for item in items:
        views.append(to_scheduled_topic_summary_view(item))
    return views


def sum_scheduled_topic_summary_view(view: ScheduledTopicSummaryView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


@dataclass
class ScheduledTopicSummaryReport:
    """Totals of scheduled topic summaries by label."""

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


def build_scheduled_topic_summary_report(
    title: str,
    items: list[ScheduledTopicSummary],
    clock: Clock,
) -> ScheduledTopicSummaryReport:
    groups: dict[str, list[ScheduledTopicSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledTopicSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduledTopicSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_topic_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_topic_summary(score: float) -> str:
    """Names the band a scheduled topic summary score falls in."""
    if score < 35.9:
        return "elevated"
    if score < 46.5:
        return "watch"
    if score < 79.4:
        return "critical"
    return "ok"


def scheduled_topic_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1566.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1566.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_topic_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-topic-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
