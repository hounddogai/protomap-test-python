"""Strict dimension variances: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictDimensionVarianceStatus(StrEnum):
    """Where a strict dimension variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictDimensionVariance:
    """A strict dimension variance. Its code is unique within a tenant."""

    code: str
    title: str
    retries: int
    freshness_hours: int
    attributes: dict[str, str]
    schema_version: int
    summary: str
    feature_name: str
    notes: str
    phone: str
    status: StrictDimensionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDimensionVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictDimensionVarianceStatus) -> bool:
        match self.status:
            case StrictDimensionVarianceStatus.PLANNED:
                return next_ == StrictDimensionVarianceStatus.SCHEDULED
            case StrictDimensionVarianceStatus.SCHEDULED:
                match next_:
                    case StrictDimensionVarianceStatus.IN_PROGRESS:
                        return True
                return False
            case StrictDimensionVarianceStatus.IN_PROGRESS:
                return next_ == StrictDimensionVarianceStatus.COMPLETED or next_ == StrictDimensionVarianceStatus.CANCELLED
            case StrictDimensionVarianceStatus.COMPLETED:
                return next_ == StrictDimensionVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: StrictDimensionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict dimension variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.schema_version) + float(self.freshness_hours), 2)

    def copy(self) -> StrictDimensionVariance:
        return StrictDimensionVariance(
            code=self.code,
            title=self.title,
            retries=self.retries,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            schema_version=self.schema_version,
            summary=self.summary,
            feature_name=self.feature_name,
            notes=self.notes,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_dimension_variance(code: str, title: str) -> StrictDimensionVariance:
    """Starts a strict dimension variance in status planned."""
    return StrictDimensionVariance(
        code=code,
        title=title,
        retries=0,
        freshness_hours=0,
        attributes={},
        schema_version=0,
        summary="",
        feature_name="",
        notes="",
        phone="",
        status=StrictDimensionVarianceStatus.PLANNED,
    )


class StrictDimensionVarianceRule(Protocol):
    """A rule a strict dimension variance must pass. Check returns its problems, or none."""

    def check(self, item: StrictDimensionVariance) -> list[str]: ...


@dataclass
class StrictDimensionVarianceRequiredFeatureNameRule:
    message: str

    def check(self, item: StrictDimensionVariance) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDimensionVarianceCodePrefixRule:
    prefix: str

    def check(self, item: StrictDimensionVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDimensionVarianceRequiredTitleRule:
    message: str

    def check(self, item: StrictDimensionVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDimensionVarianceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: StrictDimensionVariance) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictDimensionVarianceAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: StrictDimensionVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is expired"]
        return []


@dataclass
class StrictDimensionVarianceValidator:
    """Runs every rule of a strict dimension variance."""

    rules: list[StrictDimensionVarianceRule]

    def validate(self, item: StrictDimensionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDimensionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDimensionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_dimension_variance_validator() -> StrictDimensionVarianceValidator:
    return StrictDimensionVarianceValidator(
        rules=[StrictDimensionVarianceRequiredFeatureNameRule(message="strict dimension variance needs an entry"), StrictDimensionVarianceCodePrefixRule(prefix="REF"), StrictDimensionVarianceRequiredTitleRule(message="strict dimension variance needs this field"), StrictDimensionVarianceFreshnessHoursRangeRule(min=64, max=80), StrictDimensionVarianceAllowedSummaryRule(allowed=["default", "pending", "legacy"])],
    )


class StrictDimensionVarianceStore(Protocol):
    """Keeps strict dimension variances by code."""

    def find(self, code: str) -> StrictDimensionVariance | None: ...

    def save(self, item: StrictDimensionVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDimensionVariance]: ...


@dataclass
class MemoryStrictDimensionVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDimensionVariance]
    order: list[str]

    def find(self, code: str) -> StrictDimensionVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDimensionVariance) -> None:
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

    def list(self) -> list[StrictDimensionVariance]:
        out: list[StrictDimensionVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_dimension_variance_store() -> StrictDimensionVarianceStore:
    return MemoryStrictDimensionVarianceStore(items={}, order=[])


@dataclass
class CachedStrictDimensionVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDimensionVarianceStore
    entries: dict[str, StrictDimensionVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDimensionVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDimensionVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDimensionVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDimensionVariance]:
        return self.inner.list()


def new_cached_strict_dimension_variance_store(
    inner: MemoryStrictDimensionVarianceStore,
    ttl: int,
    clock: Clock,
) -> StrictDimensionVarianceStore:
    return CachedStrictDimensionVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDimensionVarianceQuery:
    """Selects strict dimension variances. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDimensionVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDimensionVariance]) -> list[StrictDimensionVariance]:
        matched: list[StrictDimensionVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_dimension_variances(
    store: StrictDimensionVarianceStore,
    query: StrictDimensionVarianceQuery,
) -> list[StrictDimensionVariance]:
    return query.apply(store.list())


class StrictDimensionVarianceModifier(Protocol):
    """One step of the strict dimension variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDimensionVariance, value: float) -> float: ...


@dataclass
class FlaggedStrictDimensionVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictDimensionVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictDimensionVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictDimensionVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictDimensionVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictDimensionVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictDimensionVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictDimensionVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictDimensionVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictDimensionVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictDimensionVarianceEngine:
    """Runs the strict dimension variance steps in order and keeps a trace of each."""

    steps: list[StrictDimensionVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictDimensionVariance) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictDimensionVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_dimension_variance_engine(flags: Registry) -> StrictDimensionVarianceEngine:
    return StrictDimensionVarianceEngine(
        steps=[FlaggedStrictDimensionVarianceAdjuster(flags=flags, flag="strict-dimension-variance-rolling", percent=0.3), RoundingStrictDimensionVarianceAdjuster(step=0.05), TieredStrictDimensionVarianceAdjuster(bounds=[5480.0, 6887.0], rates=[0.91, 1.0]), MinimumStrictDimensionVarianceAdjuster(minimum=5.1), CapStrictDimensionVarianceAdjuster(cap=1686.0)],
        trace=[],
        floor=1.1,
        ceiling=43125.7,
    )


@dataclass
class StrictDimensionVarianceView:
    """How screens and exports show a strict dimension variance."""

    code: str
    title: str
    retries: str
    freshness_hours_text: str
    schema_version: str
    summary: str
    feature_name: str
    notes_text: str
    phone: str
    status_label: str


def to_strict_dimension_variance_view(item: StrictDimensionVariance) -> StrictDimensionVarianceView:
    return StrictDimensionVarianceView(
        code=truncate(item.code, 120),
        title=item.title,
        retries=str(item.retries),
        freshness_hours_text=str(item.freshness_hours),
        schema_version=str(item.schema_version),
        summary=item.summary,
        feature_name=item.feature_name,
        notes_text=truncate(item.notes, 120),
        phone=truncate(item.phone, 80),
        status_label=f"{item.status}".upper(),
    )


def to_strict_dimension_variance_views(items: list[StrictDimensionVariance]) -> list[StrictDimensionVarianceView]:
    views: list[StrictDimensionVarianceView] = []
    for item in items:
        views.append(to_strict_dimension_variance_view(item))
    return views


def sum_strict_dimension_variance_view(view: StrictDimensionVarianceView) -> float:
    parsed_retries = int(view.retries)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_retries) + float(parsed_freshness_hours) + float(parsed_schema_version)


@dataclass
class StrictDimensionVarianceReport:
    """Totals of strict dimension variances by title."""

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


def build_strict_dimension_variance_report(
    title: str,
    items: list[StrictDimensionVariance],
    clock: Clock,
) -> StrictDimensionVarianceReport:
    groups: dict[str, list[StrictDimensionVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictDimensionVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return StrictDimensionVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_dimension_variance_code(code: str) -> str:
    """Puts a strict dimension variance code in its canonical SDV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDV-"):
        return clean
    return f"SDV-{clean.replace(' ', '-')}"


def classify_strict_dimension_variance(score: float) -> str:
    """Names the band a strict dimension variance score falls in."""
    if score < 28.4:
        return "minimal"
    if score < 45.2:
        return "high"
    return "elevated"
