"""Scheduled masking rule windows: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledMaskingRuleWindowStatus(StrEnum):
    """Where a scheduled masking rule window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledMaskingRuleWindow:
    """A scheduled masking rule window. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    rate: float
    category: str
    starts_at: int
    feature_name: str
    weight: float
    status: ScheduledMaskingRuleWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMaskingRuleWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMaskingRuleWindowStatus) -> bool:
        match self.status:
            case ScheduledMaskingRuleWindowStatus.NEW:
                return next_ == ScheduledMaskingRuleWindowStatus.QUEUED or next_ == ScheduledMaskingRuleWindowStatus.DONE
            case ScheduledMaskingRuleWindowStatus.QUEUED:
                return next_ == ScheduledMaskingRuleWindowStatus.RUNNING or next_ == ScheduledMaskingRuleWindowStatus.FAILED
            case ScheduledMaskingRuleWindowStatus.RUNNING:
                return next_ == ScheduledMaskingRuleWindowStatus.DONE or next_ == ScheduledMaskingRuleWindowStatus.FAILED
            case ScheduledMaskingRuleWindowStatus.DONE:
                match next_:
                    case ScheduledMaskingRuleWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMaskingRuleWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled masking rule window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.duration_minutes) + float(self.starts_at), 2)

    def copy(self) -> ScheduledMaskingRuleWindow:
        return ScheduledMaskingRuleWindow(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            category=self.category,
            starts_at=self.starts_at,
            feature_name=self.feature_name,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_masking_rule_window(code: str, title: str) -> ScheduledMaskingRuleWindow:
    """Starts a scheduled masking rule window in status new."""
    return ScheduledMaskingRuleWindow(
        code=code,
        title=title,
        duration_minutes=0,
        rate=0.0,
        category="",
        starts_at=0,
        feature_name="",
        weight=0.0,
        status=ScheduledMaskingRuleWindowStatus.NEW,
    )


class ScheduledMaskingRuleWindowRule(Protocol):
    """A rule a scheduled masking rule window must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMaskingRuleWindow) -> list[str]: ...


@dataclass
class ScheduledMaskingRuleWindowTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledMaskingRuleWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMaskingRuleWindowCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledMaskingRuleWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledMaskingRuleWindowWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledMaskingRuleWindow) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMaskingRuleWindowRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledMaskingRuleWindow) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMaskingRuleWindowRequiredCodeRule:
    message: str

    def check(self, item: ScheduledMaskingRuleWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMaskingRuleWindowRequiredFeatureNameRule:
    message: str

    def check(self, item: ScheduledMaskingRuleWindow) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMaskingRuleWindowValidator:
    """Runs every rule of a scheduled masking rule window."""

    rules: list[ScheduledMaskingRuleWindowRule]

    def validate(self, item: ScheduledMaskingRuleWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMaskingRuleWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMaskingRuleWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_masking_rule_window_validator() -> ScheduledMaskingRuleWindowValidator:
    return ScheduledMaskingRuleWindowValidator(
        rules=[ScheduledMaskingRuleWindowTitleLengthRule(max_length=64), ScheduledMaskingRuleWindowCodePrefixRule(prefix="REF"), ScheduledMaskingRuleWindowWeightRangeRule(min=1.6, max=1028.2), ScheduledMaskingRuleWindowRateRangeRule(min=2.0, max=3450.9), ScheduledMaskingRuleWindowRequiredCodeRule(message="scheduled masking rule window needs this field"), ScheduledMaskingRuleWindowRequiredFeatureNameRule(message="scheduled masking rule window needs this field")],
    )


class ScheduledMaskingRuleWindowStore(Protocol):
    """Keeps scheduled masking rule windows by code."""

    def find(self, code: str) -> ScheduledMaskingRuleWindow | None: ...

    def save(self, item: ScheduledMaskingRuleWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMaskingRuleWindow]: ...


@dataclass
class MemoryScheduledMaskingRuleWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMaskingRuleWindow]
    order: list[str]

    def find(self, code: str) -> ScheduledMaskingRuleWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMaskingRuleWindow) -> None:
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

    def list(self) -> list[ScheduledMaskingRuleWindow]:
        out: list[ScheduledMaskingRuleWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_masking_rule_window_store() -> ScheduledMaskingRuleWindowStore:
    return MemoryScheduledMaskingRuleWindowStore(items={}, order=[])


@dataclass
class CachedScheduledMaskingRuleWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMaskingRuleWindowStore
    entries: dict[str, ScheduledMaskingRuleWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMaskingRuleWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMaskingRuleWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMaskingRuleWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMaskingRuleWindow]:
        return self.inner.list()


def new_cached_scheduled_masking_rule_window_store(
    inner: MemoryScheduledMaskingRuleWindowStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMaskingRuleWindowStore:
    return CachedScheduledMaskingRuleWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMaskingRuleWindowQuery:
    """Selects scheduled masking rule windows. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMaskingRuleWindow) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMaskingRuleWindow]) -> list[ScheduledMaskingRuleWindow]:
        matched: list[ScheduledMaskingRuleWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_masking_rule_windows(
    store: ScheduledMaskingRuleWindowStore,
    query: ScheduledMaskingRuleWindowQuery,
) -> list[ScheduledMaskingRuleWindow]:
    return query.apply(store.list())


@dataclass
class ScheduledMaskingRuleWindowReport:
    """Totals of scheduled masking rule windows by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_scheduled_masking_rule_window_report(
    title: str,
    items: list[ScheduledMaskingRuleWindow],
    clock: Clock,
) -> ScheduledMaskingRuleWindowReport:
    groups: dict[str, list[ScheduledMaskingRuleWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledMaskingRuleWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ScheduledMaskingRuleWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledMaskingRuleWindowWorkflow:
    """Moves scheduled masking rule windows through their life cycle and keeps a journal of what it did."""

    store: ScheduledMaskingRuleWindowStore
    validator: ScheduledMaskingRuleWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled masking rule window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledMaskingRuleWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled masking rule window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledMaskingRuleWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_masking_rule_window_workflow(
    store: ScheduledMaskingRuleWindowStore,
    clock: Clock,
) -> ScheduledMaskingRuleWindowWorkflow:
    return ScheduledMaskingRuleWindowWorkflow(
        store=store,
        validator=default_scheduled_masking_rule_window_validator(),
        clock=clock,
        journal=[],
    )


def probe_scheduled_masking_rule_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-masking-rule-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_masking_rule_window(score: float) -> str:
    """Names the band a scheduled masking rule window score falls in."""
    if score < 38.6:
        return "low"
    if score < 54.0:
        return "watch"
    if score < 56.3:
        return "high"
    if score < 99.5:
        return "critical"
    return "medium"
