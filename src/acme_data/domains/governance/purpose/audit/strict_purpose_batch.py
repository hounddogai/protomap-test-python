"""Strict purpose batches: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictPurposeBatchStatus(StrEnum):
    """Where a strict purpose batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictPurposeBatch:
    """A strict purpose batch as the purpose team keeps it."""

    code: str
    title: str
    feature_name: str
    updated_at: int
    label: str
    country: str
    priority: int
    sample_rate: float
    locale: str
    status: StrictPurposeBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictPurposeBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictPurposeBatchStatus) -> bool:
        match self.status:
            case StrictPurposeBatchStatus.OPEN:
                return next_ == StrictPurposeBatchStatus.RESOLVED or next_ == StrictPurposeBatchStatus.REOPENED
            case StrictPurposeBatchStatus.IN_REVIEW:
                match next_:
                    case StrictPurposeBatchStatus.RESOLVED | StrictPurposeBatchStatus.ARCHIVED:
                        return True
                return False
            case StrictPurposeBatchStatus.RESOLVED:
                match next_:
                    case StrictPurposeBatchStatus.REOPENED | StrictPurposeBatchStatus.ARCHIVED:
                        return True
                return False
            case StrictPurposeBatchStatus.REOPENED:
                return next_ == StrictPurposeBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictPurposeBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict purpose batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.priority) + self.sample_rate, 2)

    def copy(self) -> StrictPurposeBatch:
        return StrictPurposeBatch(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            updated_at=self.updated_at,
            label=self.label,
            country=self.country,
            priority=self.priority,
            sample_rate=self.sample_rate,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_purpose_batch(code: str, title: str) -> StrictPurposeBatch:
    """Starts a strict purpose batch in status open."""
    return StrictPurposeBatch(
        code=code,
        title=title,
        feature_name="",
        updated_at=0,
        label="",
        country="",
        priority=0,
        sample_rate=0.0,
        locale="",
        status=StrictPurposeBatchStatus.OPEN,
    )


class StrictPurposeBatchRule(Protocol):
    """A rule a strict purpose batch must pass. Check returns its problems, or none."""

    def check(self, item: StrictPurposeBatch) -> list[str]: ...


@dataclass
class StrictPurposeBatchFeatureNameLengthRule:
    max_length: int

    def check(self, item: StrictPurposeBatch) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPurposeBatchAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: StrictPurposeBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is above maximum"]
        return []


@dataclass
class StrictPurposeBatchRequiredCodeRule:
    message: str

    def check(self, item: StrictPurposeBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictPurposeBatchValidator:
    """Runs every rule of a strict purpose batch."""

    rules: list[StrictPurposeBatchRule]

    def validate(self, item: StrictPurposeBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictPurposeBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictPurposeBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_purpose_batch_validator() -> StrictPurposeBatchValidator:
    return StrictPurposeBatchValidator(
        rules=[StrictPurposeBatchFeatureNameLengthRule(max_length=80), StrictPurposeBatchAllowedLocaleRule(allowed=[]), StrictPurposeBatchRequiredCodeRule(message="strict purpose batch needs an entry")],
    )


class StrictPurposeBatchStore(Protocol):
    """Keeps strict purpose batches by code."""

    def find(self, code: str) -> StrictPurposeBatch | None: ...

    def save(self, item: StrictPurposeBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictPurposeBatch]: ...


@dataclass
class MemoryStrictPurposeBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictPurposeBatch]
    order: list[str]

    def find(self, code: str) -> StrictPurposeBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictPurposeBatch) -> None:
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

    def list(self) -> list[StrictPurposeBatch]:
        out: list[StrictPurposeBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_purpose_batch_store() -> StrictPurposeBatchStore:
    return MemoryStrictPurposeBatchStore(items={}, order=[])


@dataclass
class CachedStrictPurposeBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictPurposeBatchStore
    entries: dict[str, StrictPurposeBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictPurposeBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictPurposeBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictPurposeBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictPurposeBatch]:
        return self.inner.list()


def new_cached_strict_purpose_batch_store(
    inner: MemoryStrictPurposeBatchStore,
    ttl: int,
    clock: Clock,
) -> StrictPurposeBatchStore:
    return CachedStrictPurposeBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictPurposeBatchQuery:
    """Selects strict purpose batches. Empty fields match all."""

    country: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictPurposeBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictPurposeBatch]) -> list[StrictPurposeBatch]:
        matched: list[StrictPurposeBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_purpose_batches(
    store: StrictPurposeBatchStore,
    query: StrictPurposeBatchQuery,
) -> list[StrictPurposeBatch]:
    return query.apply(store.list())


class StrictPurposeBatchFactor(Protocol):
    """One step of the strict purpose batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictPurposeBatch, value: float) -> float: ...


@dataclass
class CountryStrictPurposeBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: StrictPurposeBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictPurposeBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictPurposeBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictPurposeBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictPurposeBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictPurposeBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictPurposeBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictPurposeBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictPurposeBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictPurposeBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictPurposeBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictPurposeBatchEngine:
    """Runs the strict purpose batch steps in order and keeps a trace of each."""

    steps: list[StrictPurposeBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictPurposeBatch) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictPurposeBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_purpose_batch_engine() -> StrictPurposeBatchEngine:
    return StrictPurposeBatchEngine(
        steps=[CountryStrictPurposeBatchAdjuster(factors={"north": 1.38, "retail": 0.73, "central": 1.15}), CapStrictPurposeBatchAdjuster(cap=30947.0), MinimumStrictPurposeBatchAdjuster(minimum=5.4), PercentStrictPurposeBatchAdjuster(percent=-9.1), TieredStrictPurposeBatchAdjuster(bounds=[39.0, 562.0, 2803.0, 3038.0], rates=[0.95, 0.81, 0.87, 0.91]), RoundingStrictPurposeBatchAdjuster(step=0.05)],
        trace=[],
        floor=4.8,
        ceiling=2090.8,
    )


@dataclass
class StrictPurposeBatchView:
    """How screens and exports show a strict purpose batch."""

    code_text: str
    title_text: str
    feature_name: str
    updated_at: str
    label_text: str
    country: str
    priority: str
    sample_rate: str
    locale_text: str
    status_label: str


def to_strict_purpose_batch_view(item: StrictPurposeBatch) -> StrictPurposeBatchView:
    return StrictPurposeBatchView(
        code_text=item.code,
        title_text=item.title,
        feature_name=item.feature_name,
        updated_at=str(item.updated_at),
        label_text=item.label,
        country=truncate(item.country, 64),
        priority=str(item.priority),
        sample_rate=format(item.sample_rate, ".2f"),
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_strict_purpose_batch_views(items: list[StrictPurposeBatch]) -> list[StrictPurposeBatchView]:
    views: list[StrictPurposeBatchView] = []
    for item in items:
        views.append(to_strict_purpose_batch_view(item))
    return views


def sum_strict_purpose_batch_view(view: StrictPurposeBatchView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_priority = int(view.priority)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_updated_at) + float(parsed_priority) + parsed_sample_rate


@dataclass
class StrictPurposeBatchReport:
    """Totals of strict purpose batches by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_strict_purpose_batch_report(
    title: str,
    items: list[StrictPurposeBatch],
    clock: Clock,
) -> StrictPurposeBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return StrictPurposeBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_purpose_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_purpose_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_purpose_batch(score: float) -> str:
    """Names the band a strict purpose batch score falls in."""
    if score < 29.3:
        return "minimal"
    if score < 94.5:
        return "watch"
    if score < 99.6:
        return "elevated"
    return "ok"


def normalize_strict_purpose_batch_code(code: str) -> str:
    """Puts a strict purpose batch code in its canonical SPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPB-"):
        return clean
    return f"SPB-{clean.replace(' ', '-')}"
