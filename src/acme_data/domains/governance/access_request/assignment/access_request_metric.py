"""Access request metrics: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AccessRequestMetricStatus(StrEnum):
    """Where a access request metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestMetric:
    """A access request metric as the access request team keeps it."""

    code: str
    title: str
    threshold: float
    watermark: int
    segment: str
    floor_value: float
    approved: bool
    window_days: int
    tags: list[str]
    status: AccessRequestMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestMetricStatus) -> bool:
        match self.status:
            case AccessRequestMetricStatus.CREATED:
                match next_:
                    case AccessRequestMetricStatus.VALIDATED | AccessRequestMetricStatus.PUBLISHED:
                        return True
                return False
            case AccessRequestMetricStatus.VALIDATED:
                match next_:
                    case AccessRequestMetricStatus.PUBLISHED | AccessRequestMetricStatus.RETIRED:
                        return True
                return False
            case AccessRequestMetricStatus.PUBLISHED:
                return next_ == AccessRequestMetricStatus.RETIRED
        return False

    def move_to(self, next_: AccessRequestMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.floor_value * float(self.window_days), 2)

    def copy(self) -> AccessRequestMetric:
        return AccessRequestMetric(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            watermark=self.watermark,
            segment=self.segment,
            floor_value=self.floor_value,
            approved=self.approved,
            window_days=self.window_days,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_access_request_metric(code: str, title: str) -> AccessRequestMetric:
    """Starts a access request metric in status created."""
    return AccessRequestMetric(
        code=code,
        title=title,
        threshold=0.0,
        watermark=0,
        segment="",
        floor_value=0.0,
        approved=False,
        window_days=0,
        tags=[],
        status=AccessRequestMetricStatus.CREATED,
    )


class AccessRequestMetricRule(Protocol):
    """A rule a access request metric must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestMetric) -> list[str]: ...


@dataclass
class AccessRequestMetricSegmentLengthRule:
    max_length: int

    def check(self, item: AccessRequestMetric) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AccessRequestMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class AccessRequestMetricWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestMetric) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestMetricRequiredSegmentRule:
    message: str

    def check(self, item: AccessRequestMetric) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestMetricWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestMetric) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestMetricValidator:
    """Runs every rule of a access request metric."""

    rules: list[AccessRequestMetricRule]

    def validate(self, item: AccessRequestMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_metric_validator() -> AccessRequestMetricValidator:
    return AccessRequestMetricValidator(
        rules=[AccessRequestMetricSegmentLengthRule(max_length=255), AccessRequestMetricAllowedCodeRule(allowed=["tiered"]), AccessRequestMetricWindowDaysRangeRule(min=32, max=255), AccessRequestMetricRequiredSegmentRule(message="access request metric needs an entry"), AccessRequestMetricWatermarkRangeRule(min=64, max=1000)],
    )


class AccessRequestMetricStore(Protocol):
    """Keeps access request metrics by code."""

    def find(self, code: str) -> AccessRequestMetric | None: ...

    def save(self, item: AccessRequestMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestMetric]: ...


@dataclass
class MemoryAccessRequestMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestMetric]
    order: list[str]

    def find(self, code: str) -> AccessRequestMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestMetric) -> None:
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

    def list(self) -> list[AccessRequestMetric]:
        out: list[AccessRequestMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_metric_store() -> AccessRequestMetricStore:
    return MemoryAccessRequestMetricStore(items={}, order=[])


@dataclass
class CachedAccessRequestMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestMetricStore
    entries: dict[str, AccessRequestMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestMetric]:
        return self.inner.list()


def new_cached_access_request_metric_store(
    inner: MemoryAccessRequestMetricStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestMetricStore:
    return CachedAccessRequestMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestMetricQuery:
    """Selects access request metrics. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestMetric) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestMetric]) -> list[AccessRequestMetric]:
        matched: list[AccessRequestMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_metrics(
    store: AccessRequestMetricStore,
    query: AccessRequestMetricQuery,
) -> list[AccessRequestMetric]:
    return query.apply(store.list())


class AccessRequestMetricStep(Protocol):
    """One step of the access request metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestMetric, value: float) -> float: ...


@dataclass
class TieredAccessRequestMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAccessRequestMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAccessRequestMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentAccessRequestMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AccessRequestMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AccessRequestMetricEngine:
    """Runs the access request metric steps in order and keeps a trace of each."""

    steps: list[AccessRequestMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AccessRequestMetric) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[AccessRequestMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_access_request_metric_engine() -> AccessRequestMetricEngine:
    return AccessRequestMetricEngine(
        steps=[TieredAccessRequestMetricAdjuster(bounds=[2834.0, 4832.0], rates=[1.08, 1.1]), PercentAccessRequestMetricAdjuster(percent=-14.3), MinimumAccessRequestMetricAdjuster(minimum=14.3), SegmentAccessRequestMetricAdjuster(factors={"online": 0.71, "west": 0.98, "retail": 0.97})],
        trace=[],
        floor=5.0,
        ceiling=3941.2,
    )


@dataclass
class AccessRequestMetricView:
    """How screens and exports show a access request metric."""

    code: str
    title: str
    threshold: str
    watermark: str
    segment: str
    floor_value: str
    approved: str
    window_days: str
    status_label: str


def to_access_request_metric_view(item: AccessRequestMetric) -> AccessRequestMetricView:
    return AccessRequestMetricView(
        code=item.code,
        title=truncate(item.title, 80),
        threshold=format(item.threshold, ".2f"),
        watermark=str(item.watermark),
        segment=truncate(item.segment, 80),
        floor_value=format(item.floor_value, ".2f"),
        approved=f"{item.approved}",
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_metric_views(items: list[AccessRequestMetric]) -> list[AccessRequestMetricView]:
    views: list[AccessRequestMetricView] = []
    for item in items:
        views.append(to_access_request_metric_view(item))
    return views


def sum_access_request_metric_view(view: AccessRequestMetricView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_watermark = int(view.watermark)
    parsed_floor_value = float(view.floor_value)
    return parsed_threshold + float(parsed_watermark) + parsed_floor_value


@dataclass
class AccessRequestMetricManager:
    """Moves access request metrics through their life cycle and keeps a journal of what it did."""

    store: AccessRequestMetricStore
    validator: AccessRequestMetricValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestMetricStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request metric {code} not found")
        result = self.engine.run(item)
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


def new_access_request_metric_manager(store: AccessRequestMetricStore, clock: Clock) -> AccessRequestMetricManager:
    return AccessRequestMetricManager(
        store=store,
        validator=default_access_request_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_metric_engine(),
    )


def access_request_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71141.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71141.0:
            break
        spent += amount
        accepted += 1
    return accepted


def access_request_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def access_request_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
