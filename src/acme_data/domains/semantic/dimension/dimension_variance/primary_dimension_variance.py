"""Primary dimension variances: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.tier.dimension_record import DimensionRecord
from acme_data.domains.semantic.dimension.tier.dimension_tier import dimension_tier_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDimensionVarianceStatus(StrEnum):
    """Where a primary dimension variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryDimensionVariance:
    """A primary dimension variance as the dimension team keeps it."""

    code: str
    title: str
    amount: float
    segment: str
    name: str
    accuracy: float
    schema_version: int
    external_ref: str
    unit: str
    duration_minutes: int
    status: PrimaryDimensionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionVarianceStatus) -> bool:
        match self.status:
            case PrimaryDimensionVarianceStatus.CREATED:
                match next_:
                    case PrimaryDimensionVarianceStatus.PUBLISHED:
                        return True
                return False
            case PrimaryDimensionVarianceStatus.VALIDATED:
                match next_:
                    case PrimaryDimensionVarianceStatus.RETIRED:
                        return True
                return False
            case PrimaryDimensionVarianceStatus.PUBLISHED:
                match next_:
                    case PrimaryDimensionVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDimensionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_volume(self) -> float:
        return round(float(self.duration_minutes) + self.accuracy, 2)

    def copy(self) -> PrimaryDimensionVariance:
        return PrimaryDimensionVariance(
            code=self.code,
            title=self.title,
            amount=self.amount,
            segment=self.segment,
            name=self.name,
            accuracy=self.accuracy,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_dimension_variance(code: str, title: str) -> PrimaryDimensionVariance:
    """Starts a primary dimension variance in status created."""
    return PrimaryDimensionVariance(
        code=code,
        title=title,
        amount=0.0,
        segment="",
        name="",
        accuracy=0.0,
        schema_version=0,
        external_ref="",
        unit="",
        duration_minutes=0,
        status=PrimaryDimensionVarianceStatus.CREATED,
    )


class PrimaryDimensionVarianceRule(Protocol):
    """A rule a primary dimension variance must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDimensionVariance) -> list[str]: ...


@dataclass
class PrimaryDimensionVarianceSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryDimensionVariance) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryDimensionVarianceNameLengthRule:
    max_length: int

    def check(self, item: PrimaryDimensionVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDimensionVarianceCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryDimensionVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryDimensionVarianceRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryDimensionVariance) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionVarianceValidator:
    """Runs every rule of a primary dimension variance."""

    rules: list[PrimaryDimensionVarianceRule]

    def validate(self, item: PrimaryDimensionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryDimensionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDimensionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dimension_variance_validator() -> PrimaryDimensionVarianceValidator:
    return PrimaryDimensionVarianceValidator(
        rules=[PrimaryDimensionVarianceSchemaVersionRangeRule(min=32, max=80), PrimaryDimensionVarianceNameLengthRule(max_length=3600), PrimaryDimensionVarianceCodePrefixRule(prefix="Q"), PrimaryDimensionVarianceRequiredSegmentRule(message="primary dimension variance needs an entry")],
    )


class PrimaryDimensionVarianceStore(Protocol):
    """Keeps primary dimension variances by code."""

    def find(self, code: str) -> PrimaryDimensionVariance | None: ...

    def save(self, item: PrimaryDimensionVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDimensionVariance]: ...


@dataclass
class MemoryPrimaryDimensionVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDimensionVariance]
    order: list[str]

    def find(self, code: str) -> PrimaryDimensionVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDimensionVariance) -> None:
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

    def list(self) -> list[PrimaryDimensionVariance]:
        out: list[PrimaryDimensionVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_dimension_variance_store() -> PrimaryDimensionVarianceStore:
    return MemoryPrimaryDimensionVarianceStore(items={}, order=[])


@dataclass
class CachedPrimaryDimensionVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDimensionVarianceStore
    entries: dict[str, PrimaryDimensionVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDimensionVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDimensionVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDimensionVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDimensionVariance]:
        return self.inner.list()


def new_cached_primary_dimension_variance_store(
    inner: MemoryPrimaryDimensionVarianceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDimensionVarianceStore:
    return CachedPrimaryDimensionVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDimensionVarianceQuery:
    """Selects primary dimension variances. Empty fields match all."""

    segment: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDimensionVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDimensionVariance]) -> list[PrimaryDimensionVariance]:
        matched: list[PrimaryDimensionVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_dimension_variances(
    store: PrimaryDimensionVarianceStore,
    query: PrimaryDimensionVarianceQuery,
) -> list[PrimaryDimensionVariance]:
    return query.apply(store.list())


@dataclass
class PrimaryDimensionVarianceView:
    """How screens and exports show a primary dimension variance."""

    code: str
    title: str
    amount: str
    segment: str
    name: str
    accuracy: str
    schema_version_text: str
    external_ref: str
    unit: str
    duration_minutes_text: str
    status_label: str


def to_primary_dimension_variance_view(item: PrimaryDimensionVariance) -> PrimaryDimensionVarianceView:
    return PrimaryDimensionVarianceView(
        code=item.code,
        title=truncate(item.title, 40),
        amount=format(item.amount, ".2f"),
        segment=item.segment,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        schema_version_text=str(item.schema_version),
        external_ref=truncate(item.external_ref, 64),
        unit=item.unit,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_primary_dimension_variance_views(
    items: list[PrimaryDimensionVariance],
) -> list[PrimaryDimensionVarianceView]:
    views: list[PrimaryDimensionVarianceView] = []
    for item in items:
        views.append(to_primary_dimension_variance_view(item))
    return views


def sum_primary_dimension_variance_view(view: PrimaryDimensionVarianceView) -> float:
    parsed_amount = float(view.amount)
    parsed_accuracy = float(view.accuracy)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_amount + parsed_accuracy + float(parsed_schema_version)


@dataclass
class PrimaryDimensionVarianceReport:
    """Totals of primary dimension variances by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_dimension_variance_report(
    title: str,
    items: list[PrimaryDimensionVariance],
    clock: Clock,
) -> PrimaryDimensionVarianceReport:
    groups: dict[str, list[PrimaryDimensionVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDimensionVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return PrimaryDimensionVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_dimension_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-dimension-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_dimension_variance_code(code: str) -> str:
    """Puts a primary dimension variance code in its canonical PDV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDV-"):
        return clean
    return f"PDV-{clean.replace(' ', '-')}"


def classify_primary_dimension_variance(score: float) -> str:
    """Names the band a primary dimension variance score falls in."""
    if score < 27.3:
        return "low"
    if score < 30.8:
        return "critical"
    if score < 57.6:
        return "elevated"
    if score < 61.2:
        return "medium"
    return "minimal"


def summarize_dimension_records_for_variance(items: list[DimensionRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_dimension_variances_from_record(items: list[DimensionRecord]) -> list[PrimaryDimensionVariance]:
    out: list[PrimaryDimensionVariance] = []
    for item in items:
        derived = new_primary_dimension_variance(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_primary_dimension_variance(item: PrimaryDimensionVariance) -> str:
    return dimension_tier_bucket(item.adjusted_volume())
