"""Fallback measure reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackMeasureReviewStatus(StrEnum):
    """Where a fallback measure review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackMeasureReview:
    """A fallback measure review. Its code is unique within a tenant."""

    code: str
    title: str
    feature_name: str
    locale: str
    sequence: int
    margin: float
    status: FallbackMeasureReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMeasureReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackMeasureReviewStatus) -> bool:
        match self.status:
            case FallbackMeasureReviewStatus.CREATED:
                return next_ == FallbackMeasureReviewStatus.VALIDATED or next_ == FallbackMeasureReviewStatus.PUBLISHED
            case FallbackMeasureReviewStatus.VALIDATED:
                match next_:
                    case FallbackMeasureReviewStatus.RETIRED:
                        return True
                return False
            case FallbackMeasureReviewStatus.PUBLISHED:
                match next_:
                    case FallbackMeasureReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMeasureReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback measure review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback measure review'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.sequence) * self.margin, 2)

    def copy(self) -> FallbackMeasureReview:
        return FallbackMeasureReview(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            locale=self.locale,
            sequence=self.sequence,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_measure_review(code: str, title: str) -> FallbackMeasureReview:
    """Starts a fallback measure review in status created."""
    return FallbackMeasureReview(
        code=code,
        title=title,
        feature_name="",
        locale="",
        sequence=0,
        margin=0.0,
        status=FallbackMeasureReviewStatus.CREATED,
    )


class FallbackMeasureReviewRule(Protocol):
    """A rule a fallback measure review must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMeasureReview) -> list[str]: ...


@dataclass
class FallbackMeasureReviewTitleLengthRule:
    max_length: int

    def check(self, item: FallbackMeasureReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMeasureReviewSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMeasureReview) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class FallbackMeasureReviewCodeLengthRule:
    max_length: int

    def check(self, item: FallbackMeasureReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMeasureReviewAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: FallbackMeasureReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is blocked"]
        return []


@dataclass
class FallbackMeasureReviewRequiredLocaleRule:
    message: str

    def check(self, item: FallbackMeasureReview) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMeasureReviewValidator:
    """Runs every rule of a fallback measure review."""

    rules: list[FallbackMeasureReviewRule]

    def validate(self, item: FallbackMeasureReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackMeasureReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMeasureReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_measure_review_validator() -> FallbackMeasureReviewValidator:
    return FallbackMeasureReviewValidator(
        rules=[FallbackMeasureReviewTitleLengthRule(max_length=3600), FallbackMeasureReviewSequenceRangeRule(min=120, max=86400), FallbackMeasureReviewCodeLengthRule(max_length=86400), FallbackMeasureReviewAllowedLocaleRule(allowed=["lenient"]), FallbackMeasureReviewRequiredLocaleRule(message="fallback measure review needs an entry")],
    )


class FallbackMeasureReviewStore(Protocol):
    """Keeps fallback measure reviews by code."""

    def find(self, code: str) -> FallbackMeasureReview | None: ...

    def save(self, item: FallbackMeasureReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMeasureReview]: ...


@dataclass
class MemoryFallbackMeasureReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMeasureReview]
    order: list[str]

    def find(self, code: str) -> FallbackMeasureReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMeasureReview) -> None:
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

    def list(self) -> list[FallbackMeasureReview]:
        out: list[FallbackMeasureReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_measure_review_store() -> FallbackMeasureReviewStore:
    return MemoryFallbackMeasureReviewStore(items={}, order=[])


@dataclass
class CachedFallbackMeasureReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMeasureReviewStore
    entries: dict[str, FallbackMeasureReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMeasureReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMeasureReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMeasureReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMeasureReview]:
        return self.inner.list()


def new_cached_fallback_measure_review_store(
    inner: MemoryFallbackMeasureReviewStore,
    ttl: int,
    clock: Clock,
) -> FallbackMeasureReviewStore:
    return CachedFallbackMeasureReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMeasureReviewQuery:
    """Selects fallback measure reviews. Empty fields match all."""

    locale: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMeasureReview) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMeasureReview]) -> list[FallbackMeasureReview]:
        matched: list[FallbackMeasureReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_measure_reviews(
    store: FallbackMeasureReviewStore,
    query: FallbackMeasureReviewQuery,
) -> list[FallbackMeasureReview]:
    return query.apply(store.list())


class FallbackMeasureReviewStep(Protocol):
    """One step of the fallback measure review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMeasureReview, value: float) -> float: ...


@dataclass
class CapFallbackMeasureReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackMeasureReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackMeasureReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMeasureReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackMeasureReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMeasureReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackMeasureReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackMeasureReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleFallbackMeasureReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: FallbackMeasureReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackMeasureReviewMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: FallbackMeasureReview, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class FallbackMeasureReviewEngine:
    """Runs the fallback measure review steps in order and keeps a trace of each."""

    steps: list[FallbackMeasureReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackMeasureReview) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackMeasureReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_measure_review_engine(flags: Registry) -> FallbackMeasureReviewEngine:
    return FallbackMeasureReviewEngine(
        steps=[CapFallbackMeasureReviewAdjuster(cap=46870.0), PercentFallbackMeasureReviewAdjuster(percent=-2.0), FlaggedFallbackMeasureReviewAdjuster(flags=flags, flag="fallback-measure-review-fallback", percent=-0.3), MinimumFallbackMeasureReviewAdjuster(minimum=45.1), LocaleFallbackMeasureReviewAdjuster(factors={"west": 1.11}), FallbackMeasureReviewMarginOffsetAdjuster(weight=0.34)],
        trace=[],
        floor=0.8,
        ceiling=21846.2,
    )


@dataclass
class FallbackMeasureReviewView:
    """How screens and exports show a fallback measure review."""

    code: str
    title: str
    feature_name_text: str
    locale: str
    sequence: str
    margin: str
    status_label: str


def to_fallback_measure_review_view(item: FallbackMeasureReview) -> FallbackMeasureReviewView:
    return FallbackMeasureReviewView(
        code=item.code,
        title=item.title,
        feature_name_text=truncate(item.feature_name, 40),
        locale=truncate(item.locale, 64),
        sequence=str(item.sequence),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_measure_review_views(items: list[FallbackMeasureReview]) -> list[FallbackMeasureReviewView]:
    views: list[FallbackMeasureReviewView] = []
    for item in items:
        views.append(to_fallback_measure_review_view(item))
    return views


def sum_fallback_measure_review_view(view: FallbackMeasureReviewView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_margin = float(view.margin)
    return float(parsed_sequence) + parsed_margin


@dataclass
class FallbackMeasureReviewReport:
    """Totals of fallback measure reviews by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_fallback_measure_review_report(
    title: str,
    items: list[FallbackMeasureReview],
    clock: Clock,
) -> FallbackMeasureReviewReport:
    groups: dict[str, list[FallbackMeasureReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackMeasureReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return FallbackMeasureReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackMeasureReviewCoordinator:
    """Moves fallback measure reviews through their life cycle and keeps a journal of what it did."""

    store: FallbackMeasureReviewStore
    validator: FallbackMeasureReviewValidator
    clock: Clock
    journal: list[str]
    engine: FallbackMeasureReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure review {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMeasureReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMeasureReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure review {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_measure_review_coordinator(
    store: FallbackMeasureReviewStore,
    clock: Clock,
    flags: Registry,
) -> FallbackMeasureReviewCoordinator:
    return FallbackMeasureReviewCoordinator(
        store=store,
        validator=default_fallback_measure_review_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_measure_review_engine(flags),
    )


def probe_fallback_measure_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-measure-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_measure_review(score: float) -> str:
    """Names the band a fallback measure review score falls in."""
    if score < 36.5:
        return "elevated"
    if score < 62.5:
        return "low"
    if score < 96.3:
        return "minimal"
    if score < 98.9:
        return "high"
    return "critical"


def merge_fallback_measure_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
