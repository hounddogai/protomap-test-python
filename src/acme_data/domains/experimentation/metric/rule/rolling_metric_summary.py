"""Rolling metric summaries: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingMetricSummaryStatus(StrEnum):
    """Where a rolling metric summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingMetricSummary:
    """A rolling metric summary as the metric team keeps it."""

    code: str
    name: str
    row_count: int
    source: str
    weight: float
    margin: float
    discount: float
    attempts: int
    freshness_hours: int
    status: RollingMetricSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMetricSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingMetricSummaryStatus) -> bool:
        match self.status:
            case RollingMetricSummaryStatus.OPEN:
                return next_ == RollingMetricSummaryStatus.IN_REVIEW
            case RollingMetricSummaryStatus.IN_REVIEW:
                return next_ == RollingMetricSummaryStatus.ARCHIVED
            case RollingMetricSummaryStatus.RESOLVED:
                match next_:
                    case RollingMetricSummaryStatus.ARCHIVED:
                        return True
                return False
            case RollingMetricSummaryStatus.REOPENED:
                match next_:
                    case RollingMetricSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMetricSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling metric summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.freshness_hours) * float(self.row_count), 2)

    def copy(self) -> RollingMetricSummary:
        return RollingMetricSummary(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            source=self.source,
            weight=self.weight,
            margin=self.margin,
            discount=self.discount,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_metric_summary(code: str, name: str) -> RollingMetricSummary:
    """Starts a rolling metric summary in status open."""
    return RollingMetricSummary(
        code=code,
        name=name,
        row_count=0,
        source="",
        weight=0.0,
        margin=0.0,
        discount=0.0,
        attempts=0,
        freshness_hours=0,
        status=RollingMetricSummaryStatus.OPEN,
    )


class RollingMetricSummaryRule(Protocol):
    """A rule a rolling metric summary must pass. Check returns its problems, or none."""

    def check(self, item: RollingMetricSummary) -> list[str]: ...


@dataclass
class RollingMetricSummarySourceLengthRule:
    max_length: int

    def check(self, item: RollingMetricSummary) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMetricSummaryAllowedSourceRule:
    allowed: list[str]

    def check(self, item: RollingMetricSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is too long"]
        return []


@dataclass
class RollingMetricSummaryRequiredNameRule:
    message: str

    def check(self, item: RollingMetricSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMetricSummaryDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RollingMetricSummary) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class RollingMetricSummaryCodeLengthRule:
    max_length: int

    def check(self, item: RollingMetricSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMetricSummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: RollingMetricSummary) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class RollingMetricSummaryValidator:
    """Runs every rule of a rolling metric summary."""

    rules: list[RollingMetricSummaryRule]

    def validate(self, item: RollingMetricSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMetricSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMetricSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_metric_summary_validator() -> RollingMetricSummaryValidator:
    return RollingMetricSummaryValidator(
        rules=[RollingMetricSummarySourceLengthRule(max_length=120), RollingMetricSummaryAllowedSourceRule(allowed=["global"]), RollingMetricSummaryRequiredNameRule(message="rolling metric summary needs an entry"), RollingMetricSummaryDiscountRangeRule(min=9.5, max=1126.8), RollingMetricSummaryCodeLengthRule(max_length=86400), RollingMetricSummaryWeightRangeRule(min=9.3, max=1082.1)],
    )


class RollingMetricSummaryStore(Protocol):
    """Keeps rolling metric summaries by code."""

    def find(self, code: str) -> RollingMetricSummary | None: ...

    def save(self, item: RollingMetricSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMetricSummary]: ...


@dataclass
class MemoryRollingMetricSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMetricSummary]
    order: list[str]

    def find(self, code: str) -> RollingMetricSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMetricSummary) -> None:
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

    def list(self) -> list[RollingMetricSummary]:
        out: list[RollingMetricSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_metric_summary_store() -> RollingMetricSummaryStore:
    return MemoryRollingMetricSummaryStore(items={}, order=[])


@dataclass
class CachedRollingMetricSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMetricSummaryStore
    entries: dict[str, RollingMetricSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMetricSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMetricSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMetricSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMetricSummary]:
        return self.inner.list()


def new_cached_rolling_metric_summary_store(
    inner: MemoryRollingMetricSummaryStore,
    ttl: int,
    clock: Clock,
) -> RollingMetricSummaryStore:
    return CachedRollingMetricSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMetricSummaryQuery:
    """Selects rolling metric summaries. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMetricSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMetricSummary]) -> list[RollingMetricSummary]:
        matched: list[RollingMetricSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_metric_summaries(
    store: RollingMetricSummaryStore,
    query: RollingMetricSummaryQuery,
) -> list[RollingMetricSummary]:
    return query.apply(store.list())


@dataclass
class RollingMetricSummaryView:
    """How screens and exports show a rolling metric summary."""

    code_text: str
    name: str
    row_count: str
    source_text: str
    weight: str
    margin: str
    discount_text: str
    attempts: str
    freshness_hours: str
    status_label: str


def to_rolling_metric_summary_view(item: RollingMetricSummary) -> RollingMetricSummaryView:
    return RollingMetricSummaryView(
        code_text=item.code,
        name=item.name,
        row_count=str(item.row_count),
        source_text=item.source,
        weight=format(item.weight, ".2f"),
        margin=format(item.margin, ".2f"),
        discount_text=format(item.discount, ".2f"),
        attempts=str(item.attempts),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_metric_summary_views(items: list[RollingMetricSummary]) -> list[RollingMetricSummaryView]:
    views: list[RollingMetricSummaryView] = []
    for item in items:
        views.append(to_rolling_metric_summary_view(item))
    return views


def sum_rolling_metric_summary_view(view: RollingMetricSummaryView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_weight = float(view.weight)
    parsed_margin = float(view.margin)
    return float(parsed_row_count) + parsed_weight + parsed_margin


def rolling_metric_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def rolling_metric_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36575.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36575.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_metric_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-metric-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
