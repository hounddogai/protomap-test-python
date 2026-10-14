"""Weighted guardrail segments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedGuardrailSegmentStatus(StrEnum):
    """Where a weighted guardrail segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedGuardrailSegment:
    """A weighted guardrail segment. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    budget: float
    feature_name: str
    country: str
    attempts: int
    status: WeightedGuardrailSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailSegmentStatus) -> bool:
        match self.status:
            case WeightedGuardrailSegmentStatus.PROPOSED:
                return next_ == WeightedGuardrailSegmentStatus.APPROVED or next_ == WeightedGuardrailSegmentStatus.REJECTED
            case WeightedGuardrailSegmentStatus.APPROVED:
                match next_:
                    case WeightedGuardrailSegmentStatus.REJECTED | WeightedGuardrailSegmentStatus.WITHDRAWN:
                        return True
                return False
            case WeightedGuardrailSegmentStatus.REJECTED:
                match next_:
                    case WeightedGuardrailSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedGuardrailSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.minimum - float(self.attempts), 2)

    def copy(self) -> WeightedGuardrailSegment:
        return WeightedGuardrailSegment(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            budget=self.budget,
            feature_name=self.feature_name,
            country=self.country,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_guardrail_segment(code: str, name: str) -> WeightedGuardrailSegment:
    """Starts a weighted guardrail segment in status proposed."""
    return WeightedGuardrailSegment(
        code=code,
        name=name,
        minimum=0.0,
        budget=0.0,
        feature_name="",
        country="",
        attempts=0,
        status=WeightedGuardrailSegmentStatus.PROPOSED,
    )


class WeightedGuardrailSegmentRule(Protocol):
    """A rule a weighted guardrail segment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGuardrailSegment) -> list[str]: ...


@dataclass
class WeightedGuardrailSegmentCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGuardrailSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGuardrailSegmentRequiredFeatureNameRule:
    message: str

    def check(self, item: WeightedGuardrailSegment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailSegmentRequiredCodeRule:
    message: str

    def check(self, item: WeightedGuardrailSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailSegmentCountryLengthRule:
    max_length: int

    def check(self, item: WeightedGuardrailSegment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedGuardrailSegmentRequiredNameRule:
    message: str

    def check(self, item: WeightedGuardrailSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailSegmentValidator:
    """Runs every rule of a weighted guardrail segment."""

    rules: list[WeightedGuardrailSegmentRule]

    def validate(self, item: WeightedGuardrailSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedGuardrailSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGuardrailSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_guardrail_segment_validator() -> WeightedGuardrailSegmentValidator:
    return WeightedGuardrailSegmentValidator(
        rules=[WeightedGuardrailSegmentCodePrefixRule(prefix="X"), WeightedGuardrailSegmentRequiredFeatureNameRule(message="weighted guardrail segment needs this field"), WeightedGuardrailSegmentRequiredCodeRule(message="weighted guardrail segment needs a value"), WeightedGuardrailSegmentCountryLengthRule(max_length=80), WeightedGuardrailSegmentRequiredNameRule(message="weighted guardrail segment needs an entry")],
    )


class WeightedGuardrailSegmentStore(Protocol):
    """Keeps weighted guardrail segments by code."""

    def find(self, code: str) -> WeightedGuardrailSegment | None: ...

    def save(self, item: WeightedGuardrailSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGuardrailSegment]: ...


@dataclass
class MemoryWeightedGuardrailSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGuardrailSegment]
    order: list[str]

    def find(self, code: str) -> WeightedGuardrailSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGuardrailSegment) -> None:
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

    def list(self) -> list[WeightedGuardrailSegment]:
        out: list[WeightedGuardrailSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_guardrail_segment_store() -> WeightedGuardrailSegmentStore:
    return MemoryWeightedGuardrailSegmentStore(items={}, order=[])


@dataclass
class CachedWeightedGuardrailSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGuardrailSegmentStore
    entries: dict[str, WeightedGuardrailSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGuardrailSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGuardrailSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGuardrailSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGuardrailSegment]:
        return self.inner.list()


def new_cached_weighted_guardrail_segment_store(
    inner: MemoryWeightedGuardrailSegmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedGuardrailSegmentStore:
    return CachedWeightedGuardrailSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGuardrailSegmentQuery:
    """Selects weighted guardrail segments. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGuardrailSegment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGuardrailSegment]) -> list[WeightedGuardrailSegment]:
        matched: list[WeightedGuardrailSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_guardrail_segments(
    store: WeightedGuardrailSegmentStore,
    query: WeightedGuardrailSegmentQuery,
) -> list[WeightedGuardrailSegment]:
    return query.apply(store.list())


class WeightedGuardrailSegmentAdjuster(Protocol):
    """One step of the weighted guardrail segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGuardrailSegment, value: float) -> float: ...


@dataclass
class RoundingWeightedGuardrailSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedGuardrailSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryWeightedGuardrailSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: WeightedGuardrailSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedGuardrailSegmentMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: WeightedGuardrailSegment, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class WeightedGuardrailSegmentEngine:
    """Runs the weighted guardrail segment steps in order and keeps a trace of each."""

    steps: list[WeightedGuardrailSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedGuardrailSegment) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[WeightedGuardrailSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_guardrail_segment_engine() -> WeightedGuardrailSegmentEngine:
    return WeightedGuardrailSegmentEngine(
        steps=[RoundingWeightedGuardrailSegmentAdjuster(step=0.1), CountryWeightedGuardrailSegmentAdjuster(factors={"north": 1.14}), WeightedGuardrailSegmentMinimumOffsetAdjuster(weight=0.62)],
        trace=[],
        floor=1.3,
        ceiling=21859.7,
    )


@dataclass
class WeightedGuardrailSegmentView:
    """How screens and exports show a weighted guardrail segment."""

    code: str
    name_text: str
    minimum_text: str
    budget_text: str
    feature_name_text: str
    country: str
    attempts_text: str
    status_label: str


def to_weighted_guardrail_segment_view(item: WeightedGuardrailSegment) -> WeightedGuardrailSegmentView:
    return WeightedGuardrailSegmentView(
        code=item.code,
        name_text=item.name,
        minimum_text=format(item.minimum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        feature_name_text=item.feature_name,
        country=truncate(item.country, 120),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_guardrail_segment_views(
    items: list[WeightedGuardrailSegment],
) -> list[WeightedGuardrailSegmentView]:
    views: list[WeightedGuardrailSegmentView] = []
    for item in items:
        views.append(to_weighted_guardrail_segment_view(item))
    return views


def sum_weighted_guardrail_segment_view(view: WeightedGuardrailSegmentView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_budget = float(view.budget_text)
    parsed_attempts = int(view.attempts_text)
    return parsed_minimum + parsed_budget + float(parsed_attempts)


@dataclass
class WeightedGuardrailSegmentReport:
    """Totals of weighted guardrail segments by country."""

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


def build_weighted_guardrail_segment_report(
    title: str,
    items: list[WeightedGuardrailSegment],
    clock: Clock,
) -> WeightedGuardrailSegmentReport:
    groups: dict[str, list[WeightedGuardrailSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedGuardrailSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return WeightedGuardrailSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_guardrail_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_guardrail_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def weighted_guardrail_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68818.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68818.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_guardrail_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
