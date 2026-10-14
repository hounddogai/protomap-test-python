"""Consumer lag exceptions: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagExceptionStatus(StrEnum):
    """Where a consumer lag exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsumerLagException:
    """A consumer lag exception as the consumer lag team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    cost: float
    active: bool
    label: str
    threshold: float
    attempts: int
    status: ConsumerLagExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagExceptionStatus) -> bool:
        match self.status:
            case ConsumerLagExceptionStatus.OPEN:
                return next_ == ConsumerLagExceptionStatus.REOPENED
            case ConsumerLagExceptionStatus.IN_REVIEW:
                match next_:
                    case ConsumerLagExceptionStatus.ARCHIVED:
                        return True
                return False
            case ConsumerLagExceptionStatus.RESOLVED:
                return next_ == ConsumerLagExceptionStatus.REOPENED or next_ == ConsumerLagExceptionStatus.ARCHIVED
            case ConsumerLagExceptionStatus.REOPENED:
                return next_ == ConsumerLagExceptionStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsumerLagExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consumer lag exception'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.cost + self.threshold, 2)

    def copy(self) -> ConsumerLagException:
        return ConsumerLagException(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            cost=self.cost,
            active=self.active,
            label=self.label,
            threshold=self.threshold,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_exception(code: str, title: str) -> ConsumerLagException:
    """Starts a consumer lag exception in status open."""
    return ConsumerLagException(
        code=code,
        title=title,
        attributes={},
        cost=0.0,
        active=False,
        label="",
        threshold=0.0,
        attempts=0,
        status=ConsumerLagExceptionStatus.OPEN,
    )


class ConsumerLagExceptionRule(Protocol):
    """A rule a consumer lag exception must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagException) -> list[str]: ...


@dataclass
class ConsumerLagExceptionRequiredLabelRule:
    message: str

    def check(self, item: ConsumerLagException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagExceptionActiveGuardRule:
    limit: float

    def check(self, item: ConsumerLagException) -> list[str]:
        if item.active and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while active"]
        return []


@dataclass
class ConsumerLagExceptionThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagException) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagExceptionAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ConsumerLagException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class ConsumerLagExceptionValidator:
    """Runs every rule of a consumer lag exception."""

    rules: list[ConsumerLagExceptionRule]

    def validate(self, item: ConsumerLagException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_exception_validator() -> ConsumerLagExceptionValidator:
    return ConsumerLagExceptionValidator(
        rules=[ConsumerLagExceptionRequiredLabelRule(message="consumer lag exception needs this field"), ConsumerLagExceptionCodePrefixRule(prefix="OPS"), ConsumerLagExceptionActiveGuardRule(limit=0.9), ConsumerLagExceptionThresholdRangeRule(min=7.4, max=782.8), ConsumerLagExceptionAllowedTitleRule(allowed=["rolling", "fallback", "adaptive"])],
    )


class ConsumerLagExceptionStore(Protocol):
    """Keeps consumer lag exceptions by code."""

    def find(self, code: str) -> ConsumerLagException | None: ...

    def save(self, item: ConsumerLagException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagException]: ...


@dataclass
class MemoryConsumerLagExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagException]
    order: list[str]

    def find(self, code: str) -> ConsumerLagException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagException) -> None:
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

    def list(self) -> list[ConsumerLagException]:
        out: list[ConsumerLagException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_exception_store() -> ConsumerLagExceptionStore:
    return MemoryConsumerLagExceptionStore(items={}, order=[])


@dataclass
class CachedConsumerLagExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagExceptionStore
    entries: dict[str, ConsumerLagException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagException]:
        return self.inner.list()


def new_cached_consumer_lag_exception_store(
    inner: MemoryConsumerLagExceptionStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagExceptionStore:
    return CachedConsumerLagExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagExceptionQuery:
    """Selects consumer lag exceptions. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagException]) -> list[ConsumerLagException]:
        matched: list[ConsumerLagException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_exceptions(
    store: ConsumerLagExceptionStore,
    query: ConsumerLagExceptionQuery,
) -> list[ConsumerLagException]:
    return query.apply(store.list())


class ConsumerLagExceptionFactor(Protocol):
    """One step of the consumer lag exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagException, value: float) -> float: ...


@dataclass
class TieredConsumerLagExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleConsumerLagExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ConsumerLagException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsumerLagExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConsumerLagExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagExceptionEngine:
    """Runs the consumer lag exception steps in order and keeps a trace of each."""

    steps: list[ConsumerLagExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagException) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ConsumerLagException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_exception_engine() -> ConsumerLagExceptionEngine:
    return ConsumerLagExceptionEngine(
        steps=[TieredConsumerLagExceptionAdjuster(bounds=[93.0, 715.0, 4268.0, 7629.0], rates=[0.81, 1.03, 1.07, 1.0]), TitleConsumerLagExceptionAdjuster(factors={"east": 1.39, "retail": 1.3, "west": 1.08}), CapConsumerLagExceptionAdjuster(cap=6811.0), PercentConsumerLagExceptionAdjuster(percent=-11.0)],
        trace=[],
        floor=1.0,
        ceiling=28953.6,
    )


@dataclass
class ConsumerLagExceptionView:
    """How screens and exports show a consumer lag exception."""

    code_text: str
    title: str
    cost_text: str
    active: str
    label_text: str
    threshold: str
    attempts: str
    status_label: str


def to_consumer_lag_exception_view(item: ConsumerLagException) -> ConsumerLagExceptionView:
    return ConsumerLagExceptionView(
        code_text=truncate(item.code, 80),
        title=item.title,
        cost_text=format(item.cost, ".2f"),
        active=f"{item.active}",
        label_text=item.label,
        threshold=format(item.threshold, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_exception_views(items: list[ConsumerLagException]) -> list[ConsumerLagExceptionView]:
    views: list[ConsumerLagExceptionView] = []
    for item in items:
        views.append(to_consumer_lag_exception_view(item))
    return views


def sum_consumer_lag_exception_view(view: ConsumerLagExceptionView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_threshold = float(view.threshold)
    parsed_attempts = int(view.attempts)
    return parsed_cost + parsed_threshold + float(parsed_attempts)


@dataclass
class ConsumerLagExceptionReport:
    """Totals of consumer lag exceptions by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_consumer_lag_exception_report(
    title: str,
    items: list[ConsumerLagException],
    clock: Clock,
) -> ConsumerLagExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_consumer_lag_exception(score: float) -> str:
    """Names the band a consumer lag exception score falls in."""
    if score < 2.6:
        return "high"
    if score < 68.0:
        return "minimal"
    if score < 97.7:
        return "ok"
    return "low"


def probe_consumer_lag_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
