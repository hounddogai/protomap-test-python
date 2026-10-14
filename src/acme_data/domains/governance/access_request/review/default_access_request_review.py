"""Default access request reviews: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.ledger.strict_masking_rule_ledger import (
    StrictMaskingRuleLedger,
    strict_masking_rule_ledger_bucket,
)
from acme_data.domains.governance.purpose.tier.purpose_record import purpose_record_bucket
from acme_data.domains.governance.purpose.tier.weighted_purpose_rule import WeightedPurposeRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultAccessRequestReviewStatus(StrEnum):
    """Where a default access request review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultAccessRequestReview:
    """A default access request review. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    amount: float
    minimum: float
    budget: float
    retries: int
    quantity: int
    status: DefaultAccessRequestReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAccessRequestReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultAccessRequestReviewStatus) -> bool:
        match self.status:
            case DefaultAccessRequestReviewStatus.OPEN:
                match next_:
                    case DefaultAccessRequestReviewStatus.RESOLVED | DefaultAccessRequestReviewStatus.REOPENED:
                        return True
                return False
            case DefaultAccessRequestReviewStatus.IN_REVIEW:
                match next_:
                    case DefaultAccessRequestReviewStatus.RESOLVED | DefaultAccessRequestReviewStatus.REOPENED:
                        return True
                return False
            case DefaultAccessRequestReviewStatus.RESOLVED:
                match next_:
                    case DefaultAccessRequestReviewStatus.REOPENED | DefaultAccessRequestReviewStatus.ARCHIVED:
                        return True
                return False
            case DefaultAccessRequestReviewStatus.REOPENED:
                return next_ == DefaultAccessRequestReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultAccessRequestReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default access request review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(self.budget * float(self.quantity), 2)

    def copy(self) -> DefaultAccessRequestReview:
        return DefaultAccessRequestReview(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            amount=self.amount,
            minimum=self.minimum,
            budget=self.budget,
            retries=self.retries,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_access_request_review(code: str, name: str) -> DefaultAccessRequestReview:
    """Starts a default access request review in status open."""
    return DefaultAccessRequestReview(
        code=code,
        name=name,
        checksum="",
        amount=0.0,
        minimum=0.0,
        budget=0.0,
        retries=0,
        quantity=0,
        status=DefaultAccessRequestReviewStatus.OPEN,
    )


class DefaultAccessRequestReviewRule(Protocol):
    """A rule a default access request review must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAccessRequestReview) -> list[str]: ...


@dataclass
class DefaultAccessRequestReviewRequiredNameRule:
    message: str

    def check(self, item: DefaultAccessRequestReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAccessRequestReviewAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: DefaultAccessRequestReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is too long"]
        return []


@dataclass
class DefaultAccessRequestReviewChecksumLengthRule:
    max_length: int

    def check(self, item: DefaultAccessRequestReview) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAccessRequestReviewValidator:
    """Runs every rule of a default access request review."""

    rules: list[DefaultAccessRequestReviewRule]

    def validate(self, item: DefaultAccessRequestReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultAccessRequestReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAccessRequestReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_access_request_review_validator() -> DefaultAccessRequestReviewValidator:
    return DefaultAccessRequestReviewValidator(
        rules=[DefaultAccessRequestReviewRequiredNameRule(message="default access request review needs this field"), DefaultAccessRequestReviewAllowedChecksumRule(allowed=["adaptive", "legacy"]), DefaultAccessRequestReviewChecksumLengthRule(max_length=16)],
    )


class DefaultAccessRequestReviewStore(Protocol):
    """Keeps default access request reviews by code."""

    def find(self, code: str) -> DefaultAccessRequestReview | None: ...

    def save(self, item: DefaultAccessRequestReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAccessRequestReview]: ...


@dataclass
class MemoryDefaultAccessRequestReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAccessRequestReview]
    order: list[str]

    def find(self, code: str) -> DefaultAccessRequestReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAccessRequestReview) -> None:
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

    def list(self) -> list[DefaultAccessRequestReview]:
        out: list[DefaultAccessRequestReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_access_request_review_store() -> DefaultAccessRequestReviewStore:
    return MemoryDefaultAccessRequestReviewStore(items={}, order=[])


@dataclass
class CachedDefaultAccessRequestReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAccessRequestReviewStore
    entries: dict[str, DefaultAccessRequestReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAccessRequestReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAccessRequestReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAccessRequestReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAccessRequestReview]:
        return self.inner.list()


def new_cached_default_access_request_review_store(
    inner: MemoryDefaultAccessRequestReviewStore,
    ttl: int,
    clock: Clock,
) -> DefaultAccessRequestReviewStore:
    return CachedDefaultAccessRequestReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAccessRequestReviewQuery:
    """Selects default access request reviews. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAccessRequestReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAccessRequestReview]) -> list[DefaultAccessRequestReview]:
        matched: list[DefaultAccessRequestReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_access_request_reviews(
    store: DefaultAccessRequestReviewStore,
    query: DefaultAccessRequestReviewQuery,
) -> list[DefaultAccessRequestReview]:
    return query.apply(store.list())


class DefaultAccessRequestReviewFactor(Protocol):
    """One step of the default access request review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAccessRequestReview, value: float) -> float: ...


@dataclass
class DefaultAccessRequestReviewAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: DefaultAccessRequestReview, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class NameDefaultAccessRequestReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultAccessRequestReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultAccessRequestReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultAccessRequestReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultAccessRequestReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultAccessRequestReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultAccessRequestReviewEngine:
    """Runs the default access request review steps in order and keeps a trace of each."""

    steps: list[DefaultAccessRequestReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultAccessRequestReview) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultAccessRequestReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_access_request_review_engine() -> DefaultAccessRequestReviewEngine:
    return DefaultAccessRequestReviewEngine(
        steps=[DefaultAccessRequestReviewAmountOffsetAdjuster(weight=1.53), NameDefaultAccessRequestReviewAdjuster(factors={"south": 0.81, "retail": 1.1}), MinimumDefaultAccessRequestReviewAdjuster(minimum=35.1), PercentDefaultAccessRequestReviewAdjuster(percent=-21.7)],
        trace=[],
        floor=1.6,
        ceiling=31496.1,
    )


@dataclass
class DefaultAccessRequestReviewView:
    """How screens and exports show a default access request review."""

    code: str
    name_text: str
    checksum: str
    amount_text: str
    minimum_text: str
    budget_text: str
    retries_text: str
    quantity: str
    status_label: str


def to_default_access_request_review_view(item: DefaultAccessRequestReview) -> DefaultAccessRequestReviewView:
    return DefaultAccessRequestReviewView(
        code=item.code,
        name_text=item.name,
        checksum=item.checksum,
        amount_text=format(item.amount, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        retries_text=str(item.retries),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_default_access_request_review_views(
    items: list[DefaultAccessRequestReview],
) -> list[DefaultAccessRequestReviewView]:
    views: list[DefaultAccessRequestReviewView] = []
    for item in items:
        views.append(to_default_access_request_review_view(item))
    return views


def sum_default_access_request_review_view(view: DefaultAccessRequestReviewView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_minimum = float(view.minimum_text)
    parsed_budget = float(view.budget_text)
    return parsed_amount + parsed_minimum + parsed_budget


@dataclass
class DefaultAccessRequestReviewReport:
    """Totals of default access request reviews by name."""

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


def build_default_access_request_review_report(
    title: str,
    items: list[DefaultAccessRequestReview],
    clock: Clock,
) -> DefaultAccessRequestReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultAccessRequestReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultAccessRequestReviewService:
    """Moves default access request reviews through their life cycle and keeps a journal of what it did."""

    store: DefaultAccessRequestReviewStore
    validator: DefaultAccessRequestReviewValidator
    clock: Clock
    journal: list[str]
    engine: DefaultAccessRequestReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default access request review {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAccessRequestReviewStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default access request review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAccessRequestReviewStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default access request review {code} not found")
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


def new_default_access_request_review_service(
    store: DefaultAccessRequestReviewStore,
    clock: Clock,
) -> DefaultAccessRequestReviewService:
    return DefaultAccessRequestReviewService(
        store=store,
        validator=default_default_access_request_review_validator(),
        clock=clock,
        journal=[],
        engine=default_default_access_request_review_engine(),
    )


def merge_default_access_request_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_access_request_review(score: float) -> str:
    """Names the band a default access request review score falls in."""
    if score < 8.5:
        return "critical"
    if score < 80.6:
        return "high"
    if score < 87.1:
        return "watch"
    return "medium"


def probe_default_access_request_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-access-request-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_masking_rule_ledgers_for_review(items: list[StrictMaskingRuleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_access_request_reviews_from_ledger(
    items: list[StrictMaskingRuleLedger],
) -> list[DefaultAccessRequestReview]:
    out: list[DefaultAccessRequestReview] = []
    for item in items:
        derived = new_default_access_request_review(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_default_access_request_review(item: DefaultAccessRequestReview) -> str:
    return strict_masking_rule_ledger_bucket(item.weighted_total())


def summarize_weighted_purpose_rules_for_review(items: list[WeightedPurposeRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_default_access_request_reviews_from_rule(
    items: list[WeightedPurposeRule],
) -> list[DefaultAccessRequestReview]:
    out: list[DefaultAccessRequestReview] = []
    for item in items:
        derived = new_default_access_request_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_default_access_request_review(item: DefaultAccessRequestReview) -> str:
    return purpose_record_bucket(item.weighted_total())
