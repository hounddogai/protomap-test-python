"""Throttle metrics: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.notice.legacy_mapping_profile import LegacyMappingProfile
from acme_data.domains.ingestion.mapping.notice.mapping_draft import mapping_draft_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ThrottleMetricStatus(StrEnum):
    """Where a throttle metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleMetric:
    """One throttle metric, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    freshness_hours: int
    score: float
    ceiling: float
    weight: float
    contact_email: str
    expires_at: int
    checksum: str
    segment: str
    status: ThrottleMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleMetricStatus) -> bool:
        match self.status:
            case ThrottleMetricStatus.OPEN:
                match next_:
                    case ThrottleMetricStatus.RESOLVED:
                        return True
                return False
            case ThrottleMetricStatus.IN_REVIEW:
                return next_ == ThrottleMetricStatus.RESOLVED
            case ThrottleMetricStatus.RESOLVED:
                match next_:
                    case ThrottleMetricStatus.REOPENED | ThrottleMetricStatus.ARCHIVED:
                        return True
                return False
            case ThrottleMetricStatus.REOPENED:
                match next_:
                    case ThrottleMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.discount - self.score, 2)

    def copy(self) -> ThrottleMetric:
        return ThrottleMetric(
            code=self.code,
            title=self.title,
            discount=self.discount,
            freshness_hours=self.freshness_hours,
            score=self.score,
            ceiling=self.ceiling,
            weight=self.weight,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            checksum=self.checksum,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_throttle_metric(code: str, title: str) -> ThrottleMetric:
    """Starts a throttle metric in status open."""
    return ThrottleMetric(
        code=code,
        title=title,
        discount=0.0,
        freshness_hours=0,
        score=0.0,
        ceiling=0.0,
        weight=0.0,
        contact_email="",
        expires_at=0,
        checksum="",
        segment="",
        status=ThrottleMetricStatus.OPEN,
    )


class ThrottleMetricRule(Protocol):
    """A rule a throttle metric must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleMetric) -> list[str]: ...


@dataclass
class ThrottleMetricCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleMetric) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ThrottleMetricRequiredContactEmailRule:
    message: str

    def check(self, item: ThrottleMetric) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleMetricDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleMetric) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ThrottleMetricRequiredCodeRule:
    message: str

    def check(self, item: ThrottleMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleMetricRequiredTitleRule:
    message: str

    def check(self, item: ThrottleMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleMetricValidator:
    """Runs every rule of a throttle metric."""

    rules: list[ThrottleMetricRule]

    def validate(self, item: ThrottleMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_metric_validator() -> ThrottleMetricValidator:
    return ThrottleMetricValidator(
        rules=[ThrottleMetricCeilingRangeRule(min=8.7, max=2485.7), ThrottleMetricRequiredContactEmailRule(message="throttle metric needs a value"), ThrottleMetricDiscountRangeRule(min=2.8, max=3499.3), ThrottleMetricRequiredCodeRule(message="throttle metric needs an entry"), ThrottleMetricRequiredTitleRule(message="throttle metric needs this field")],
    )


class ThrottleMetricStore(Protocol):
    """Keeps throttle metrics by code."""

    def find(self, code: str) -> ThrottleMetric | None: ...

    def save(self, item: ThrottleMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleMetric]: ...


@dataclass
class MemoryThrottleMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleMetric]
    order: list[str]

    def find(self, code: str) -> ThrottleMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleMetric) -> None:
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

    def list(self) -> list[ThrottleMetric]:
        out: list[ThrottleMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_metric_store() -> ThrottleMetricStore:
    return MemoryThrottleMetricStore(items={}, order=[])


@dataclass
class CachedThrottleMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleMetricStore
    entries: dict[str, ThrottleMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleMetric]:
        return self.inner.list()


def new_cached_throttle_metric_store(
    inner: MemoryThrottleMetricStore,
    ttl: int,
    clock: Clock,
) -> ThrottleMetricStore:
    return CachedThrottleMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleMetricQuery:
    """Selects throttle metrics. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleMetric) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleMetric]) -> list[ThrottleMetric]:
        matched: list[ThrottleMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_metrics(store: ThrottleMetricStore, query: ThrottleMetricQuery) -> list[ThrottleMetric]:
    return query.apply(store.list())


class ThrottleMetricModifier(Protocol):
    """One step of the throttle metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleMetric, value: float) -> float: ...


@dataclass
class PercentThrottleMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumThrottleMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredThrottleMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentThrottleMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ThrottleMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleMetricEngine:
    """Runs the throttle metric steps in order and keeps a trace of each."""

    steps: list[ThrottleMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleMetric) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ThrottleMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_metric_engine() -> ThrottleMetricEngine:
    return ThrottleMetricEngine(
        steps=[PercentThrottleMetricAdjuster(percent=12.9), MinimumThrottleMetricAdjuster(minimum=28.5), TieredThrottleMetricAdjuster(bounds=[2963.0, 3546.0], rates=[0.92, 0.86]), SegmentThrottleMetricAdjuster(factors={"retail": 1.26})],
        trace=[],
        floor=1.4,
        ceiling=97859.9,
    )


@dataclass
class ThrottleMetricView:
    """How screens and exports show a throttle metric."""

    code: str
    title: str
    discount: str
    freshness_hours: str
    score: str
    ceiling: str
    weight: str
    contact_email: str
    expires_at: str
    checksum_text: str
    segment: str
    status_label: str


def to_throttle_metric_view(item: ThrottleMetric) -> ThrottleMetricView:
    return ThrottleMetricView(
        code=item.code,
        title=truncate(item.title, 80),
        discount=format(item.discount, ".2f"),
        freshness_hours=str(item.freshness_hours),
        score=format(item.score, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        weight=format(item.weight, ".2f"),
        contact_email=item.contact_email,
        expires_at=str(item.expires_at),
        checksum_text=item.checksum,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_throttle_metric_views(items: list[ThrottleMetric]) -> list[ThrottleMetricView]:
    views: list[ThrottleMetricView] = []
    for item in items:
        views.append(to_throttle_metric_view(item))
    return views


def sum_throttle_metric_view(view: ThrottleMetricView) -> float:
    parsed_discount = float(view.discount)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_score = float(view.score)
    return parsed_discount + float(parsed_freshness_hours) + parsed_score


@dataclass
class ThrottleMetricDesk:
    """Moves throttle metrics through their life cycle and keeps a journal of what it did."""

    store: ThrottleMetricStore
    validator: ThrottleMetricValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle metric {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_throttle_metric_desk(store: ThrottleMetricStore, clock: Clock) -> ThrottleMetricDesk:
    return ThrottleMetricDesk(
        store=store,
        validator=default_throttle_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_metric_engine(),
    )


def classify_throttle_metric(score: float) -> str:
    """Names the band a throttle metric score falls in."""
    if score < 38.5:
        return "ok"
    if score < 58.4:
        return "elevated"
    if score < 86.2:
        return "low"
    return "medium"


def merge_throttle_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_mapping_profiles_for_metric(items: list[LegacyMappingProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_throttle_metrics_from_profile(items: list[LegacyMappingProfile]) -> list[ThrottleMetric]:
    out: list[ThrottleMetric] = []
    for item in items:
        derived = new_throttle_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_throttle_metric(item: ThrottleMetric) -> float:
    return mapping_draft_weight(9, True)
