"""Feature view notices: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewNoticeStatus(StrEnum):
    """Where a feature view notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FeatureViewNotice:
    """A feature view notice as the feature view team keeps it."""

    code: str
    label: str
    duration_minutes: int
    budget: float
    maximum: float
    retries: int
    status: FeatureViewNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewNoticeStatus) -> bool:
        match self.status:
            case FeatureViewNoticeStatus.IDLE:
                match next_:
                    case FeatureViewNoticeStatus.WARMING | FeatureViewNoticeStatus.STOPPED:
                        return True
                return False
            case FeatureViewNoticeStatus.WARMING:
                match next_:
                    case FeatureViewNoticeStatus.DRAINING:
                        return True
                return False
            case FeatureViewNoticeStatus.READY:
                match next_:
                    case FeatureViewNoticeStatus.STOPPED:
                        return True
                return False
            case FeatureViewNoticeStatus.DRAINING:
                return next_ == FeatureViewNoticeStatus.STOPPED
        return False

    def move_to(self, next_: FeatureViewNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'feature view notice'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - self.maximum, 2)

    def copy(self) -> FeatureViewNotice:
        return FeatureViewNotice(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            budget=self.budget,
            maximum=self.maximum,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_notice(code: str, label: str) -> FeatureViewNotice:
    """Starts a feature view notice in status idle."""
    return FeatureViewNotice(
        code=code,
        label=label,
        duration_minutes=0,
        budget=0.0,
        maximum=0.0,
        retries=0,
        status=FeatureViewNoticeStatus.IDLE,
    )


class FeatureViewNoticeRule(Protocol):
    """A rule a feature view notice must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewNotice) -> list[str]: ...


@dataclass
class FeatureViewNoticeBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewNotice) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewNoticeCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewNoticeLabelLengthRule:
    max_length: int

    def check(self, item: FeatureViewNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewNoticeAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FeatureViewNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class FeatureViewNoticeMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewNotice) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewNoticeValidator:
    """Runs every rule of a feature view notice."""

    rules: list[FeatureViewNoticeRule]

    def validate(self, item: FeatureViewNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_notice_validator() -> FeatureViewNoticeValidator:
    return FeatureViewNoticeValidator(
        rules=[FeatureViewNoticeBudgetRangeRule(min=4.6, max=1630.8), FeatureViewNoticeCodeLengthRule(max_length=3600), FeatureViewNoticeLabelLengthRule(max_length=16), FeatureViewNoticeAllowedLabelRule(allowed=[]), FeatureViewNoticeMaximumRangeRule(min=6.1, max=1024.1)],
    )


class FeatureViewNoticeStore(Protocol):
    """Keeps feature view notices by code."""

    def find(self, code: str) -> FeatureViewNotice | None: ...

    def save(self, item: FeatureViewNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewNotice]: ...


@dataclass
class MemoryFeatureViewNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewNotice]
    order: list[str]

    def find(self, code: str) -> FeatureViewNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewNotice) -> None:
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

    def list(self) -> list[FeatureViewNotice]:
        out: list[FeatureViewNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_notice_store() -> FeatureViewNoticeStore:
    return MemoryFeatureViewNoticeStore(items={}, order=[])


@dataclass
class CachedFeatureViewNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewNoticeStore
    entries: dict[str, FeatureViewNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewNotice]:
        return self.inner.list()


def new_cached_feature_view_notice_store(
    inner: MemoryFeatureViewNoticeStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewNoticeStore:
    return CachedFeatureViewNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewNoticeQuery:
    """Selects feature view notices. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewNotice]) -> list[FeatureViewNotice]:
        matched: list[FeatureViewNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_notices(
    store: FeatureViewNoticeStore,
    query: FeatureViewNoticeQuery,
) -> list[FeatureViewNotice]:
    return query.apply(store.list())


@dataclass
class FeatureViewNoticeView:
    """How screens and exports show a feature view notice."""

    code: str
    label: str
    duration_minutes: str
    budget: str
    maximum: str
    retries: str
    status_label: str


def to_feature_view_notice_view(item: FeatureViewNotice) -> FeatureViewNoticeView:
    return FeatureViewNoticeView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        budget=format(item.budget, ".2f"),
        maximum=format(item.maximum, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_notice_views(items: list[FeatureViewNotice]) -> list[FeatureViewNoticeView]:
    views: list[FeatureViewNoticeView] = []
    for item in items:
        views.append(to_feature_view_notice_view(item))
    return views


def sum_feature_view_notice_view(view: FeatureViewNoticeView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_budget = float(view.budget)
    parsed_maximum = float(view.maximum)
    return float(parsed_duration_minutes) + parsed_budget + parsed_maximum


@dataclass
class FeatureViewNoticeReport:
    """Totals of feature view notices by label."""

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


def build_feature_view_notice_report(
    title: str,
    items: list[FeatureViewNotice],
    clock: Clock,
) -> FeatureViewNoticeReport:
    groups: dict[str, list[FeatureViewNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return FeatureViewNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_feature_view_notice(score: float) -> str:
    """Names the band a feature view notice score falls in."""
    if score < 67.3:
        return "low"
    if score < 78.5:
        return "critical"
    if score < 95.9:
        return "elevated"
    return "high"


def feature_view_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
