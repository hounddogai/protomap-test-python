"""Classification overrides: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.metric.global_certification_claim import GlobalCertificationClaim
from acme_data.domains.catalogops.certification.metric.regional_certification_window import (
    normalize_regional_certification_window_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationOverrideStatus(StrEnum):
    """Where a classification override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ClassificationOverride:
    """A classification override. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    ends_at: int
    retries: int
    status: ClassificationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ClassificationOverrideStatus) -> bool:
        match self.status:
            case ClassificationOverrideStatus.OPEN:
                match next_:
                    case ClassificationOverrideStatus.REOPENED | ClassificationOverrideStatus.ARCHIVED:
                        return True
                return False
            case ClassificationOverrideStatus.IN_REVIEW:
                return next_ == ClassificationOverrideStatus.ARCHIVED
            case ClassificationOverrideStatus.RESOLVED:
                match next_:
                    case ClassificationOverrideStatus.REOPENED:
                        return True
                return False
            case ClassificationOverrideStatus.REOPENED:
                match next_:
                    case ClassificationOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(self.discount - float(self.ends_at), 2)

    def copy(self) -> ClassificationOverride:
        return ClassificationOverride(
            code=self.code,
            title=self.title,
            discount=self.discount,
            ends_at=self.ends_at,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_override(code: str, title: str) -> ClassificationOverride:
    """Starts a classification override in status open."""
    return ClassificationOverride(
        code=code,
        title=title,
        discount=0.0,
        ends_at=0,
        retries=0,
        status=ClassificationOverrideStatus.OPEN,
    )


class ClassificationOverrideRule(Protocol):
    """A rule a classification override must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationOverride) -> list[str]: ...


@dataclass
class ClassificationOverrideTitleLengthRule:
    max_length: int

    def check(self, item: ClassificationOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationOverrideRequiredCodeRule:
    message: str

    def check(self, item: ClassificationOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationOverrideRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationOverride) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ClassificationOverrideEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationOverride) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ClassificationOverrideValidator:
    """Runs every rule of a classification override."""

    rules: list[ClassificationOverrideRule]

    def validate(self, item: ClassificationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_override_validator() -> ClassificationOverrideValidator:
    return ClassificationOverrideValidator(
        rules=[ClassificationOverrideTitleLengthRule(max_length=64), ClassificationOverrideRequiredCodeRule(message="classification override needs an entry"), ClassificationOverrideRetriesRangeRule(min=32, max=64), ClassificationOverrideEndsAtRangeRule(min=64, max=64)],
    )


class ClassificationOverrideStore(Protocol):
    """Keeps classification overrides by code."""

    def find(self, code: str) -> ClassificationOverride | None: ...

    def save(self, item: ClassificationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationOverride]: ...


@dataclass
class MemoryClassificationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationOverride]
    order: list[str]

    def find(self, code: str) -> ClassificationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationOverride) -> None:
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

    def list(self) -> list[ClassificationOverride]:
        out: list[ClassificationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_override_store() -> ClassificationOverrideStore:
    return MemoryClassificationOverrideStore(items={}, order=[])


@dataclass
class CachedClassificationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationOverrideStore
    entries: dict[str, ClassificationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationOverride]:
        return self.inner.list()


def new_cached_classification_override_store(
    inner: MemoryClassificationOverrideStore,
    ttl: int,
    clock: Clock,
) -> ClassificationOverrideStore:
    return CachedClassificationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationOverrideQuery:
    """Selects classification overrides. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationOverride]) -> list[ClassificationOverride]:
        matched: list[ClassificationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_overrides(
    store: ClassificationOverrideStore,
    query: ClassificationOverrideQuery,
) -> list[ClassificationOverride]:
    return query.apply(store.list())


class ClassificationOverrideFactor(Protocol):
    """One step of the classification override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationOverride, value: float) -> float: ...


@dataclass
class MinimumClassificationOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredClassificationOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleClassificationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ClassificationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentClassificationOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ClassificationOverrideRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ClassificationOverride, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class ClassificationOverrideEngine:
    """Runs the classification override steps in order and keeps a trace of each."""

    steps: list[ClassificationOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationOverride) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ClassificationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_override_engine() -> ClassificationOverrideEngine:
    return ClassificationOverrideEngine(
        steps=[MinimumClassificationOverrideAdjuster(minimum=3.8), TieredClassificationOverrideAdjuster(bounds=[5040.0, 5770.0, 7307.0], rates=[0.93, 0.83, 0.82]), TitleClassificationOverrideAdjuster(factors={"west": 0.77}), PercentClassificationOverrideAdjuster(percent=-21.9), ClassificationOverrideRetriesOffsetAdjuster(weight=0.66)],
        trace=[],
        floor=1.2,
        ceiling=33109.0,
    )


@dataclass
class ClassificationOverrideView:
    """How screens and exports show a classification override."""

    code: str
    title_text: str
    discount: str
    ends_at: str
    retries: str
    status_label: str


def to_classification_override_view(item: ClassificationOverride) -> ClassificationOverrideView:
    return ClassificationOverrideView(
        code=item.code,
        title_text=item.title,
        discount=format(item.discount, ".2f"),
        ends_at=str(item.ends_at),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_classification_override_views(items: list[ClassificationOverride]) -> list[ClassificationOverrideView]:
    views: list[ClassificationOverrideView] = []
    for item in items:
        views.append(to_classification_override_view(item))
    return views


def sum_classification_override_view(view: ClassificationOverrideView) -> float:
    parsed_discount = float(view.discount)
    parsed_ends_at = int(view.ends_at)
    parsed_retries = int(view.retries)
    return parsed_discount + float(parsed_ends_at) + float(parsed_retries)


@dataclass
class ClassificationOverrideReport:
    """Totals of classification overrides by title."""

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


def build_classification_override_report(
    title: str,
    items: list[ClassificationOverride],
    clock: Clock,
) -> ClassificationOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ClassificationOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_classification_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classification_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45825.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45825.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_classification_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classification_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_global_certification_claims_for_override(items: list[GlobalCertificationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_classification_overrides_from_claim(
    items: list[GlobalCertificationClaim],
) -> list[ClassificationOverride]:
    out: list[ClassificationOverride] = []
    for item in items:
        derived = new_classification_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_classification_override(item: ClassificationOverride) -> str:
    return normalize_regional_certification_window_code(item.code)
