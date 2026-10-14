"""Guardrail reviews: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.exposure_metric.regional_exposure_window import (
    classify_regional_exposure_window,
)
from acme_data.domains.experimentation.exposure.exposure_metric.weighted_exposure_milestone import (
    WeightedExposureMilestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class GuardrailReviewStatus(StrEnum):
    """Where a guardrail review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GuardrailReview:
    """A guardrail review as the guardrail team keeps it."""

    code: str
    title: str
    row_count: int
    approved: bool
    rate: float
    phone: str
    feature_name: str
    status: GuardrailReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GuardrailReviewStatus) -> bool:
        match self.status:
            case GuardrailReviewStatus.IDLE:
                return next_ == GuardrailReviewStatus.WARMING or next_ == GuardrailReviewStatus.READY
            case GuardrailReviewStatus.WARMING:
                match next_:
                    case GuardrailReviewStatus.READY | GuardrailReviewStatus.DRAINING:
                        return True
                return False
            case GuardrailReviewStatus.READY:
                return next_ == GuardrailReviewStatus.DRAINING or next_ == GuardrailReviewStatus.STOPPED
            case GuardrailReviewStatus.DRAINING:
                return next_ == GuardrailReviewStatus.STOPPED
        return False

    def move_to(self, next_: GuardrailReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'guardrail review'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.rate - float(self.row_count), 2)

    def copy(self) -> GuardrailReview:
        return GuardrailReview(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            approved=self.approved,
            rate=self.rate,
            phone=self.phone,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_guardrail_review(code: str, title: str) -> GuardrailReview:
    """Starts a guardrail review in status idle."""
    return GuardrailReview(
        code=code,
        title=title,
        row_count=0,
        approved=False,
        rate=0.0,
        phone="",
        feature_name="",
        status=GuardrailReviewStatus.IDLE,
    )


class GuardrailReviewRule(Protocol):
    """A rule a guardrail review must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailReview) -> list[str]: ...


@dataclass
class GuardrailReviewFeatureNameLengthRule:
    max_length: int

    def check(self, item: GuardrailReview) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailReviewRequiredPhoneRule:
    message: str

    def check(self, item: GuardrailReview) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailReviewRequiredCodeRule:
    message: str

    def check(self, item: GuardrailReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailReviewCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailReviewRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailReview) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailReviewPhoneLengthRule:
    max_length: int

    def check(self, item: GuardrailReview) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailReviewValidator:
    """Runs every rule of a guardrail review."""

    rules: list[GuardrailReviewRule]

    def validate(self, item: GuardrailReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_review_validator() -> GuardrailReviewValidator:
    return GuardrailReviewValidator(
        rules=[GuardrailReviewFeatureNameLengthRule(max_length=255), GuardrailReviewRequiredPhoneRule(message="guardrail review needs this field"), GuardrailReviewRequiredCodeRule(message="guardrail review needs a value"), GuardrailReviewCodeLengthRule(max_length=3600), GuardrailReviewRowCountRangeRule(min=3600, max=86400), GuardrailReviewPhoneLengthRule(max_length=64)],
    )


class GuardrailReviewStore(Protocol):
    """Keeps guardrail reviews by code."""

    def find(self, code: str) -> GuardrailReview | None: ...

    def save(self, item: GuardrailReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailReview]: ...


@dataclass
class MemoryGuardrailReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailReview]
    order: list[str]

    def find(self, code: str) -> GuardrailReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailReview) -> None:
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

    def list(self) -> list[GuardrailReview]:
        out: list[GuardrailReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_review_store() -> GuardrailReviewStore:
    return MemoryGuardrailReviewStore(items={}, order=[])


@dataclass
class CachedGuardrailReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailReviewStore
    entries: dict[str, GuardrailReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailReview]:
        return self.inner.list()


def new_cached_guardrail_review_store(
    inner: MemoryGuardrailReviewStore,
    ttl: int,
    clock: Clock,
) -> GuardrailReviewStore:
    return CachedGuardrailReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailReviewQuery:
    """Selects guardrail reviews. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailReview]) -> list[GuardrailReview]:
        matched: list[GuardrailReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_reviews(store: GuardrailReviewStore, query: GuardrailReviewQuery) -> list[GuardrailReview]:
    return query.apply(store.list())


class GuardrailReviewFactor(Protocol):
    """One step of the guardrail review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailReview, value: float) -> float: ...


@dataclass
class CapGuardrailReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GuardrailReviewRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: GuardrailReview, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedGuardrailReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleGuardrailReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GuardrailReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGuardrailReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailReviewEngine:
    """Runs the guardrail review steps in order and keeps a trace of each."""

    steps: list[GuardrailReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GuardrailReview) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_guardrail_review_engine(flags: Registry) -> GuardrailReviewEngine:
    return GuardrailReviewEngine(
        steps=[CapGuardrailReviewAdjuster(cap=18547.0), GuardrailReviewRateOffsetAdjuster(weight=1.48), FlaggedGuardrailReviewAdjuster(flags=flags, flag="guardrail-review-legacy", percent=-8.4), TitleGuardrailReviewAdjuster(factors={"online": 1.13}), PercentGuardrailReviewAdjuster(percent=-1.9)],
        trace=[],
        floor=0.7,
        ceiling=84332.0,
    )


@dataclass
class GuardrailReviewView:
    """How screens and exports show a guardrail review."""

    code: str
    title_text: str
    row_count: str
    approved: str
    rate: str
    phone: str
    feature_name: str
    status_label: str


def to_guardrail_review_view(item: GuardrailReview) -> GuardrailReviewView:
    return GuardrailReviewView(
        code=item.code,
        title_text=item.title,
        row_count=str(item.row_count),
        approved=f"{item.approved}",
        rate=format(item.rate, ".2f"),
        phone=truncate(item.phone, 40),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_review_views(items: list[GuardrailReview]) -> list[GuardrailReviewView]:
    views: list[GuardrailReviewView] = []
    for item in items:
        views.append(to_guardrail_review_view(item))
    return views


def sum_guardrail_review_view(view: GuardrailReviewView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_rate = float(view.rate)
    return float(parsed_row_count) + parsed_rate


@dataclass
class GuardrailReviewService:
    """Moves guardrail reviews through their life cycle and keeps a journal of what it did."""

    store: GuardrailReviewStore
    validator: GuardrailReviewValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail review {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail review {code} not found")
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


def new_guardrail_review_service(
    store: GuardrailReviewStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailReviewService:
    return GuardrailReviewService(
        store=store,
        validator=default_guardrail_review_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_review_engine(flags),
    )


def guardrail_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92143.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92143.0:
            break
        spent += amount
        accepted += 1
    return accepted


def guardrail_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_guardrail_review_code(code: str) -> str:
    """Puts a guardrail review code in its canonical GR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GR-"):
        return clean
    return f"GR-{clean.replace(' ', '-')}"


def summarize_weighted_exposure_milestones_for_review(items: list[WeightedExposureMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_guardrail_reviews_from_milestone(items: list[WeightedExposureMilestone]) -> list[GuardrailReview]:
    out: list[GuardrailReview] = []
    for item in items:
        derived = new_guardrail_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_guardrail_review(item: GuardrailReview) -> str:
    return classify_regional_exposure_window(item.adjusted_total())
