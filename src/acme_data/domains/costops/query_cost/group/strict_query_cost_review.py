"""Strict query cost reviews: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictQueryCostReviewStatus(StrEnum):
    """Where a strict query cost review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictQueryCostReview:
    """A strict query cost review as the query cost team keeps it."""

    code: str
    title: str
    row_count: int
    quantity: int
    revision: int
    segment: str
    attributes: dict[str, str]
    country: str
    status: StrictQueryCostReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryCostReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryCostReviewStatus) -> bool:
        match self.status:
            case StrictQueryCostReviewStatus.DRAFT:
                match next_:
                    case StrictQueryCostReviewStatus.ACTIVE:
                        return True
                return False
            case StrictQueryCostReviewStatus.PENDING:
                return next_ == StrictQueryCostReviewStatus.SUSPENDED
            case StrictQueryCostReviewStatus.ACTIVE:
                match next_:
                    case StrictQueryCostReviewStatus.SUSPENDED | StrictQueryCostReviewStatus.CLOSED:
                        return True
                return False
            case StrictQueryCostReviewStatus.SUSPENDED:
                match next_:
                    case StrictQueryCostReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictQueryCostReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query cost review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.quantity) * float(self.revision), 2)

    def copy(self) -> StrictQueryCostReview:
        return StrictQueryCostReview(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            quantity=self.quantity,
            revision=self.revision,
            segment=self.segment,
            attributes=self.attributes,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_query_cost_review(code: str, title: str) -> StrictQueryCostReview:
    """Starts a strict query cost review in status draft."""
    return StrictQueryCostReview(
        code=code,
        title=title,
        row_count=0,
        quantity=0,
        revision=0,
        segment="",
        attributes={},
        country="",
        status=StrictQueryCostReviewStatus.DRAFT,
    )


class StrictQueryCostReviewRule(Protocol):
    """A rule a strict query cost review must pass. Check returns its problems, or none."""

    def check(self, item: StrictQueryCostReview) -> list[str]: ...


@dataclass
class StrictQueryCostReviewCountryLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostReview) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostReviewAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: StrictQueryCostReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is missing"]
        return []


@dataclass
class StrictQueryCostReviewTitleLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostReviewSegmentLengthRule:
    max_length: int

    def check(self, item: StrictQueryCostReview) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryCostReviewRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StrictQueryCostReview) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class StrictQueryCostReviewValidator:
    """Runs every rule of a strict query cost review."""

    rules: list[StrictQueryCostReviewRule]

    def validate(self, item: StrictQueryCostReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictQueryCostReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQueryCostReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_query_cost_review_validator() -> StrictQueryCostReviewValidator:
    return StrictQueryCostReviewValidator(
        rules=[StrictQueryCostReviewCountryLengthRule(max_length=255), StrictQueryCostReviewAllowedSegmentRule(allowed=["legacy"]), StrictQueryCostReviewTitleLengthRule(max_length=3600), StrictQueryCostReviewSegmentLengthRule(max_length=16), StrictQueryCostReviewRevisionRangeRule(min=1000, max=86400)],
    )


class StrictQueryCostReviewStore(Protocol):
    """Keeps strict query cost reviews by code."""

    def find(self, code: str) -> StrictQueryCostReview | None: ...

    def save(self, item: StrictQueryCostReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictQueryCostReview]: ...


@dataclass
class MemoryStrictQueryCostReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictQueryCostReview]
    order: list[str]

    def find(self, code: str) -> StrictQueryCostReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictQueryCostReview) -> None:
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

    def list(self) -> list[StrictQueryCostReview]:
        out: list[StrictQueryCostReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_query_cost_review_store() -> StrictQueryCostReviewStore:
    return MemoryStrictQueryCostReviewStore(items={}, order=[])


@dataclass
class CachedStrictQueryCostReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictQueryCostReviewStore
    entries: dict[str, StrictQueryCostReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictQueryCostReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictQueryCostReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictQueryCostReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictQueryCostReview]:
        return self.inner.list()


def new_cached_strict_query_cost_review_store(
    inner: MemoryStrictQueryCostReviewStore,
    ttl: int,
    clock: Clock,
) -> StrictQueryCostReviewStore:
    return CachedStrictQueryCostReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictQueryCostReviewQuery:
    """Selects strict query cost reviews. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictQueryCostReview) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictQueryCostReview]) -> list[StrictQueryCostReview]:
        matched: list[StrictQueryCostReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_query_cost_reviews(
    store: StrictQueryCostReviewStore,
    query: StrictQueryCostReviewQuery,
) -> list[StrictQueryCostReview]:
    return query.apply(store.list())


class StrictQueryCostReviewAdjuster(Protocol):
    """One step of the strict query cost review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictQueryCostReview, value: float) -> float: ...


@dataclass
class SegmentStrictQueryCostReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictQueryCostReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictQueryCostReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictQueryCostReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictQueryCostReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictQueryCostReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictQueryCostReviewQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: StrictQueryCostReview, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class StrictQueryCostReviewEngine:
    """Runs the strict query cost review steps in order and keeps a trace of each."""

    steps: list[StrictQueryCostReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictQueryCostReview) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictQueryCostReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_query_cost_review_engine() -> StrictQueryCostReviewEngine:
    return StrictQueryCostReviewEngine(
        steps=[SegmentStrictQueryCostReviewAdjuster(factors={"east": 0.7, "north": 0.71}), CapStrictQueryCostReviewAdjuster(cap=16731.0), MinimumStrictQueryCostReviewAdjuster(minimum=10.4), StrictQueryCostReviewQuantityOffsetAdjuster(weight=1.99)],
        trace=[],
        floor=3.2,
        ceiling=33043.8,
    )


@dataclass
class StrictQueryCostReviewReport:
    """Totals of strict query cost reviews by segment."""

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


def build_strict_query_cost_review_report(
    title: str,
    items: list[StrictQueryCostReview],
    clock: Clock,
) -> StrictQueryCostReviewReport:
    groups: dict[str, list[StrictQueryCostReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictQueryCostReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return StrictQueryCostReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictQueryCostReviewDesk:
    """Moves strict query cost reviews through their life cycle and keeps a journal of what it did."""

    store: StrictQueryCostReviewStore
    validator: StrictQueryCostReviewValidator
    clock: Clock
    journal: list[str]
    engine: StrictQueryCostReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query cost review {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictQueryCostReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query cost review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictQueryCostReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query cost review {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_strict_query_cost_review_desk(store: StrictQueryCostReviewStore, clock: Clock) -> StrictQueryCostReviewDesk:
    return StrictQueryCostReviewDesk(
        store=store,
        validator=default_strict_query_cost_review_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_query_cost_review_engine(),
    )


def strict_query_cost_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50267.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50267.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_query_cost_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
