"""Adaptive audit preferences: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAuditPreferenceStatus(StrEnum):
    """Where a adaptive audit preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveAuditPreference:
    """The record of a adaptive audit preference and its current status."""

    code: str
    name: str
    updated_at: int
    model_id: str
    discount: float
    quantity: int
    source: str
    timezone: str
    segment: str
    window_days: int
    contact_email: str
    status: AdaptiveAuditPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAuditPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAuditPreferenceStatus) -> bool:
        match self.status:
            case AdaptiveAuditPreferenceStatus.DRAFT:
                return next_ == AdaptiveAuditPreferenceStatus.ACTIVE
            case AdaptiveAuditPreferenceStatus.PENDING:
                match next_:
                    case AdaptiveAuditPreferenceStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveAuditPreferenceStatus.ACTIVE:
                return next_ == AdaptiveAuditPreferenceStatus.SUSPENDED
            case AdaptiveAuditPreferenceStatus.SUSPENDED:
                match next_:
                    case AdaptiveAuditPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAuditPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive audit preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive audit preference'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) * self.discount, 2)

    def copy(self) -> AdaptiveAuditPreference:
        return AdaptiveAuditPreference(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            model_id=self.model_id,
            discount=self.discount,
            quantity=self.quantity,
            source=self.source,
            timezone=self.timezone,
            segment=self.segment,
            window_days=self.window_days,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_audit_preference(code: str, name: str) -> AdaptiveAuditPreference:
    """Starts a adaptive audit preference in status draft."""
    return AdaptiveAuditPreference(
        code=code,
        name=name,
        updated_at=0,
        model_id="",
        discount=0.0,
        quantity=0,
        source="",
        timezone="",
        segment="",
        window_days=0,
        contact_email="",
        status=AdaptiveAuditPreferenceStatus.DRAFT,
    )


class AdaptiveAuditPreferenceRule(Protocol):
    """A rule a adaptive audit preference must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAuditPreference) -> list[str]: ...


@dataclass
class AdaptiveAuditPreferenceSourceLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditPreference) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditPreferenceRequiredNameRule:
    message: str

    def check(self, item: AdaptiveAuditPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAuditPreferenceNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditPreferenceDiscountRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveAuditPreference) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveAuditPreferenceValidator:
    """Runs every rule of a adaptive audit preference."""

    rules: list[AdaptiveAuditPreferenceRule]

    def validate(self, item: AdaptiveAuditPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveAuditPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAuditPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_audit_preference_validator() -> AdaptiveAuditPreferenceValidator:
    return AdaptiveAuditPreferenceValidator(
        rules=[AdaptiveAuditPreferenceSourceLengthRule(max_length=120), AdaptiveAuditPreferenceRequiredNameRule(message="adaptive audit preference needs a value"), AdaptiveAuditPreferenceNameLengthRule(max_length=16), AdaptiveAuditPreferenceDiscountRangeRule(min=9.1, max=3232.3)],
    )


class AdaptiveAuditPreferenceStore(Protocol):
    """Keeps adaptive audit preferences by code."""

    def find(self, code: str) -> AdaptiveAuditPreference | None: ...

    def save(self, item: AdaptiveAuditPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAuditPreference]: ...


@dataclass
class MemoryAdaptiveAuditPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAuditPreference]
    order: list[str]

    def find(self, code: str) -> AdaptiveAuditPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAuditPreference) -> None:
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

    def list(self) -> list[AdaptiveAuditPreference]:
        out: list[AdaptiveAuditPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_audit_preference_store() -> AdaptiveAuditPreferenceStore:
    return MemoryAdaptiveAuditPreferenceStore(items={}, order=[])


@dataclass
class CachedAdaptiveAuditPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAuditPreferenceStore
    entries: dict[str, AdaptiveAuditPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAuditPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAuditPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAuditPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAuditPreference]:
        return self.inner.list()


def new_cached_adaptive_audit_preference_store(
    inner: MemoryAdaptiveAuditPreferenceStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAuditPreferenceStore:
    return CachedAdaptiveAuditPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAuditPreferenceQuery:
    """Selects adaptive audit preferences. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAuditPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAuditPreference]) -> list[AdaptiveAuditPreference]:
        matched: list[AdaptiveAuditPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_audit_preferences(
    store: AdaptiveAuditPreferenceStore,
    query: AdaptiveAuditPreferenceQuery,
) -> list[AdaptiveAuditPreference]:
    return query.apply(store.list())


class AdaptiveAuditPreferenceFactor(Protocol):
    """One step of the adaptive audit preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAuditPreference, value: float) -> float: ...


@dataclass
class RoundingAdaptiveAuditPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAuditPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveAuditPreferenceUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: AdaptiveAuditPreference, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class SourceAdaptiveAuditPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AdaptiveAuditPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveAuditPreferenceEngine:
    """Runs the adaptive audit preference steps in order and keeps a trace of each."""

    steps: list[AdaptiveAuditPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveAuditPreference) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveAuditPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_audit_preference_engine() -> AdaptiveAuditPreferenceEngine:
    return AdaptiveAuditPreferenceEngine(
        steps=[RoundingAdaptiveAuditPreferenceAdjuster(step=0.25), AdaptiveAuditPreferenceUpdatedAtOffsetAdjuster(weight=1.04), SourceAdaptiveAuditPreferenceAdjuster(factors={"retail": 1.21, "online": 1.3, "north": 1.21})],
        trace=[],
        floor=1.0,
        ceiling=91533.3,
    )


@dataclass
class AdaptiveAuditPreferenceReport:
    """Totals of adaptive audit preferences by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_adaptive_audit_preference_report(
    title: str,
    items: list[AdaptiveAuditPreference],
    clock: Clock,
) -> AdaptiveAuditPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveAuditPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_audit_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def adaptive_audit_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
