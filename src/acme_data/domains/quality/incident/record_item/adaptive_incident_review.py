"""Adaptive incident reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveIncidentReviewStatus(StrEnum):
    """Where a adaptive incident review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveIncidentReview:
    """One adaptive incident review, with what the planners need to act on it."""

    code: str
    label: str
    category: str
    quantity: int
    grace_days: int
    maximum: float
    segment: str
    limit: int
    status: AdaptiveIncidentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIncidentReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIncidentReviewStatus) -> bool:
        match self.status:
            case AdaptiveIncidentReviewStatus.REQUESTED:
                match next_:
                    case AdaptiveIncidentReviewStatus.REVOKED | AdaptiveIncidentReviewStatus.EXPIRED:
                        return True
                return False
            case AdaptiveIncidentReviewStatus.GRANTED:
                match next_:
                    case AdaptiveIncidentReviewStatus.REVOKED:
                        return True
                return False
            case AdaptiveIncidentReviewStatus.REVOKED:
                return next_ == AdaptiveIncidentReviewStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveIncidentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive incident review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) - float(self.limit), 2)

    def copy(self) -> AdaptiveIncidentReview:
        return AdaptiveIncidentReview(
            code=self.code,
            label=self.label,
            category=self.category,
            quantity=self.quantity,
            grace_days=self.grace_days,
            maximum=self.maximum,
            segment=self.segment,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_incident_review(code: str, label: str) -> AdaptiveIncidentReview:
    """Starts a adaptive incident review in status requested."""
    return AdaptiveIncidentReview(
        code=code,
        label=label,
        category="",
        quantity=0,
        grace_days=0,
        maximum=0.0,
        segment="",
        limit=0,
        status=AdaptiveIncidentReviewStatus.REQUESTED,
    )


class AdaptiveIncidentReviewRule(Protocol):
    """A rule a adaptive incident review must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIncidentReview) -> list[str]: ...


@dataclass
class AdaptiveIncidentReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveIncidentReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class AdaptiveIncidentReviewCategoryLengthRule:
    max_length: int

    def check(self, item: AdaptiveIncidentReview) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIncidentReviewSegmentLengthRule:
    max_length: int

    def check(self, item: AdaptiveIncidentReview) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIncidentReviewValidator:
    """Runs every rule of a adaptive incident review."""

    rules: list[AdaptiveIncidentReviewRule]

    def validate(self, item: AdaptiveIncidentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveIncidentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIncidentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_incident_review_validator() -> AdaptiveIncidentReviewValidator:
    return AdaptiveIncidentReviewValidator(
        rules=[AdaptiveIncidentReviewAllowedCodeRule(allowed=["global"]), AdaptiveIncidentReviewCategoryLengthRule(max_length=86400), AdaptiveIncidentReviewSegmentLengthRule(max_length=120)],
    )


class AdaptiveIncidentReviewStore(Protocol):
    """Keeps adaptive incident reviews by code."""

    def find(self, code: str) -> AdaptiveIncidentReview | None: ...

    def save(self, item: AdaptiveIncidentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveIncidentReview]: ...


@dataclass
class MemoryAdaptiveIncidentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveIncidentReview]
    order: list[str]

    def find(self, code: str) -> AdaptiveIncidentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveIncidentReview) -> None:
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

    def list(self) -> list[AdaptiveIncidentReview]:
        out: list[AdaptiveIncidentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_incident_review_store() -> AdaptiveIncidentReviewStore:
    return MemoryAdaptiveIncidentReviewStore(items={}, order=[])


@dataclass
class CachedAdaptiveIncidentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveIncidentReviewStore
    entries: dict[str, AdaptiveIncidentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveIncidentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveIncidentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveIncidentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveIncidentReview]:
        return self.inner.list()


def new_cached_adaptive_incident_review_store(
    inner: MemoryAdaptiveIncidentReviewStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveIncidentReviewStore:
    return CachedAdaptiveIncidentReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveIncidentReviewQuery:
    """Selects adaptive incident reviews. Empty fields match all."""

    category: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveIncidentReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveIncidentReview]) -> list[AdaptiveIncidentReview]:
        matched: list[AdaptiveIncidentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_incident_reviews(
    store: AdaptiveIncidentReviewStore,
    query: AdaptiveIncidentReviewQuery,
) -> list[AdaptiveIncidentReview]:
    return query.apply(store.list())


class AdaptiveIncidentReviewAdjuster(Protocol):
    """One step of the adaptive incident review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveIncidentReview, value: float) -> float: ...


@dataclass
class MinimumAdaptiveIncidentReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveIncidentReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveIncidentReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveIncidentReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryAdaptiveIncidentReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: AdaptiveIncidentReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveIncidentReviewMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: AdaptiveIncidentReview, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RoundingAdaptiveIncidentReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveIncidentReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveIncidentReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveIncidentReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveIncidentReviewEngine:
    """Runs the adaptive incident review steps in order and keeps a trace of each."""

    steps: list[AdaptiveIncidentReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveIncidentReview) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[AdaptiveIncidentReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_incident_review_engine(flags: Registry) -> AdaptiveIncidentReviewEngine:
    return AdaptiveIncidentReviewEngine(
        steps=[MinimumAdaptiveIncidentReviewAdjuster(minimum=45.3), PercentAdaptiveIncidentReviewAdjuster(percent=-20.3), CategoryAdaptiveIncidentReviewAdjuster(factors={"north": 1.1}), AdaptiveIncidentReviewMaximumOffsetAdjuster(weight=0.15), RoundingAdaptiveIncidentReviewAdjuster(step=0.5), FlaggedAdaptiveIncidentReviewAdjuster(flags=flags, flag="adaptive-incident-review-rolling", percent=7.9)],
        trace=[],
        floor=4.2,
        ceiling=53445.7,
    )


@dataclass
class AdaptiveIncidentReviewView:
    """How screens and exports show a adaptive incident review."""

    code: str
    label_text: str
    category_text: str
    quantity: str
    grace_days: str
    maximum_text: str
    segment: str
    limit_text: str
    status_label: str


def to_adaptive_incident_review_view(item: AdaptiveIncidentReview) -> AdaptiveIncidentReviewView:
    return AdaptiveIncidentReviewView(
        code=item.code,
        label_text=item.label,
        category_text=item.category,
        quantity=str(item.quantity),
        grace_days=str(item.grace_days),
        maximum_text=format(item.maximum, ".2f"),
        segment=truncate(item.segment, 80),
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_incident_review_views(items: list[AdaptiveIncidentReview]) -> list[AdaptiveIncidentReviewView]:
    views: list[AdaptiveIncidentReviewView] = []
    for item in items:
        views.append(to_adaptive_incident_review_view(item))
    return views


def sum_adaptive_incident_review_view(view: AdaptiveIncidentReviewView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_grace_days = int(view.grace_days)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_quantity) + float(parsed_grace_days) + parsed_maximum


@dataclass
class AdaptiveIncidentReviewReport:
    """Totals of adaptive incident reviews by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_adaptive_incident_review_report(
    title: str,
    items: list[AdaptiveIncidentReview],
    clock: Clock,
) -> AdaptiveIncidentReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveIncidentReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveIncidentReviewCoordinator:
    """Moves adaptive incident reviews through their life cycle and keeps a journal of what it did."""

    store: AdaptiveIncidentReviewStore
    validator: AdaptiveIncidentReviewValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveIncidentReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive incident review {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveIncidentReviewStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive incident review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveIncidentReviewStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive incident review {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_incident_review_coordinator(
    store: AdaptiveIncidentReviewStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveIncidentReviewCoordinator:
    return AdaptiveIncidentReviewCoordinator(
        store=store,
        validator=default_adaptive_incident_review_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_incident_review_engine(flags),
    )


def adaptive_incident_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 311.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 311.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_incident_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_adaptive_incident_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-incident-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
