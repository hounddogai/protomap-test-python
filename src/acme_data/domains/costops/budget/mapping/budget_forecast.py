"""Budget forecasts: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetForecastStatus(StrEnum):
    """Where a budget forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetForecast:
    """A budget forecast as the budget team keeps it."""

    code: str
    title: str
    margin: float
    minimum: float
    channel: str
    feature_name: str
    weight: float
    threshold: float
    status: BudgetForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetForecastStatus) -> bool:
        match self.status:
            case BudgetForecastStatus.PROPOSED:
                return next_ == BudgetForecastStatus.REJECTED or next_ == BudgetForecastStatus.WITHDRAWN
            case BudgetForecastStatus.APPROVED:
                return next_ == BudgetForecastStatus.REJECTED
            case BudgetForecastStatus.REJECTED:
                return next_ == BudgetForecastStatus.WITHDRAWN
        return False

    def move_to(self, next_: BudgetForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(self.margin - self.minimum, 2)

    def copy(self) -> BudgetForecast:
        return BudgetForecast(
            code=self.code,
            title=self.title,
            margin=self.margin,
            minimum=self.minimum,
            channel=self.channel,
            feature_name=self.feature_name,
            weight=self.weight,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_budget_forecast(code: str, title: str) -> BudgetForecast:
    """Starts a budget forecast in status proposed."""
    return BudgetForecast(
        code=code,
        title=title,
        margin=0.0,
        minimum=0.0,
        channel="",
        feature_name="",
        weight=0.0,
        threshold=0.0,
        status=BudgetForecastStatus.PROPOSED,
    )


class BudgetForecastRule(Protocol):
    """A rule a budget forecast must pass. Check returns its problems, or none."""

    def check(self, item: BudgetForecast) -> list[str]: ...


@dataclass
class BudgetForecastMarginRangeRule:
    min: float
    max: float

    def check(self, item: BudgetForecast) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetForecastCodePrefixRule:
    prefix: str

    def check(self, item: BudgetForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetForecastThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BudgetForecast) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class BudgetForecastTitleLengthRule:
    max_length: int

    def check(self, item: BudgetForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetForecastRequiredCodeRule:
    message: str

    def check(self, item: BudgetForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetForecastRequiredTitleRule:
    message: str

    def check(self, item: BudgetForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetForecastValidator:
    """Runs every rule of a budget forecast."""

    rules: list[BudgetForecastRule]

    def validate(self, item: BudgetForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_forecast_validator() -> BudgetForecastValidator:
    return BudgetForecastValidator(
        rules=[BudgetForecastMarginRangeRule(min=0.5, max=2711.5), BudgetForecastCodePrefixRule(prefix="REF"), BudgetForecastThresholdRangeRule(min=5.5, max=2497.5), BudgetForecastTitleLengthRule(max_length=120), BudgetForecastRequiredCodeRule(message="budget forecast needs this field"), BudgetForecastRequiredTitleRule(message="budget forecast needs a value")],
    )


class BudgetForecastStore(Protocol):
    """Keeps budget forecasts by code."""

    def find(self, code: str) -> BudgetForecast | None: ...

    def save(self, item: BudgetForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetForecast]: ...


@dataclass
class MemoryBudgetForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetForecast]
    order: list[str]

    def find(self, code: str) -> BudgetForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetForecast) -> None:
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

    def list(self) -> list[BudgetForecast]:
        out: list[BudgetForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_forecast_store() -> BudgetForecastStore:
    return MemoryBudgetForecastStore(items={}, order=[])


@dataclass
class CachedBudgetForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetForecastStore
    entries: dict[str, BudgetForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetForecast]:
        return self.inner.list()


def new_cached_budget_forecast_store(
    inner: MemoryBudgetForecastStore,
    ttl: int,
    clock: Clock,
) -> BudgetForecastStore:
    return CachedBudgetForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetForecastQuery:
    """Selects budget forecasts. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetForecast) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetForecast]) -> list[BudgetForecast]:
        matched: list[BudgetForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_forecasts(store: BudgetForecastStore, query: BudgetForecastQuery) -> list[BudgetForecast]:
    return query.apply(store.list())


@dataclass
class BudgetForecastView:
    """How screens and exports show a budget forecast."""

    code_text: str
    title: str
    margin_text: str
    minimum_text: str
    channel: str
    feature_name_text: str
    weight: str
    threshold: str
    status_label: str


def to_budget_forecast_view(item: BudgetForecast) -> BudgetForecastView:
    return BudgetForecastView(
        code_text=truncate(item.code, 80),
        title=item.title,
        margin_text=format(item.margin, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        channel=item.channel,
        feature_name_text=item.feature_name,
        weight=format(item.weight, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_budget_forecast_views(items: list[BudgetForecast]) -> list[BudgetForecastView]:
    views: list[BudgetForecastView] = []
    for item in items:
        views.append(to_budget_forecast_view(item))
    return views


def sum_budget_forecast_view(view: BudgetForecastView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_minimum = float(view.minimum_text)
    parsed_weight = float(view.weight)
    return parsed_margin + parsed_minimum + parsed_weight


@dataclass
class BudgetForecastReport:
    """Totals of budget forecasts by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_budget_forecast_report(title: str, items: list[BudgetForecast], clock: Clock) -> BudgetForecastReport:
    groups: dict[str, list[BudgetForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return BudgetForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15168.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15168.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_budget_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def budget_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_budget_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
