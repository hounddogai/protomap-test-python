"""Scheduled rule set summaries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledRuleSetSummaryStatus(StrEnum):
    """Where a scheduled rule set summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledRuleSetSummary:
    """One scheduled rule set summary, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    row_count: int
    grace_days: int
    country: str
    segment: str
    notes: str
    feature_name: str
    status: ScheduledRuleSetSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRuleSetSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRuleSetSummaryStatus) -> bool:
        match self.status:
            case ScheduledRuleSetSummaryStatus.PLANNED:
                match next_:
                    case ScheduledRuleSetSummaryStatus.SCHEDULED | ScheduledRuleSetSummaryStatus.CANCELLED:
                        return True
                return False
            case ScheduledRuleSetSummaryStatus.SCHEDULED:
                return next_ == ScheduledRuleSetSummaryStatus.IN_PROGRESS or next_ == ScheduledRuleSetSummaryStatus.CANCELLED
            case ScheduledRuleSetSummaryStatus.IN_PROGRESS:
                match next_:
                    case ScheduledRuleSetSummaryStatus.COMPLETED | ScheduledRuleSetSummaryStatus.CANCELLED:
                        return True
                return False
            case ScheduledRuleSetSummaryStatus.COMPLETED:
                return next_ == ScheduledRuleSetSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledRuleSetSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rule set summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.row_count) - float(self.grace_days), 2)

    def copy(self) -> ScheduledRuleSetSummary:
        return ScheduledRuleSetSummary(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            row_count=self.row_count,
            grace_days=self.grace_days,
            country=self.country,
            segment=self.segment,
            notes=self.notes,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_rule_set_summary(code: str, name: str) -> ScheduledRuleSetSummary:
    """Starts a scheduled rule set summary in status planned."""
    return ScheduledRuleSetSummary(
        code=code,
        name=name,
        pinned=False,
        row_count=0,
        grace_days=0,
        country="",
        segment="",
        notes="",
        feature_name="",
        status=ScheduledRuleSetSummaryStatus.PLANNED,
    )


class ScheduledRuleSetSummaryRule(Protocol):
    """A rule a scheduled rule set summary must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRuleSetSummary) -> list[str]: ...


@dataclass
class ScheduledRuleSetSummaryGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRuleSetSummary) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledRuleSetSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledRuleSetSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ScheduledRuleSetSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledRuleSetSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledRuleSetSummaryRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledRuleSetSummary) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRuleSetSummaryNameLengthRule:
    max_length: int

    def check(self, item: ScheduledRuleSetSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledRuleSetSummaryPinnedGuardRule:
    limit: int

    def check(self, item: ScheduledRuleSetSummary) -> list[str]:
        if item.pinned and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ScheduledRuleSetSummaryValidator:
    """Runs every rule of a scheduled rule set summary."""

    rules: list[ScheduledRuleSetSummaryRule]

    def validate(self, item: ScheduledRuleSetSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledRuleSetSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRuleSetSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_rule_set_summary_validator() -> ScheduledRuleSetSummaryValidator:
    return ScheduledRuleSetSummaryValidator(
        rules=[ScheduledRuleSetSummaryGraceDaysRangeRule(min=120, max=86400), ScheduledRuleSetSummaryAllowedCodeRule(allowed=["default", "legacy"]), ScheduledRuleSetSummaryCodePrefixRule(prefix="REF"), ScheduledRuleSetSummaryRequiredSegmentRule(message="scheduled rule set summary needs an entry"), ScheduledRuleSetSummaryNameLengthRule(max_length=32), ScheduledRuleSetSummaryPinnedGuardRule(limit=1000)],
    )


class ScheduledRuleSetSummaryStore(Protocol):
    """Keeps scheduled rule set summaries by code."""

    def find(self, code: str) -> ScheduledRuleSetSummary | None: ...

    def save(self, item: ScheduledRuleSetSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledRuleSetSummary]: ...


@dataclass
class MemoryScheduledRuleSetSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledRuleSetSummary]
    order: list[str]

    def find(self, code: str) -> ScheduledRuleSetSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledRuleSetSummary) -> None:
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

    def list(self) -> list[ScheduledRuleSetSummary]:
        out: list[ScheduledRuleSetSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_rule_set_summary_store() -> ScheduledRuleSetSummaryStore:
    return MemoryScheduledRuleSetSummaryStore(items={}, order=[])


@dataclass
class CachedScheduledRuleSetSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledRuleSetSummaryStore
    entries: dict[str, ScheduledRuleSetSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledRuleSetSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledRuleSetSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledRuleSetSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledRuleSetSummary]:
        return self.inner.list()


def new_cached_scheduled_rule_set_summary_store(
    inner: MemoryScheduledRuleSetSummaryStore,
    ttl: int,
    clock: Clock,
) -> ScheduledRuleSetSummaryStore:
    return CachedScheduledRuleSetSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledRuleSetSummaryQuery:
    """Selects scheduled rule set summaries. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledRuleSetSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledRuleSetSummary]) -> list[ScheduledRuleSetSummary]:
        matched: list[ScheduledRuleSetSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_rule_set_summaries(
    store: ScheduledRuleSetSummaryStore,
    query: ScheduledRuleSetSummaryQuery,
) -> list[ScheduledRuleSetSummary]:
    return query.apply(store.list())


class ScheduledRuleSetSummaryStep(Protocol):
    """One step of the scheduled rule set summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRuleSetSummary, value: float) -> float: ...


@dataclass
class RoundingScheduledRuleSetSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledRuleSetSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledRuleSetSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledRuleSetSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledRuleSetSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledRuleSetSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledRuleSetSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledRuleSetSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledRuleSetSummaryEngine:
    """Runs the scheduled rule set summary steps in order and keeps a trace of each."""

    steps: list[ScheduledRuleSetSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledRuleSetSummary) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledRuleSetSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_rule_set_summary_engine(flags: Registry) -> ScheduledRuleSetSummaryEngine:
    return ScheduledRuleSetSummaryEngine(
        steps=[RoundingScheduledRuleSetSummaryAdjuster(step=0.05), MinimumScheduledRuleSetSummaryAdjuster(minimum=14.0), PercentScheduledRuleSetSummaryAdjuster(percent=1.1), FlaggedScheduledRuleSetSummaryAdjuster(flags=flags, flag="scheduled-rule-set-summary-global", percent=-3.6)],
        trace=[],
        floor=1.0,
        ceiling=37718.8,
    )


@dataclass
class ScheduledRuleSetSummaryView:
    """How screens and exports show a scheduled rule set summary."""

    code: str
    name: str
    pinned: str
    row_count_text: str
    grace_days: str
    country: str
    segment: str
    notes: str
    feature_name: str
    status_label: str


def to_scheduled_rule_set_summary_view(item: ScheduledRuleSetSummary) -> ScheduledRuleSetSummaryView:
    return ScheduledRuleSetSummaryView(
        code=item.code,
        name=item.name,
        pinned=f"{item.pinned}",
        row_count_text=str(item.row_count),
        grace_days=str(item.grace_days),
        country=truncate(item.country, 120),
        segment=truncate(item.segment, 40),
        notes=truncate(item.notes, 40),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_rule_set_summary_views(items: list[ScheduledRuleSetSummary]) -> list[ScheduledRuleSetSummaryView]:
    views: list[ScheduledRuleSetSummaryView] = []
    for item in items:
        views.append(to_scheduled_rule_set_summary_view(item))
    return views


def sum_scheduled_rule_set_summary_view(view: ScheduledRuleSetSummaryView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_row_count) + float(parsed_grace_days)


def scheduled_rule_set_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_rule_set_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_scheduled_rule_set_summary_code(code: str) -> str:
    """Puts a scheduled rule set summary code in its canonical SRSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSS-"):
        return clean
    return f"SRSS-{clean.replace(' ', '-')}"


def merge_scheduled_rule_set_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
