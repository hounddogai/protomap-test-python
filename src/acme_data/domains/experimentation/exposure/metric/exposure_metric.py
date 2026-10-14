"""Exposure metrics: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureMetricStatus(StrEnum):
    """Where a exposure metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExposureMetric:
    """The record of a exposure metric and its current status."""

    code: str
    name: str
    ends_at: int
    ratio: float
    accuracy: float
    grace_days: int
    revision: int
    status: ExposureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExposureMetricStatus) -> bool:
        match self.status:
            case ExposureMetricStatus.OPEN:
                match next_:
                    case ExposureMetricStatus.IN_REVIEW | ExposureMetricStatus.REOPENED:
                        return True
                return False
            case ExposureMetricStatus.IN_REVIEW:
                return next_ == ExposureMetricStatus.ARCHIVED
            case ExposureMetricStatus.RESOLVED:
                match next_:
                    case ExposureMetricStatus.REOPENED:
                        return True
                return False
            case ExposureMetricStatus.REOPENED:
                match next_:
                    case ExposureMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.grace_days) - float(self.revision), 2)

    def copy(self) -> ExposureMetric:
        return ExposureMetric(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            ratio=self.ratio,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_exposure_metric(code: str, name: str) -> ExposureMetric:
    """Starts a exposure metric in status open."""
    return ExposureMetric(
        code=code,
        name=name,
        ends_at=0,
        ratio=0.0,
        accuracy=0.0,
        grace_days=0,
        revision=0,
        status=ExposureMetricStatus.OPEN,
    )


class ExposureMetricRule(Protocol):
    """A rule a exposure metric must pass. Check returns its problems, or none."""

    def check(self, item: ExposureMetric) -> list[str]: ...


@dataclass
class ExposureMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExposureMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ExposureMetricRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExposureMetric) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureMetricGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ExposureMetric) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ExposureMetricNameLengthRule:
    max_length: int

    def check(self, item: ExposureMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureMetricCodePrefixRule:
    prefix: str

    def check(self, item: ExposureMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureMetricValidator:
    """Runs every rule of a exposure metric."""

    rules: list[ExposureMetricRule]

    def validate(self, item: ExposureMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_metric_validator() -> ExposureMetricValidator:
    return ExposureMetricValidator(
        rules=[ExposureMetricAllowedCodeRule(allowed=["global"]), ExposureMetricRatioRangeRule(min=1.2, max=4420.3), ExposureMetricGraceDaysRangeRule(min=80, max=255), ExposureMetricNameLengthRule(max_length=255), ExposureMetricCodePrefixRule(prefix="X")],
    )


class ExposureMetricStore(Protocol):
    """Keeps exposure metrics by code."""

    def find(self, code: str) -> ExposureMetric | None: ...

    def save(self, item: ExposureMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureMetric]: ...


@dataclass
class MemoryExposureMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureMetric]
    order: list[str]

    def find(self, code: str) -> ExposureMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureMetric) -> None:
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

    def list(self) -> list[ExposureMetric]:
        out: list[ExposureMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_metric_store() -> ExposureMetricStore:
    return MemoryExposureMetricStore(items={}, order=[])


@dataclass
class CachedExposureMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureMetricStore
    entries: dict[str, ExposureMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureMetric]:
        return self.inner.list()


def new_cached_exposure_metric_store(
    inner: MemoryExposureMetricStore,
    ttl: int,
    clock: Clock,
) -> ExposureMetricStore:
    return CachedExposureMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureMetricQuery:
    """Selects exposure metrics. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureMetric]) -> list[ExposureMetric]:
        matched: list[ExposureMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_metrics(store: ExposureMetricStore, query: ExposureMetricQuery) -> list[ExposureMetric]:
    return query.apply(store.list())


@dataclass
class ExposureMetricView:
    """How screens and exports show a exposure metric."""

    code_text: str
    name: str
    ends_at_text: str
    ratio: str
    accuracy: str
    grace_days_text: str
    revision_text: str
    status_label: str


def to_exposure_metric_view(item: ExposureMetric) -> ExposureMetricView:
    return ExposureMetricView(
        code_text=item.code,
        name=item.name,
        ends_at_text=str(item.ends_at),
        ratio=format(item.ratio, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        grace_days_text=str(item.grace_days),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_metric_views(items: list[ExposureMetric]) -> list[ExposureMetricView]:
    views: list[ExposureMetricView] = []
    for item in items:
        views.append(to_exposure_metric_view(item))
    return views


def sum_exposure_metric_view(view: ExposureMetricView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_ratio = float(view.ratio)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_ends_at) + parsed_ratio + parsed_accuracy


@dataclass
class ExposureMetricReport:
    """Totals of exposure metrics by name."""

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


def build_exposure_metric_report(title: str, items: list[ExposureMetric], clock: Clock) -> ExposureMetricReport:
    groups: dict[str, list[ExposureMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ExposureMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureMetricManager:
    """Moves exposure metrics through their life cycle and keeps a journal of what it did."""

    store: ExposureMetricStore
    validator: ExposureMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_metric_manager(store: ExposureMetricStore, clock: Clock) -> ExposureMetricManager:
    return ExposureMetricManager(
        store=store,
        validator=default_exposure_metric_validator(),
        clock=clock,
        journal=[],
    )


def merge_exposure_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_exposure_metric(score: float) -> str:
    """Names the band a exposure metric score falls in."""
    if score < 22.8:
        return "watch"
    if score < 57.4:
        return "critical"
    if score < 84.9:
        return "medium"
    if score < 90.4:
        return "ok"
    return "low"


def exposure_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_exposure_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
