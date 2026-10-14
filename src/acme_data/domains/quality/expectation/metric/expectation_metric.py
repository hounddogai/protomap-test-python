"""Expectation metrics: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.assignment.expectation_exception import ExpectationException
from acme_data.domains.quality.expectation.assignment.expectation_rule import expectation_rule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExpectationMetricStatus(StrEnum):
    """Where a expectation metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExpectationMetric:
    """A expectation metric. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    rate: float
    retries: int
    ratio: float
    version: int
    limit: int
    channel: str
    status: ExpectationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationMetricStatus) -> bool:
        match self.status:
            case ExpectationMetricStatus.REQUESTED:
                return next_ == ExpectationMetricStatus.GRANTED
            case ExpectationMetricStatus.GRANTED:
                match next_:
                    case ExpectationMetricStatus.REVOKED:
                        return True
                return False
            case ExpectationMetricStatus.REVOKED:
                return next_ == ExpectationMetricStatus.EXPIRED
        return False

    def move_to(self, next_: ExpectationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'expectation metric'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.limit) + self.ratio, 2)

    def copy(self) -> ExpectationMetric:
        return ExpectationMetric(
            code=self.code,
            label=self.label,
            discount=self.discount,
            rate=self.rate,
            retries=self.retries,
            ratio=self.ratio,
            version=self.version,
            limit=self.limit,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_expectation_metric(code: str, label: str) -> ExpectationMetric:
    """Starts a expectation metric in status requested."""
    return ExpectationMetric(
        code=code,
        label=label,
        discount=0.0,
        rate=0.0,
        retries=0,
        ratio=0.0,
        version=0,
        limit=0,
        channel="",
        status=ExpectationMetricStatus.REQUESTED,
    )


class ExpectationMetricRule(Protocol):
    """A rule a expectation metric must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationMetric) -> list[str]: ...


@dataclass
class ExpectationMetricChannelLengthRule:
    max_length: int

    def check(self, item: ExpectationMetric) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationMetricCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationMetricRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationMetric) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationMetricLabelLengthRule:
    max_length: int

    def check(self, item: ExpectationMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationMetricValidator:
    """Runs every rule of a expectation metric."""

    rules: list[ExpectationMetricRule]

    def validate(self, item: ExpectationMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_metric_validator() -> ExpectationMetricValidator:
    return ExpectationMetricValidator(
        rules=[ExpectationMetricChannelLengthRule(max_length=32), ExpectationMetricCodePrefixRule(prefix="X"), ExpectationMetricRatioRangeRule(min=7.1, max=3253.3), ExpectationMetricLabelLengthRule(max_length=80)],
    )


class ExpectationMetricStore(Protocol):
    """Keeps expectation metrics by code."""

    def find(self, code: str) -> ExpectationMetric | None: ...

    def save(self, item: ExpectationMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationMetric]: ...


@dataclass
class MemoryExpectationMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationMetric]
    order: list[str]

    def find(self, code: str) -> ExpectationMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationMetric) -> None:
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

    def list(self) -> list[ExpectationMetric]:
        out: list[ExpectationMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_metric_store() -> ExpectationMetricStore:
    return MemoryExpectationMetricStore(items={}, order=[])


@dataclass
class CachedExpectationMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationMetricStore
    entries: dict[str, ExpectationMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationMetric]:
        return self.inner.list()


def new_cached_expectation_metric_store(
    inner: MemoryExpectationMetricStore,
    ttl: int,
    clock: Clock,
) -> ExpectationMetricStore:
    return CachedExpectationMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationMetricQuery:
    """Selects expectation metrics. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationMetric) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationMetric]) -> list[ExpectationMetric]:
        matched: list[ExpectationMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_metrics(
    store: ExpectationMetricStore,
    query: ExpectationMetricQuery,
) -> list[ExpectationMetric]:
    return query.apply(store.list())


class ExpectationMetricStep(Protocol):
    """One step of the expectation metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationMetric, value: float) -> float: ...


@dataclass
class CapExpectationMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExpectationMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelExpectationMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ExpectationMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExpectationMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationMetricEngine:
    """Runs the expectation metric steps in order and keeps a trace of each."""

    steps: list[ExpectationMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationMetric) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_metric_engine() -> ExpectationMetricEngine:
    return ExpectationMetricEngine(
        steps=[CapExpectationMetricAdjuster(cap=23364.0), PercentExpectationMetricAdjuster(percent=23.4), ChannelExpectationMetricAdjuster(factors={"retail": 0.77, "south": 0.87, "east": 1.1}), RoundingExpectationMetricAdjuster(step=0.1)],
        trace=[],
        floor=4.7,
        ceiling=87132.0,
    )


@dataclass
class ExpectationMetricView:
    """How screens and exports show a expectation metric."""

    code: str
    label_text: str
    discount: str
    rate: str
    retries: str
    ratio_text: str
    version: str
    limit: str
    channel_text: str
    status_label: str


def to_expectation_metric_view(item: ExpectationMetric) -> ExpectationMetricView:
    return ExpectationMetricView(
        code=item.code,
        label_text=truncate(item.label, 80),
        discount=format(item.discount, ".2f"),
        rate=format(item.rate, ".2f"),
        retries=str(item.retries),
        ratio_text=format(item.ratio, ".2f"),
        version=str(item.version),
        limit=str(item.limit),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_expectation_metric_views(items: list[ExpectationMetric]) -> list[ExpectationMetricView]:
    views: list[ExpectationMetricView] = []
    for item in items:
        views.append(to_expectation_metric_view(item))
    return views


def sum_expectation_metric_view(view: ExpectationMetricView) -> float:
    parsed_discount = float(view.discount)
    parsed_rate = float(view.rate)
    parsed_retries = int(view.retries)
    return parsed_discount + parsed_rate + float(parsed_retries)


def expectation_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7663.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7663.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_expectation_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_expectation_exceptions_for_metric(items: list[ExpectationException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_expectation_metrics_from_exception(items: list[ExpectationException]) -> list[ExpectationMetric]:
    out: list[ExpectationMetric] = []
    for item in items:
        derived = new_expectation_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_expectation_metric(item: ExpectationMetric) -> str:
    return expectation_rule_bucket(item.projected_value())
