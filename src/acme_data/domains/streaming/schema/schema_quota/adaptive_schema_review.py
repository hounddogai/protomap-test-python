"""Adaptive schema reviews: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.group.schema_preference import normalize_schema_preference_code
from acme_data.domains.streaming.schema.group.schema_target import SchemaTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveSchemaReviewStatus(StrEnum):
    """Where a adaptive schema review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveSchemaReview:
    """The record of a adaptive schema review and its current status."""

    code: str
    name: str
    column: str
    country: str
    label: str
    amount: float
    status: AdaptiveSchemaReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSchemaReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSchemaReviewStatus) -> bool:
        match self.status:
            case AdaptiveSchemaReviewStatus.PROPOSED:
                match next_:
                    case AdaptiveSchemaReviewStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveSchemaReviewStatus.APPROVED:
                return next_ == AdaptiveSchemaReviewStatus.REJECTED
            case AdaptiveSchemaReviewStatus.REJECTED:
                return next_ == AdaptiveSchemaReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveSchemaReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schema review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> AdaptiveSchemaReview:
        return AdaptiveSchemaReview(
            code=self.code,
            name=self.name,
            column=self.column,
            country=self.country,
            label=self.label,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_schema_review(code: str, name: str) -> AdaptiveSchemaReview:
    """Starts a adaptive schema review in status proposed."""
    return AdaptiveSchemaReview(
        code=code,
        name=name,
        column="",
        country="",
        label="",
        amount=0.0,
        status=AdaptiveSchemaReviewStatus.PROPOSED,
    )


class AdaptiveSchemaReviewRule(Protocol):
    """A rule a adaptive schema review must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSchemaReview) -> list[str]: ...


@dataclass
class AdaptiveSchemaReviewCountryLengthRule:
    max_length: int

    def check(self, item: AdaptiveSchemaReview) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSchemaReviewColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveSchemaReview) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSchemaReviewRequiredCountryRule:
    message: str

    def check(self, item: AdaptiveSchemaReview) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaReviewRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveSchemaReview) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaReviewRequiredNameRule:
    message: str

    def check(self, item: AdaptiveSchemaReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaReviewValidator:
    """Runs every rule of a adaptive schema review."""

    rules: list[AdaptiveSchemaReviewRule]

    def validate(self, item: AdaptiveSchemaReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveSchemaReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSchemaReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schema_review_validator() -> AdaptiveSchemaReviewValidator:
    return AdaptiveSchemaReviewValidator(
        rules=[AdaptiveSchemaReviewCountryLengthRule(max_length=3600), AdaptiveSchemaReviewColumnLengthRule(max_length=3600), AdaptiveSchemaReviewRequiredCountryRule(message="adaptive schema review needs a value"), AdaptiveSchemaReviewRequiredColumnRule(message="adaptive schema review needs this field"), AdaptiveSchemaReviewRequiredNameRule(message="adaptive schema review needs a value")],
    )


class AdaptiveSchemaReviewStore(Protocol):
    """Keeps adaptive schema reviews by code."""

    def find(self, code: str) -> AdaptiveSchemaReview | None: ...

    def save(self, item: AdaptiveSchemaReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSchemaReview]: ...


@dataclass
class MemoryAdaptiveSchemaReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSchemaReview]
    order: list[str]

    def find(self, code: str) -> AdaptiveSchemaReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSchemaReview) -> None:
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

    def list(self) -> list[AdaptiveSchemaReview]:
        out: list[AdaptiveSchemaReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schema_review_store() -> AdaptiveSchemaReviewStore:
    return MemoryAdaptiveSchemaReviewStore(items={}, order=[])


@dataclass
class CachedAdaptiveSchemaReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSchemaReviewStore
    entries: dict[str, AdaptiveSchemaReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSchemaReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSchemaReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSchemaReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSchemaReview]:
        return self.inner.list()


def new_cached_adaptive_schema_review_store(
    inner: MemoryAdaptiveSchemaReviewStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSchemaReviewStore:
    return CachedAdaptiveSchemaReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSchemaReviewQuery:
    """Selects adaptive schema reviews. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSchemaReview) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSchemaReview]) -> list[AdaptiveSchemaReview]:
        matched: list[AdaptiveSchemaReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schema_reviews(
    store: AdaptiveSchemaReviewStore,
    query: AdaptiveSchemaReviewQuery,
) -> list[AdaptiveSchemaReview]:
    return query.apply(store.list())


class AdaptiveSchemaReviewFactor(Protocol):
    """One step of the adaptive schema review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSchemaReview, value: float) -> float: ...


@dataclass
class RoundingAdaptiveSchemaReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveSchemaReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveSchemaReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveSchemaReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveSchemaReviewAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: AdaptiveSchemaReview, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class AdaptiveSchemaReviewEngine:
    """Runs the adaptive schema review steps in order and keeps a trace of each."""

    steps: list[AdaptiveSchemaReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveSchemaReview) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveSchemaReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_schema_review_engine(flags: Registry) -> AdaptiveSchemaReviewEngine:
    return AdaptiveSchemaReviewEngine(
        steps=[RoundingAdaptiveSchemaReviewAdjuster(step=5.0), FlaggedAdaptiveSchemaReviewAdjuster(flags=flags, flag="adaptive-schema-review-pending", percent=3.9), AdaptiveSchemaReviewAmountOffsetAdjuster(weight=1.28)],
        trace=[],
        floor=2.1,
        ceiling=95313.2,
    )


@dataclass
class AdaptiveSchemaReviewView:
    """How screens and exports show a adaptive schema review."""

    code: str
    name_text: str
    column: str
    country_text: str
    label: str
    amount_text: str
    status_label: str


def to_adaptive_schema_review_view(item: AdaptiveSchemaReview) -> AdaptiveSchemaReviewView:
    return AdaptiveSchemaReviewView(
        code=item.code,
        name_text=item.name,
        column=truncate(item.column, 80),
        country_text=item.country,
        label=truncate(item.label, 40),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schema_review_views(items: list[AdaptiveSchemaReview]) -> list[AdaptiveSchemaReviewView]:
    views: list[AdaptiveSchemaReviewView] = []
    for item in items:
        views.append(to_adaptive_schema_review_view(item))
    return views


def sum_adaptive_schema_review_view(view: AdaptiveSchemaReviewView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class AdaptiveSchemaReviewManager:
    """Moves adaptive schema reviews through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSchemaReviewStore
    validator: AdaptiveSchemaReviewValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveSchemaReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema review {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSchemaReviewStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSchemaReviewStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema review {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_schema_review_manager(
    store: AdaptiveSchemaReviewStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveSchemaReviewManager:
    return AdaptiveSchemaReviewManager(
        store=store,
        validator=default_adaptive_schema_review_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_schema_review_engine(flags),
    )


def adaptive_schema_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_schema_review_code(code: str) -> str:
    """Puts a adaptive schema review code in its canonical ASR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASR-"):
        return clean
    return f"ASR-{clean.replace(' ', '-')}"


def adaptive_schema_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_adaptive_schema_review(score: float) -> str:
    """Names the band a adaptive schema review score falls in."""
    if score < 29.5:
        return "medium"
    if score < 66.2:
        return "watch"
    return "minimal"


def summarize_schema_targets_for_review(items: list[SchemaTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_adaptive_schema_reviews_from_target(items: list[SchemaTarget]) -> list[AdaptiveSchemaReview]:
    out: list[AdaptiveSchemaReview] = []
    for item in items:
        derived = new_adaptive_schema_review(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_adaptive_schema_review(item: AdaptiveSchemaReview) -> str:
    return normalize_schema_preference_code(item.code)
