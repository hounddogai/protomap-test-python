"""Legacy topic metrics: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.slot.consumer_lag_slot import ConsumerLagSlot
from acme_data.domains.streaming.consumer_lag.slot.seasonal_consumer_lag_claim import (
    normalize_seasonal_consumer_lag_claim_code,
)
from acme_data.domains.streaming.topic.topic_quota.topic_rule import TopicRule, topic_rule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyTopicMetricStatus(StrEnum):
    """Where a legacy topic metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyTopicMetric:
    """One legacy topic metric, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    description: str
    rate: float
    category: str
    retries: int
    revision: int
    status: LegacyTopicMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTopicMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyTopicMetricStatus) -> bool:
        match self.status:
            case LegacyTopicMetricStatus.OPEN:
                match next_:
                    case LegacyTopicMetricStatus.RESOLVED | LegacyTopicMetricStatus.ARCHIVED:
                        return True
                return False
            case LegacyTopicMetricStatus.IN_REVIEW:
                match next_:
                    case LegacyTopicMetricStatus.RESOLVED:
                        return True
                return False
            case LegacyTopicMetricStatus.RESOLVED:
                match next_:
                    case LegacyTopicMetricStatus.REOPENED | LegacyTopicMetricStatus.ARCHIVED:
                        return True
                return False
            case LegacyTopicMetricStatus.REOPENED:
                match next_:
                    case LegacyTopicMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTopicMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy topic metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.retries) - self.rate, 2)

    def copy(self) -> LegacyTopicMetric:
        return LegacyTopicMetric(
            code=self.code,
            title=self.title,
            amount=self.amount,
            description=self.description,
            rate=self.rate,
            category=self.category,
            retries=self.retries,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_topic_metric(code: str, title: str) -> LegacyTopicMetric:
    """Starts a legacy topic metric in status open."""
    return LegacyTopicMetric(
        code=code,
        title=title,
        amount=0.0,
        description="",
        rate=0.0,
        category="",
        retries=0,
        revision=0,
        status=LegacyTopicMetricStatus.OPEN,
    )


class LegacyTopicMetricRule(Protocol):
    """A rule a legacy topic metric must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTopicMetric) -> list[str]: ...


@dataclass
class LegacyTopicMetricDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyTopicMetric) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTopicMetricAmountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTopicMetric) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTopicMetricTitleLengthRule:
    max_length: int

    def check(self, item: LegacyTopicMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTopicMetricRequiredCategoryRule:
    message: str

    def check(self, item: LegacyTopicMetric) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTopicMetricAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: LegacyTopicMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is not allowed"]
        return []


@dataclass
class LegacyTopicMetricValidator:
    """Runs every rule of a legacy topic metric."""

    rules: list[LegacyTopicMetricRule]

    def validate(self, item: LegacyTopicMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTopicMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTopicMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_topic_metric_validator() -> LegacyTopicMetricValidator:
    return LegacyTopicMetricValidator(
        rules=[LegacyTopicMetricDescriptionLengthRule(max_length=16), LegacyTopicMetricAmountRangeRule(min=6.6, max=676.2), LegacyTopicMetricTitleLengthRule(max_length=3600), LegacyTopicMetricRequiredCategoryRule(message="legacy topic metric needs this field"), LegacyTopicMetricAllowedCategoryRule(allowed=["regional"])],
    )


class LegacyTopicMetricStore(Protocol):
    """Keeps legacy topic metrics by code."""

    def find(self, code: str) -> LegacyTopicMetric | None: ...

    def save(self, item: LegacyTopicMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTopicMetric]: ...


@dataclass
class MemoryLegacyTopicMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTopicMetric]
    order: list[str]

    def find(self, code: str) -> LegacyTopicMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTopicMetric) -> None:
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

    def list(self) -> list[LegacyTopicMetric]:
        out: list[LegacyTopicMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_topic_metric_store() -> LegacyTopicMetricStore:
    return MemoryLegacyTopicMetricStore(items={}, order=[])


@dataclass
class CachedLegacyTopicMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTopicMetricStore
    entries: dict[str, LegacyTopicMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTopicMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTopicMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTopicMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTopicMetric]:
        return self.inner.list()


def new_cached_legacy_topic_metric_store(
    inner: MemoryLegacyTopicMetricStore,
    ttl: int,
    clock: Clock,
) -> LegacyTopicMetricStore:
    return CachedLegacyTopicMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyTopicMetricQuery:
    """Selects legacy topic metrics. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTopicMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTopicMetric]) -> list[LegacyTopicMetric]:
        matched: list[LegacyTopicMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_topic_metrics(
    store: LegacyTopicMetricStore,
    query: LegacyTopicMetricQuery,
) -> list[LegacyTopicMetric]:
    return query.apply(store.list())


class LegacyTopicMetricStep(Protocol):
    """One step of the legacy topic metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTopicMetric, value: float) -> float: ...


@dataclass
class RoundingLegacyTopicMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyTopicMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyTopicMetricRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LegacyTopicMetric, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class CategoryLegacyTopicMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyTopicMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLegacyTopicMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyTopicMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyTopicMetricEngine:
    """Runs the legacy topic metric steps in order and keeps a trace of each."""

    steps: list[LegacyTopicMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyTopicMetric) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyTopicMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_topic_metric_engine(flags: Registry) -> LegacyTopicMetricEngine:
    return LegacyTopicMetricEngine(
        steps=[RoundingLegacyTopicMetricAdjuster(step=0.5), LegacyTopicMetricRetriesOffsetAdjuster(weight=0.15), CategoryLegacyTopicMetricAdjuster(factors={"retail": 0.94}), FlaggedLegacyTopicMetricAdjuster(flags=flags, flag="legacy-topic-metric-adaptive", percent=3.8)],
        trace=[],
        floor=4.2,
        ceiling=97902.7,
    )


@dataclass
class LegacyTopicMetricView:
    """How screens and exports show a legacy topic metric."""

    code_text: str
    title: str
    amount: str
    description_text: str
    rate: str
    category: str
    retries: str
    revision: str
    status_label: str


def to_legacy_topic_metric_view(item: LegacyTopicMetric) -> LegacyTopicMetricView:
    return LegacyTopicMetricView(
        code_text=truncate(item.code, 40),
        title=item.title,
        amount=format(item.amount, ".2f"),
        description_text=item.description,
        rate=format(item.rate, ".2f"),
        category=item.category,
        retries=str(item.retries),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_topic_metric_views(items: list[LegacyTopicMetric]) -> list[LegacyTopicMetricView]:
    views: list[LegacyTopicMetricView] = []
    for item in items:
        views.append(to_legacy_topic_metric_view(item))
    return views


def sum_legacy_topic_metric_view(view: LegacyTopicMetricView) -> float:
    parsed_amount = float(view.amount)
    parsed_rate = float(view.rate)
    parsed_retries = int(view.retries)
    return parsed_amount + parsed_rate + float(parsed_retries)


@dataclass
class LegacyTopicMetricDesk:
    """Moves legacy topic metrics through their life cycle and keeps a journal of what it did."""

    store: LegacyTopicMetricStore
    validator: LegacyTopicMetricValidator
    clock: Clock
    journal: list[str]
    engine: LegacyTopicMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy topic metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTopicMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy topic metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTopicMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy topic metric {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_topic_metric_desk(
    store: LegacyTopicMetricStore,
    clock: Clock,
    flags: Registry,
) -> LegacyTopicMetricDesk:
    return LegacyTopicMetricDesk(
        store=store,
        validator=default_legacy_topic_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_topic_metric_engine(flags),
    )


def probe_legacy_topic_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-topic-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_legacy_topic_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_topic_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_topic_rules_for_metric(items: list[TopicRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_legacy_topic_metrics_from_rule(items: list[TopicRule]) -> list[LegacyTopicMetric]:
    out: list[LegacyTopicMetric] = []
    for item in items:
        derived = new_legacy_topic_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_legacy_topic_metric(item: LegacyTopicMetric) -> float:
    return topic_rule_weight(1, True)


def summarize_consumer_lag_slots_for_metric(items: list[ConsumerLagSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_legacy_topic_metrics_from_slot(items: list[ConsumerLagSlot]) -> list[LegacyTopicMetric]:
    out: list[LegacyTopicMetric] = []
    for item in items:
        derived = new_legacy_topic_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_legacy_topic_metric(item: LegacyTopicMetric) -> str:
    return normalize_seasonal_consumer_lag_claim_code(item.code)
