"""Weighted view reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedViewReviewStatus(StrEnum):
    """Where a weighted view review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedViewReview:
    """One weighted view review, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    reviewer: str
    ratio: float
    version: int
    maximum: float
    dataset_id: str
    row_count: int
    status: WeightedViewReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewReviewStatus) -> bool:
        match self.status:
            case WeightedViewReviewStatus.PLANNED:
                match next_:
                    case WeightedViewReviewStatus.COMPLETED | WeightedViewReviewStatus.CANCELLED:
                        return True
                return False
            case WeightedViewReviewStatus.SCHEDULED:
                return next_ == WeightedViewReviewStatus.COMPLETED or next_ == WeightedViewReviewStatus.CANCELLED
            case WeightedViewReviewStatus.IN_PROGRESS:
                match next_:
                    case WeightedViewReviewStatus.COMPLETED:
                        return True
                return False
            case WeightedViewReviewStatus.COMPLETED:
                return next_ == WeightedViewReviewStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedViewReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'weighted view review'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.maximum - float(self.row_count), 2)

    def copy(self) -> WeightedViewReview:
        return WeightedViewReview(
            code=self.code,
            name=self.name,
            region=self.region,
            reviewer=self.reviewer,
            ratio=self.ratio,
            version=self.version,
            maximum=self.maximum,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_view_review(code: str, name: str) -> WeightedViewReview:
    """Starts a weighted view review in status planned."""
    return WeightedViewReview(
        code=code,
        name=name,
        region="",
        reviewer="",
        ratio=0.0,
        version=0,
        maximum=0.0,
        dataset_id="",
        row_count=0,
        status=WeightedViewReviewStatus.PLANNED,
    )


class WeightedViewReviewRule(Protocol):
    """A rule a weighted view review must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewReview) -> list[str]: ...


@dataclass
class WeightedViewReviewCodePrefixRule:
    prefix: str

    def check(self, item: WeightedViewReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedViewReviewMaximumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewReview) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewReviewVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedViewReview) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedViewReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class WeightedViewReviewRequiredCodeRule:
    message: str

    def check(self, item: WeightedViewReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewReviewValidator:
    """Runs every rule of a weighted view review."""

    rules: list[WeightedViewReviewRule]

    def validate(self, item: WeightedViewReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedViewReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_review_validator() -> WeightedViewReviewValidator:
    return WeightedViewReviewValidator(
        rules=[WeightedViewReviewCodePrefixRule(prefix="REF"), WeightedViewReviewMaximumRangeRule(min=8.4, max=969.2), WeightedViewReviewVersionRangeRule(min=16, max=80), WeightedViewReviewAllowedCodeRule(allowed=[]), WeightedViewReviewRequiredCodeRule(message="weighted view review needs a value")],
    )


class WeightedViewReviewStore(Protocol):
    """Keeps weighted view reviews by code."""

    def find(self, code: str) -> WeightedViewReview | None: ...

    def save(self, item: WeightedViewReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedViewReview]: ...


@dataclass
class MemoryWeightedViewReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedViewReview]
    order: list[str]

    def find(self, code: str) -> WeightedViewReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedViewReview) -> None:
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

    def list(self) -> list[WeightedViewReview]:
        out: list[WeightedViewReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_view_review_store() -> WeightedViewReviewStore:
    return MemoryWeightedViewReviewStore(items={}, order=[])


@dataclass
class CachedWeightedViewReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedViewReviewStore
    entries: dict[str, WeightedViewReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedViewReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedViewReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedViewReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedViewReview]:
        return self.inner.list()


def new_cached_weighted_view_review_store(
    inner: MemoryWeightedViewReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedViewReviewStore:
    return CachedWeightedViewReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedViewReviewQuery:
    """Selects weighted view reviews. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedViewReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedViewReview]) -> list[WeightedViewReview]:
        matched: list[WeightedViewReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_view_reviews(
    store: WeightedViewReviewStore,
    query: WeightedViewReviewQuery,
) -> list[WeightedViewReview]:
    return query.apply(store.list())


class WeightedViewReviewFactor(Protocol):
    """One step of the weighted view review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewReview, value: float) -> float: ...


@dataclass
class FlaggedWeightedViewReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedViewReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionWeightedViewReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedViewReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedViewReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedViewReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedViewReviewEngine:
    """Runs the weighted view review steps in order and keeps a trace of each."""

    steps: list[WeightedViewReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedViewReview) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedViewReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_view_review_engine(flags: Registry) -> WeightedViewReviewEngine:
    return WeightedViewReviewEngine(
        steps=[FlaggedWeightedViewReviewAdjuster(flags=flags, flag="weighted-view-review-seasonal", percent=3.9), RegionWeightedViewReviewAdjuster(factors={"retail": 0.73, "north": 1.22, "central": 0.7}), CapWeightedViewReviewAdjuster(cap=40866.0)],
        trace=[],
        floor=2.9,
        ceiling=21608.2,
    )


@dataclass
class WeightedViewReviewView:
    """How screens and exports show a weighted view review."""

    code: str
    name: str
    region: str
    reviewer: str
    ratio: str
    version: str
    maximum: str
    dataset_id: str
    row_count: str
    status_label: str


def to_weighted_view_review_view(item: WeightedViewReview) -> WeightedViewReviewView:
    return WeightedViewReviewView(
        code=item.code,
        name=item.name,
        region=truncate(item.region, 120),
        reviewer=truncate(item.reviewer, 40),
        ratio=format(item.ratio, ".2f"),
        version=str(item.version),
        maximum=format(item.maximum, ".2f"),
        dataset_id=truncate(item.dataset_id, 120),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_view_review_views(items: list[WeightedViewReview]) -> list[WeightedViewReviewView]:
    views: list[WeightedViewReviewView] = []
    for item in items:
        views.append(to_weighted_view_review_view(item))
    return views


def sum_weighted_view_review_view(view: WeightedViewReviewView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_version = int(view.version)
    parsed_maximum = float(view.maximum)
    return parsed_ratio + float(parsed_version) + parsed_maximum


@dataclass
class WeightedViewReviewReport:
    """Totals of weighted view reviews by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_weighted_view_review_report(
    title: str,
    items: list[WeightedViewReview],
    clock: Clock,
) -> WeightedViewReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedViewReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedViewReviewWorkflow:
    """Moves weighted view reviews through their life cycle and keeps a journal of what it did."""

    store: WeightedViewReviewStore
    validator: WeightedViewReviewValidator
    clock: Clock
    journal: list[str]
    engine: WeightedViewReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view review {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedViewReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedViewReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted view review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_weighted_view_review_workflow(
    store: WeightedViewReviewStore,
    clock: Clock,
    flags: Registry,
) -> WeightedViewReviewWorkflow:
    return WeightedViewReviewWorkflow(
        store=store,
        validator=default_weighted_view_review_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_view_review_engine(flags),
    )


def merge_weighted_view_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_view_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25914.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25914.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_view_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_weighted_view_review(score: float) -> str:
    """Names the band a weighted view review score falls in."""
    if score < 37.8:
        return "medium"
    if score < 91.8:
        return "elevated"
    return "minimal"
