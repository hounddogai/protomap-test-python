"""Seasonal domain reviews: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.preference.certification_assignment import (
    normalize_certification_assignment_code,
)
from acme_data.domains.catalogops.certification.preference.primary_certification_policy import (
    PrimaryCertificationPolicy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalDomainReviewStatus(StrEnum):
    """Where a seasonal domain review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalDomainReview:
    """A seasonal domain review. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    visible: bool
    floor_value: float
    watermark: int
    capacity: int
    status: SeasonalDomainReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDomainReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDomainReviewStatus) -> bool:
        match self.status:
            case SeasonalDomainReviewStatus.DRAFT:
                return next_ == SeasonalDomainReviewStatus.PENDING or next_ == SeasonalDomainReviewStatus.ACTIVE
            case SeasonalDomainReviewStatus.PENDING:
                return next_ == SeasonalDomainReviewStatus.CLOSED
            case SeasonalDomainReviewStatus.ACTIVE:
                return next_ == SeasonalDomainReviewStatus.SUSPENDED or next_ == SeasonalDomainReviewStatus.CLOSED
            case SeasonalDomainReviewStatus.SUSPENDED:
                match next_:
                    case SeasonalDomainReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDomainReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal domain review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal domain review'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.capacity) + self.floor_value, 2)

    def copy(self) -> SeasonalDomainReview:
        return SeasonalDomainReview(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            visible=self.visible,
            floor_value=self.floor_value,
            watermark=self.watermark,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_domain_review(code: str, name: str) -> SeasonalDomainReview:
    """Starts a seasonal domain review in status draft."""
    return SeasonalDomainReview(
        code=code,
        name=name,
        created_at=0,
        visible=False,
        floor_value=0.0,
        watermark=0,
        capacity=0,
        status=SeasonalDomainReviewStatus.DRAFT,
    )


class SeasonalDomainReviewRule(Protocol):
    """A rule a seasonal domain review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDomainReview) -> list[str]: ...


@dataclass
class SeasonalDomainReviewFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDomainReview) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDomainReviewCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDomainReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDomainReviewRequiredNameRule:
    message: str

    def check(self, item: SeasonalDomainReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDomainReviewNameLengthRule:
    max_length: int

    def check(self, item: SeasonalDomainReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDomainReviewWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDomainReview) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDomainReviewCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDomainReview) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDomainReviewValidator:
    """Runs every rule of a seasonal domain review."""

    rules: list[SeasonalDomainReviewRule]

    def validate(self, item: SeasonalDomainReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalDomainReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDomainReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_domain_review_validator() -> SeasonalDomainReviewValidator:
    return SeasonalDomainReviewValidator(
        rules=[SeasonalDomainReviewFloorValueRangeRule(min=3.2, max=2796.5), SeasonalDomainReviewCodePrefixRule(prefix="X"), SeasonalDomainReviewRequiredNameRule(message="seasonal domain review needs an entry"), SeasonalDomainReviewNameLengthRule(max_length=64), SeasonalDomainReviewWatermarkRangeRule(min=16, max=1000), SeasonalDomainReviewCapacityRangeRule(min=80, max=1000)],
    )


class SeasonalDomainReviewStore(Protocol):
    """Keeps seasonal domain reviews by code."""

    def find(self, code: str) -> SeasonalDomainReview | None: ...

    def save(self, item: SeasonalDomainReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDomainReview]: ...


@dataclass
class MemorySeasonalDomainReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDomainReview]
    order: list[str]

    def find(self, code: str) -> SeasonalDomainReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDomainReview) -> None:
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

    def list(self) -> list[SeasonalDomainReview]:
        out: list[SeasonalDomainReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_domain_review_store() -> SeasonalDomainReviewStore:
    return MemorySeasonalDomainReviewStore(items={}, order=[])


@dataclass
class CachedSeasonalDomainReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDomainReviewStore
    entries: dict[str, SeasonalDomainReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDomainReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDomainReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDomainReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDomainReview]:
        return self.inner.list()


def new_cached_seasonal_domain_review_store(
    inner: MemorySeasonalDomainReviewStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDomainReviewStore:
    return CachedSeasonalDomainReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDomainReviewQuery:
    """Selects seasonal domain reviews. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDomainReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDomainReview]) -> list[SeasonalDomainReview]:
        matched: list[SeasonalDomainReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_domain_reviews(
    store: SeasonalDomainReviewStore,
    query: SeasonalDomainReviewQuery,
) -> list[SeasonalDomainReview]:
    return query.apply(store.list())


class SeasonalDomainReviewAdjuster(Protocol):
    """One step of the seasonal domain review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDomainReview, value: float) -> float: ...


@dataclass
class NameSeasonalDomainReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalDomainReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalDomainReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDomainReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalDomainReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDomainReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalDomainReviewEngine:
    """Runs the seasonal domain review steps in order and keeps a trace of each."""

    steps: list[SeasonalDomainReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalDomainReview) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[SeasonalDomainReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_domain_review_engine(flags: Registry) -> SeasonalDomainReviewEngine:
    return SeasonalDomainReviewEngine(
        steps=[NameSeasonalDomainReviewAdjuster(factors={"west": 0.79}), FlaggedSeasonalDomainReviewAdjuster(flags=flags, flag="seasonal-domain-review-default", percent=-1.0), TieredSeasonalDomainReviewAdjuster(bounds=[4304.0, 7187.0, 7684.0], rates=[0.87, 1.07, 1.06])],
        trace=[],
        floor=0.5,
        ceiling=42693.0,
    )


@dataclass
class SeasonalDomainReviewView:
    """How screens and exports show a seasonal domain review."""

    code: str
    name_text: str
    created_at: str
    visible: str
    floor_value: str
    watermark: str
    capacity_text: str
    status_label: str


def to_seasonal_domain_review_view(item: SeasonalDomainReview) -> SeasonalDomainReviewView:
    return SeasonalDomainReviewView(
        code=item.code,
        name_text=truncate(item.name, 64),
        created_at=str(item.created_at),
        visible=f"{item.visible}",
        floor_value=format(item.floor_value, ".2f"),
        watermark=str(item.watermark),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_domain_review_views(items: list[SeasonalDomainReview]) -> list[SeasonalDomainReviewView]:
    views: list[SeasonalDomainReviewView] = []
    for item in items:
        views.append(to_seasonal_domain_review_view(item))
    return views


def sum_seasonal_domain_review_view(view: SeasonalDomainReviewView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_floor_value = float(view.floor_value)
    parsed_watermark = int(view.watermark)
    return float(parsed_created_at) + parsed_floor_value + float(parsed_watermark)


@dataclass
class SeasonalDomainReviewReport:
    """Totals of seasonal domain reviews by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_domain_review_report(
    title: str,
    items: list[SeasonalDomainReview],
    clock: Clock,
) -> SeasonalDomainReviewReport:
    groups: dict[str, list[SeasonalDomainReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalDomainReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SeasonalDomainReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalDomainReviewManager:
    """Moves seasonal domain reviews through their life cycle and keeps a journal of what it did."""

    store: SeasonalDomainReviewStore
    validator: SeasonalDomainReviewValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalDomainReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal domain review {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalDomainReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal domain review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalDomainReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal domain review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_domain_review_manager(
    store: SeasonalDomainReviewStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalDomainReviewManager:
    return SeasonalDomainReviewManager(
        store=store,
        validator=default_seasonal_domain_review_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_domain_review_engine(flags),
    )


def seasonal_domain_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56507.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56507.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_domain_review_code(code: str) -> str:
    """Puts a seasonal domain review code in its canonical SDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDR-"):
        return clean
    return f"SDR-{clean.replace(' ', '-')}"


def merge_seasonal_domain_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_domain_review(score: float) -> str:
    """Names the band a seasonal domain review score falls in."""
    if score < 59.7:
        return "elevated"
    if score < 80.5:
        return "ok"
    if score < 82.8:
        return "medium"
    return "low"


def summarize_primary_certification_policies_for_review(
    items: list[PrimaryCertificationPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_domain_reviews_from_policy(
    items: list[PrimaryCertificationPolicy],
) -> list[SeasonalDomainReview]:
    out: list[SeasonalDomainReview] = []
    for item in items:
        derived = new_seasonal_domain_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_seasonal_domain_review(item: SeasonalDomainReview) -> str:
    return normalize_certification_assignment_code(item.code)
