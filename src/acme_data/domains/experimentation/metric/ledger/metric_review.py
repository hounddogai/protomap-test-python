"""Metric reviews: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MetricReviewStatus(StrEnum):
    """Where a metric review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MetricReview:
    """A metric review. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    visible: bool
    locale: str
    bytes_scanned: int
    ceiling: float
    accuracy: float
    status: MetricReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MetricReviewStatus) -> bool:
        match self.status:
            case MetricReviewStatus.REQUESTED:
                return next_ == MetricReviewStatus.GRANTED or next_ == MetricReviewStatus.EXPIRED
            case MetricReviewStatus.GRANTED:
                return next_ == MetricReviewStatus.REVOKED or next_ == MetricReviewStatus.EXPIRED
            case MetricReviewStatus.REVOKED:
                return next_ == MetricReviewStatus.EXPIRED
        return False

    def move_to(self, next_: MetricReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric review'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.accuracy, 2)

    def copy(self) -> MetricReview:
        return MetricReview(
            code=self.code,
            label=self.label,
            name=self.name,
            visible=self.visible,
            locale=self.locale,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_metric_review(code: str, label: str) -> MetricReview:
    """Starts a metric review in status requested."""
    return MetricReview(
        code=code,
        label=label,
        name="",
        visible=False,
        locale="",
        bytes_scanned=0,
        ceiling=0.0,
        accuracy=0.0,
        status=MetricReviewStatus.REQUESTED,
    )


class MetricReviewRule(Protocol):
    """A rule a metric review must pass. Check returns its problems, or none."""

    def check(self, item: MetricReview) -> list[str]: ...


@dataclass
class MetricReviewLocaleLengthRule:
    max_length: int

    def check(self, item: MetricReview) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricReviewAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: MetricReview) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class MetricReviewRequiredNameRule:
    message: str

    def check(self, item: MetricReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricReviewCodePrefixRule:
    prefix: str

    def check(self, item: MetricReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricReviewNameLengthRule:
    max_length: int

    def check(self, item: MetricReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricReviewValidator:
    """Runs every rule of a metric review."""

    rules: list[MetricReviewRule]

    def validate(self, item: MetricReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_review_validator() -> MetricReviewValidator:
    return MetricReviewValidator(
        rules=[MetricReviewLocaleLengthRule(max_length=3600), MetricReviewAccuracyRangeRule(min=9.5, max=4997.3), MetricReviewRequiredNameRule(message="metric review needs an entry"), MetricReviewCodePrefixRule(prefix="REF"), MetricReviewNameLengthRule(max_length=1000)],
    )


class MetricReviewStore(Protocol):
    """Keeps metric reviews by code."""

    def find(self, code: str) -> MetricReview | None: ...

    def save(self, item: MetricReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricReview]: ...


@dataclass
class MemoryMetricReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricReview]
    order: list[str]

    def find(self, code: str) -> MetricReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricReview) -> None:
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

    def list(self) -> list[MetricReview]:
        out: list[MetricReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_review_store() -> MetricReviewStore:
    return MemoryMetricReviewStore(items={}, order=[])


@dataclass
class CachedMetricReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricReviewStore
    entries: dict[str, MetricReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricReview]:
        return self.inner.list()


def new_cached_metric_review_store(inner: MemoryMetricReviewStore, ttl: int, clock: Clock) -> MetricReviewStore:
    return CachedMetricReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricReviewQuery:
    """Selects metric reviews. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricReview) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricReview]) -> list[MetricReview]:
        matched: list[MetricReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_reviews(store: MetricReviewStore, query: MetricReviewQuery) -> list[MetricReview]:
    return query.apply(store.list())


class MetricReviewStep(Protocol):
    """One step of the metric review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricReview, value: float) -> float: ...


@dataclass
class LocaleMetricReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: MetricReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMetricReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingMetricReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMetricReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumMetricReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MetricReviewEngine:
    """Runs the metric review steps in order and keeps a trace of each."""

    steps: list[MetricReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricReview) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_review_engine() -> MetricReviewEngine:
    return MetricReviewEngine(
        steps=[LocaleMetricReviewAdjuster(factors={"central": 1.11, "online": 0.71}), CapMetricReviewAdjuster(cap=48063.0), RoundingMetricReviewAdjuster(step=0.05), TieredMetricReviewAdjuster(bounds=[2116.0, 7651.0, 8111.0, 9118.0], rates=[1.06, 1.04, 1.0, 1.04]), MinimumMetricReviewAdjuster(minimum=47.1)],
        trace=[],
        floor=0.8,
        ceiling=61752.6,
    )


@dataclass
class MetricReviewView:
    """How screens and exports show a metric review."""

    code: str
    label: str
    name: str
    visible: str
    locale: str
    bytes_scanned_text: str
    ceiling_text: str
    accuracy: str
    status_label: str


def to_metric_review_view(item: MetricReview) -> MetricReviewView:
    return MetricReviewView(
        code=item.code,
        label=item.label,
        name=truncate(item.name, 64),
        visible=f"{item.visible}",
        locale=item.locale,
        bytes_scanned_text=str(item.bytes_scanned),
        ceiling_text=format(item.ceiling, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_review_views(items: list[MetricReview]) -> list[MetricReviewView]:
    views: list[MetricReviewView] = []
    for item in items:
        views.append(to_metric_review_view(item))
    return views


def sum_metric_review_view(view: MetricReviewView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_ceiling = float(view.ceiling_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_bytes_scanned) + parsed_ceiling + parsed_accuracy


def metric_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48892.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48892.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_metric_review_code(code: str) -> str:
    """Puts a metric review code in its canonical MR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MR-"):
        return clean
    return f"MR-{clean.replace(' ', '-')}"


def classify_metric_review(score: float) -> str:
    """Names the band a metric review score falls in."""
    if score < 4.8:
        return "ok"
    if score < 15.3:
        return "critical"
    if score < 17.6:
        return "elevated"
    if score < 85.7:
        return "medium"
    return "minimal"
