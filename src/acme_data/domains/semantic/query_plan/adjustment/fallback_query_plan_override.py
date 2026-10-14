"""Fallback query plan overrides: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.strict_entry_notice.default_cache_entry_notice import (
    DefaultCacheEntryNotice,
    default_cache_entry_notice_weight,
)
from acme_data.domains.semantic.measure.measure_agreement.capped_measure_agreement import CappedMeasureAgreement
from acme_data.domains.semantic.measure.measure_agreement.scheduled_measure_forecast import (
    scheduled_measure_forecast_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackQueryPlanOverrideStatus(StrEnum):
    """Where a fallback query plan override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackQueryPlanOverride:
    """A fallback query plan override. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    discount: float
    grace_days: int
    notes: str
    status: FallbackQueryPlanOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryPlanOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryPlanOverrideStatus) -> bool:
        match self.status:
            case FallbackQueryPlanOverrideStatus.DRAFT:
                return next_ == FallbackQueryPlanOverrideStatus.PENDING or next_ == FallbackQueryPlanOverrideStatus.SUSPENDED
            case FallbackQueryPlanOverrideStatus.PENDING:
                return next_ == FallbackQueryPlanOverrideStatus.ACTIVE or next_ == FallbackQueryPlanOverrideStatus.SUSPENDED
            case FallbackQueryPlanOverrideStatus.ACTIVE:
                return next_ == FallbackQueryPlanOverrideStatus.SUSPENDED
            case FallbackQueryPlanOverrideStatus.SUSPENDED:
                return next_ == FallbackQueryPlanOverrideStatus.CLOSED
        return False

    def move_to(self, next_: FallbackQueryPlanOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query plan override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) + self.discount, 2)

    def copy(self) -> FallbackQueryPlanOverride:
        return FallbackQueryPlanOverride(
            code=self.code,
            title=self.title,
            country=self.country,
            discount=self.discount,
            grace_days=self.grace_days,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_query_plan_override(code: str, title: str) -> FallbackQueryPlanOverride:
    """Starts a fallback query plan override in status draft."""
    return FallbackQueryPlanOverride(
        code=code,
        title=title,
        country="",
        discount=0.0,
        grace_days=0,
        notes="",
        status=FallbackQueryPlanOverrideStatus.DRAFT,
    )


class FallbackQueryPlanOverrideRule(Protocol):
    """A rule a fallback query plan override must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryPlanOverride) -> list[str]: ...


@dataclass
class FallbackQueryPlanOverrideCodeLengthRule:
    max_length: int

    def check(self, item: FallbackQueryPlanOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryPlanOverrideNotesLengthRule:
    max_length: int

    def check(self, item: FallbackQueryPlanOverride) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryPlanOverrideTitleLengthRule:
    max_length: int

    def check(self, item: FallbackQueryPlanOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryPlanOverrideCountryLengthRule:
    max_length: int

    def check(self, item: FallbackQueryPlanOverride) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryPlanOverrideRequiredNotesRule:
    message: str

    def check(self, item: FallbackQueryPlanOverride) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryPlanOverrideValidator:
    """Runs every rule of a fallback query plan override."""

    rules: list[FallbackQueryPlanOverrideRule]

    def validate(self, item: FallbackQueryPlanOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackQueryPlanOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryPlanOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_plan_override_validator() -> FallbackQueryPlanOverrideValidator:
    return FallbackQueryPlanOverrideValidator(
        rules=[FallbackQueryPlanOverrideCodeLengthRule(max_length=16), FallbackQueryPlanOverrideNotesLengthRule(max_length=86400), FallbackQueryPlanOverrideTitleLengthRule(max_length=120), FallbackQueryPlanOverrideCountryLengthRule(max_length=1000), FallbackQueryPlanOverrideRequiredNotesRule(message="fallback query plan override needs this field")],
    )


class FallbackQueryPlanOverrideStore(Protocol):
    """Keeps fallback query plan overrides by code."""

    def find(self, code: str) -> FallbackQueryPlanOverride | None: ...

    def save(self, item: FallbackQueryPlanOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryPlanOverride]: ...


@dataclass
class MemoryFallbackQueryPlanOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryPlanOverride]
    order: list[str]

    def find(self, code: str) -> FallbackQueryPlanOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryPlanOverride) -> None:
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

    def list(self) -> list[FallbackQueryPlanOverride]:
        out: list[FallbackQueryPlanOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_plan_override_store() -> FallbackQueryPlanOverrideStore:
    return MemoryFallbackQueryPlanOverrideStore(items={}, order=[])


@dataclass
class CachedFallbackQueryPlanOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryPlanOverrideStore
    entries: dict[str, FallbackQueryPlanOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryPlanOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryPlanOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryPlanOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryPlanOverride]:
        return self.inner.list()


def new_cached_fallback_query_plan_override_store(
    inner: MemoryFallbackQueryPlanOverrideStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryPlanOverrideStore:
    return CachedFallbackQueryPlanOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryPlanOverrideQuery:
    """Selects fallback query plan overrides. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryPlanOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryPlanOverride]) -> list[FallbackQueryPlanOverride]:
        matched: list[FallbackQueryPlanOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_plan_overrides(
    store: FallbackQueryPlanOverrideStore,
    query: FallbackQueryPlanOverrideQuery,
) -> list[FallbackQueryPlanOverride]:
    return query.apply(store.list())


class FallbackQueryPlanOverrideFactor(Protocol):
    """One step of the fallback query plan override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackQueryPlanOverride, value: float) -> float: ...


@dataclass
class PercentFallbackQueryPlanOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackQueryPlanOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackQueryPlanOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackQueryPlanOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackQueryPlanOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackQueryPlanOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackQueryPlanOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackQueryPlanOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackQueryPlanOverrideGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: FallbackQueryPlanOverride, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CountryFallbackQueryPlanOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: FallbackQueryPlanOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackQueryPlanOverrideEngine:
    """Runs the fallback query plan override steps in order and keeps a trace of each."""

    steps: list[FallbackQueryPlanOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackQueryPlanOverride) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackQueryPlanOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_query_plan_override_engine(flags: Registry) -> FallbackQueryPlanOverrideEngine:
    return FallbackQueryPlanOverrideEngine(
        steps=[PercentFallbackQueryPlanOverrideAdjuster(percent=-15.3), FlaggedFallbackQueryPlanOverrideAdjuster(flags=flags, flag="fallback-query-plan-override-strict", percent=1.4), RoundingFallbackQueryPlanOverrideAdjuster(step=0.5), TieredFallbackQueryPlanOverrideAdjuster(bounds=[1538.0, 3128.0, 5490.0, 8699.0], rates=[1.01, 0.87, 1.01, 0.85]), FallbackQueryPlanOverrideGraceDaysOffsetAdjuster(weight=0.54), CountryFallbackQueryPlanOverrideAdjuster(factors={"central": 0.91})],
        trace=[],
        floor=2.8,
        ceiling=80096.0,
    )


@dataclass
class FallbackQueryPlanOverrideView:
    """How screens and exports show a fallback query plan override."""

    code_text: str
    title: str
    country: str
    discount_text: str
    grace_days: str
    notes_text: str
    status_label: str


def to_fallback_query_plan_override_view(item: FallbackQueryPlanOverride) -> FallbackQueryPlanOverrideView:
    return FallbackQueryPlanOverrideView(
        code_text=truncate(item.code, 64),
        title=item.title,
        country=item.country,
        discount_text=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_query_plan_override_views(
    items: list[FallbackQueryPlanOverride],
) -> list[FallbackQueryPlanOverrideView]:
    views: list[FallbackQueryPlanOverrideView] = []
    for item in items:
        views.append(to_fallback_query_plan_override_view(item))
    return views


def sum_fallback_query_plan_override_view(view: FallbackQueryPlanOverrideView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_grace_days = int(view.grace_days)
    return parsed_discount + float(parsed_grace_days)


@dataclass
class FallbackQueryPlanOverrideReport:
    """Totals of fallback query plan overrides by country."""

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


def build_fallback_query_plan_override_report(
    title: str,
    items: list[FallbackQueryPlanOverride],
    clock: Clock,
) -> FallbackQueryPlanOverrideReport:
    groups: dict[str, list[FallbackQueryPlanOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackQueryPlanOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return FallbackQueryPlanOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_query_plan_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_query_plan_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_fallback_query_plan_override_code(code: str) -> str:
    """Puts a fallback query plan override code in its canonical FQPO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FQPO-"):
        return clean
    return f"FQPO-{clean.replace(' ', '-')}"


def fallback_query_plan_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_default_cache_entry_notices_for_override(items: list[DefaultCacheEntryNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_query_plan_overrides_from_notice(
    items: list[DefaultCacheEntryNotice],
) -> list[FallbackQueryPlanOverride]:
    out: list[FallbackQueryPlanOverride] = []
    for item in items:
        derived = new_fallback_query_plan_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_fallback_query_plan_override(item: FallbackQueryPlanOverride) -> float:
    return default_cache_entry_notice_weight(6, True)


def summarize_capped_measure_agreements_for_override(items: list[CappedMeasureAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_fallback_query_plan_overrides_from_agreement(
    items: list[CappedMeasureAgreement],
) -> list[FallbackQueryPlanOverride]:
    out: list[FallbackQueryPlanOverride] = []
    for item in items:
        derived = new_fallback_query_plan_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_fallback_query_plan_override(item: FallbackQueryPlanOverride) -> float:
    return scheduled_measure_forecast_weight(4, True)
