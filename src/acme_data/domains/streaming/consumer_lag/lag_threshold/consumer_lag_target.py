"""Consumer lag targets: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagTargetStatus(StrEnum):
    """Where a consumer lag target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsumerLagTarget:
    """A consumer lag target. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    column: str
    amount: float
    window_days: int
    currency: str
    status: ConsumerLagTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagTargetStatus) -> bool:
        match self.status:
            case ConsumerLagTargetStatus.PLANNED:
                return next_ == ConsumerLagTargetStatus.CANCELLED
            case ConsumerLagTargetStatus.SCHEDULED:
                match next_:
                    case ConsumerLagTargetStatus.IN_PROGRESS | ConsumerLagTargetStatus.COMPLETED:
                        return True
                return False
            case ConsumerLagTargetStatus.IN_PROGRESS:
                match next_:
                    case ConsumerLagTargetStatus.COMPLETED | ConsumerLagTargetStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagTargetStatus.COMPLETED:
                match next_:
                    case ConsumerLagTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.freshness_hours) * self.amount, 2)

    def copy(self) -> ConsumerLagTarget:
        return ConsumerLagTarget(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            column=self.column,
            amount=self.amount,
            window_days=self.window_days,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_target(code: str, label: str) -> ConsumerLagTarget:
    """Starts a consumer lag target in status planned."""
    return ConsumerLagTarget(
        code=code,
        label=label,
        freshness_hours=0,
        column="",
        amount=0.0,
        window_days=0,
        currency="",
        status=ConsumerLagTargetStatus.PLANNED,
    )


class ConsumerLagTargetRule(Protocol):
    """A rule a consumer lag target must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagTarget) -> list[str]: ...


@dataclass
class ConsumerLagTargetRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagTargetAmountRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagTarget) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagTargetCurrencyLengthRule:
    max_length: int

    def check(self, item: ConsumerLagTarget) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagTargetAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ConsumerLagTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is expired"]
        return []


@dataclass
class ConsumerLagTargetLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagTargetCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagTargetValidator:
    """Runs every rule of a consumer lag target."""

    rules: list[ConsumerLagTargetRule]

    def validate(self, item: ConsumerLagTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_target_validator() -> ConsumerLagTargetValidator:
    return ConsumerLagTargetValidator(
        rules=[ConsumerLagTargetRequiredCodeRule(message="consumer lag target needs this field"), ConsumerLagTargetAmountRangeRule(min=6.1, max=1882.8), ConsumerLagTargetCurrencyLengthRule(max_length=86400), ConsumerLagTargetAllowedCurrencyRule(allowed=["batched", "fallback"]), ConsumerLagTargetLabelLengthRule(max_length=1000), ConsumerLagTargetCodePrefixRule(prefix="REF")],
    )


class ConsumerLagTargetStore(Protocol):
    """Keeps consumer lag targets by code."""

    def find(self, code: str) -> ConsumerLagTarget | None: ...

    def save(self, item: ConsumerLagTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagTarget]: ...


@dataclass
class MemoryConsumerLagTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagTarget]
    order: list[str]

    def find(self, code: str) -> ConsumerLagTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagTarget) -> None:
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

    def list(self) -> list[ConsumerLagTarget]:
        out: list[ConsumerLagTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_target_store() -> ConsumerLagTargetStore:
    return MemoryConsumerLagTargetStore(items={}, order=[])


@dataclass
class CachedConsumerLagTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagTargetStore
    entries: dict[str, ConsumerLagTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagTarget]:
        return self.inner.list()


def new_cached_consumer_lag_target_store(
    inner: MemoryConsumerLagTargetStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagTargetStore:
    return CachedConsumerLagTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagTargetQuery:
    """Selects consumer lag targets. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagTarget]) -> list[ConsumerLagTarget]:
        matched: list[ConsumerLagTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_targets(
    store: ConsumerLagTargetStore,
    query: ConsumerLagTargetQuery,
) -> list[ConsumerLagTarget]:
    return query.apply(store.list())


@dataclass
class ConsumerLagTargetView:
    """How screens and exports show a consumer lag target."""

    code_text: str
    label: str
    freshness_hours: str
    column: str
    amount: str
    window_days: str
    currency_text: str
    status_label: str


def to_consumer_lag_target_view(item: ConsumerLagTarget) -> ConsumerLagTargetView:
    return ConsumerLagTargetView(
        code_text=item.code,
        label=truncate(item.label, 40),
        freshness_hours=str(item.freshness_hours),
        column=item.column,
        amount=format(item.amount, ".2f"),
        window_days=str(item.window_days),
        currency_text=truncate(item.currency, 120),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_target_views(items: list[ConsumerLagTarget]) -> list[ConsumerLagTargetView]:
    views: list[ConsumerLagTargetView] = []
    for item in items:
        views.append(to_consumer_lag_target_view(item))
    return views


def sum_consumer_lag_target_view(view: ConsumerLagTargetView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_amount = float(view.amount)
    parsed_window_days = int(view.window_days)
    return float(parsed_freshness_hours) + parsed_amount + float(parsed_window_days)


@dataclass
class ConsumerLagTargetReport:
    """Totals of consumer lag targets by label."""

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


def build_consumer_lag_target_report(
    title: str,
    items: list[ConsumerLagTarget],
    clock: Clock,
) -> ConsumerLagTargetReport:
    groups: dict[str, list[ConsumerLagTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return ConsumerLagTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_consumer_lag_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consumer_lag_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
