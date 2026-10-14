"""View reviews: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.agreement.manual_measure_plan import normalize_manual_measure_plan_code
from acme_data.domains.semantic.measure.agreement.measure_agreement import MeasureAgreement
from acme_data.domains.semantic.view.view_batch.scheduled_view_batch import (
    ScheduledViewBatch,
    classify_scheduled_view_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewReviewStatus(StrEnum):
    """Where a view review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ViewReview:
    """A view review as the view team keeps it."""

    code: str
    name: str
    notes: str
    discount: float
    schema_version: int
    owner_team: str
    cost: float
    threshold: float
    status: ViewReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ViewReviewStatus) -> bool:
        match self.status:
            case ViewReviewStatus.CREATED:
                return next_ == ViewReviewStatus.PUBLISHED or next_ == ViewReviewStatus.RETIRED
            case ViewReviewStatus.VALIDATED:
                match next_:
                    case ViewReviewStatus.PUBLISHED:
                        return True
                return False
            case ViewReviewStatus.PUBLISHED:
                match next_:
                    case ViewReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(self.cost * self.discount, 2)

    def copy(self) -> ViewReview:
        return ViewReview(
            code=self.code,
            name=self.name,
            notes=self.notes,
            discount=self.discount,
            schema_version=self.schema_version,
            owner_team=self.owner_team,
            cost=self.cost,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_view_review(code: str, name: str) -> ViewReview:
    """Starts a view review in status created."""
    return ViewReview(
        code=code,
        name=name,
        notes="",
        discount=0.0,
        schema_version=0,
        owner_team="",
        cost=0.0,
        threshold=0.0,
        status=ViewReviewStatus.CREATED,
    )


class ViewReviewRule(Protocol):
    """A rule a view review must pass. Check returns its problems, or none."""

    def check(self, item: ViewReview) -> list[str]: ...


@dataclass
class ViewReviewCodeLengthRule:
    max_length: int

    def check(self, item: ViewReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewReviewNameLengthRule:
    max_length: int

    def check(self, item: ViewReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewReviewCostRangeRule:
    min: float
    max: float

    def check(self, item: ViewReview) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ViewReviewRequiredOwnerTeamRule:
    message: str

    def check(self, item: ViewReview) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewReviewValidator:
    """Runs every rule of a view review."""

    rules: list[ViewReviewRule]

    def validate(self, item: ViewReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_review_validator() -> ViewReviewValidator:
    return ViewReviewValidator(
        rules=[ViewReviewCodeLengthRule(max_length=1000), ViewReviewNameLengthRule(max_length=255), ViewReviewCostRangeRule(min=3.1, max=4765.2), ViewReviewRequiredOwnerTeamRule(message="view review needs an entry")],
    )


class ViewReviewStore(Protocol):
    """Keeps view reviews by code."""

    def find(self, code: str) -> ViewReview | None: ...

    def save(self, item: ViewReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewReview]: ...


@dataclass
class MemoryViewReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewReview]
    order: list[str]

    def find(self, code: str) -> ViewReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewReview) -> None:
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

    def list(self) -> list[ViewReview]:
        out: list[ViewReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_review_store() -> ViewReviewStore:
    return MemoryViewReviewStore(items={}, order=[])


@dataclass
class CachedViewReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewReviewStore
    entries: dict[str, ViewReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewReview]:
        return self.inner.list()


def new_cached_view_review_store(inner: MemoryViewReviewStore, ttl: int, clock: Clock) -> ViewReviewStore:
    return CachedViewReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewReviewQuery:
    """Selects view reviews. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewReview) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewReview]) -> list[ViewReview]:
        matched: list[ViewReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_reviews(store: ViewReviewStore, query: ViewReviewQuery) -> list[ViewReview]:
    return query.apply(store.list())


class ViewReviewModifier(Protocol):
    """One step of the view review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewReview, value: float) -> float: ...


@dataclass
class FlaggedViewReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredViewReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapViewReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ViewReviewEngine:
    """Runs the view review steps in order and keeps a trace of each."""

    steps: list[ViewReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ViewReview) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_view_review_engine(flags: Registry) -> ViewReviewEngine:
    return ViewReviewEngine(
        steps=[FlaggedViewReviewAdjuster(flags=flags, flag="view-review-rolling", percent=7.7), TieredViewReviewAdjuster(bounds=[714.0, 7580.0], rates=[1.16, 0.95]), CapViewReviewAdjuster(cap=40040.0)],
        trace=[],
        floor=3.9,
        ceiling=3570.3,
    )


@dataclass
class ViewReviewReport:
    """Totals of view reviews by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_view_review_report(title: str, items: list[ViewReview], clock: Clock) -> ViewReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ViewReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewReviewManager:
    """Moves view reviews through their life cycle and keeps a journal of what it did."""

    store: ViewReviewStore
    validator: ViewReviewValidator
    clock: Clock
    journal: list[str]
    engine: ViewReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view review {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view review {code} not found")
        result = self.engine.evaluate(item)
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


def new_view_review_manager(store: ViewReviewStore, clock: Clock, flags: Registry) -> ViewReviewManager:
    return ViewReviewManager(
        store=store,
        validator=default_view_review_validator(),
        clock=clock,
        journal=[],
        engine=default_view_review_engine(flags),
    )


def merge_view_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_view_review(score: float) -> str:
    """Names the band a view review score falls in."""
    if score < 11.6:
        return "critical"
    if score < 40.8:
        return "minimal"
    return "medium"


def summarize_measure_agreements_for_review(items: list[MeasureAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_view_reviews_from_agreement(items: list[MeasureAgreement]) -> list[ViewReview]:
    out: list[ViewReview] = []
    for item in items:
        derived = new_view_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_view_review(item: ViewReview) -> str:
    return normalize_manual_measure_plan_code(item.code)


def summarize_scheduled_view_batches_for_review(items: list[ScheduledViewBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_view_reviews_from_batch(items: list[ScheduledViewBatch]) -> list[ViewReview]:
    out: list[ViewReview] = []
    for item in items:
        derived = new_view_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_view_review(item: ViewReview) -> str:
    return classify_scheduled_view_batch(item.effective_exposure())
