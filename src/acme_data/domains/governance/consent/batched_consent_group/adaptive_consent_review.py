"""Adaptive consent reviews: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.variance.audit_variance import audit_variance_weight
from acme_data.domains.governance.audit.variance.default_audit_metric import DefaultAuditMetric
from acme_data.domains.governance.consent.tier.consent_tier import ConsentTier, consent_tier_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveConsentReviewStatus(StrEnum):
    """Where a adaptive consent review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveConsentReview:
    """A adaptive consent review as the consent team keeps it."""

    code: str
    name: str
    ceiling: float
    created_at: int
    owner_team: str
    status: AdaptiveConsentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsentReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsentReviewStatus) -> bool:
        match self.status:
            case AdaptiveConsentReviewStatus.CREATED:
                return next_ == AdaptiveConsentReviewStatus.VALIDATED or next_ == AdaptiveConsentReviewStatus.PUBLISHED
            case AdaptiveConsentReviewStatus.VALIDATED:
                return next_ == AdaptiveConsentReviewStatus.PUBLISHED or next_ == AdaptiveConsentReviewStatus.RETIRED
            case AdaptiveConsentReviewStatus.PUBLISHED:
                return next_ == AdaptiveConsentReviewStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveConsentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consent review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.ceiling + float(self.created_at), 2)

    def copy(self) -> AdaptiveConsentReview:
        return AdaptiveConsentReview(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            created_at=self.created_at,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_consent_review(code: str, name: str) -> AdaptiveConsentReview:
    """Starts a adaptive consent review in status created."""
    return AdaptiveConsentReview(
        code=code,
        name=name,
        ceiling=0.0,
        created_at=0,
        owner_team="",
        status=AdaptiveConsentReviewStatus.CREATED,
    )


class AdaptiveConsentReviewRule(Protocol):
    """A rule a adaptive consent review must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConsentReview) -> list[str]: ...


@dataclass
class AdaptiveConsentReviewCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveConsentReview) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveConsentReviewRequiredNameRule:
    message: str

    def check(self, item: AdaptiveConsentReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsentReviewNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentReviewCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveConsentReview) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveConsentReviewRequiredOwnerTeamRule:
    message: str

    def check(self, item: AdaptiveConsentReview) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsentReviewCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentReviewValidator:
    """Runs every rule of a adaptive consent review."""

    rules: list[AdaptiveConsentReviewRule]

    def validate(self, item: AdaptiveConsentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveConsentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConsentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_consent_review_validator() -> AdaptiveConsentReviewValidator:
    return AdaptiveConsentReviewValidator(
        rules=[AdaptiveConsentReviewCeilingRangeRule(min=9.8, max=4376.8), AdaptiveConsentReviewRequiredNameRule(message="adaptive consent review needs this field"), AdaptiveConsentReviewNameLengthRule(max_length=80), AdaptiveConsentReviewCreatedAtRangeRule(min=16, max=86400), AdaptiveConsentReviewRequiredOwnerTeamRule(message="adaptive consent review needs this field"), AdaptiveConsentReviewCodeLengthRule(max_length=120)],
    )


class AdaptiveConsentReviewStore(Protocol):
    """Keeps adaptive consent reviews by code."""

    def find(self, code: str) -> AdaptiveConsentReview | None: ...

    def save(self, item: AdaptiveConsentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveConsentReview]: ...


@dataclass
class MemoryAdaptiveConsentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveConsentReview]
    order: list[str]

    def find(self, code: str) -> AdaptiveConsentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveConsentReview) -> None:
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

    def list(self) -> list[AdaptiveConsentReview]:
        out: list[AdaptiveConsentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_consent_review_store() -> AdaptiveConsentReviewStore:
    return MemoryAdaptiveConsentReviewStore(items={}, order=[])


@dataclass
class CachedAdaptiveConsentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveConsentReviewStore
    entries: dict[str, AdaptiveConsentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveConsentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveConsentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveConsentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveConsentReview]:
        return self.inner.list()


def new_cached_adaptive_consent_review_store(
    inner: MemoryAdaptiveConsentReviewStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveConsentReviewStore:
    return CachedAdaptiveConsentReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveConsentReviewQuery:
    """Selects adaptive consent reviews. Empty fields match all."""

    owner_team: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveConsentReview) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveConsentReview]) -> list[AdaptiveConsentReview]:
        matched: list[AdaptiveConsentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_consent_reviews(
    store: AdaptiveConsentReviewStore,
    query: AdaptiveConsentReviewQuery,
) -> list[AdaptiveConsentReview]:
    return query.apply(store.list())


class AdaptiveConsentReviewFactor(Protocol):
    """One step of the adaptive consent review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConsentReview, value: float) -> float: ...


@dataclass
class MinimumAdaptiveConsentReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveConsentReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveConsentReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConsentReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveConsentReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveConsentReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveConsentReviewEngine:
    """Runs the adaptive consent review steps in order and keeps a trace of each."""

    steps: list[AdaptiveConsentReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveConsentReview) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveConsentReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_consent_review_engine() -> AdaptiveConsentReviewEngine:
    return AdaptiveConsentReviewEngine(
        steps=[MinimumAdaptiveConsentReviewAdjuster(minimum=49.0), PercentAdaptiveConsentReviewAdjuster(percent=-14.6), RoundingAdaptiveConsentReviewAdjuster(step=0.05)],
        trace=[],
        floor=3.7,
        ceiling=48331.1,
    )


@dataclass
class AdaptiveConsentReviewWorkflow:
    """Moves adaptive consent reviews through their life cycle and keeps a journal of what it did."""

    store: AdaptiveConsentReviewStore
    validator: AdaptiveConsentReviewValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveConsentReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent review {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveConsentReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveConsentReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent review {code} not found")
        result = self.engine.run(item)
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


def new_adaptive_consent_review_workflow(
    store: AdaptiveConsentReviewStore,
    clock: Clock,
) -> AdaptiveConsentReviewWorkflow:
    return AdaptiveConsentReviewWorkflow(
        store=store,
        validator=default_adaptive_consent_review_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_consent_review_engine(),
    )


def adaptive_consent_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_consent_review(score: float) -> str:
    """Names the band a adaptive consent review score falls in."""
    if score < 51.4:
        return "critical"
    if score < 58.9:
        return "watch"
    if score < 91.7:
        return "low"
    return "elevated"


def merge_adaptive_consent_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_consent_tiers_for_review(items: list[ConsentTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_adaptive_consent_reviews_from_tier(items: list[ConsentTier]) -> list[AdaptiveConsentReview]:
    out: list[AdaptiveConsentReview] = []
    for item in items:
        derived = new_adaptive_consent_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_adaptive_consent_review_extra(item: AdaptiveConsentReview) -> float:
    return consent_tier_weight(2, True)


def summarize_default_audit_metrics_for_review(items: list[DefaultAuditMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_adaptive_consent_reviews_from_metric(items: list[DefaultAuditMetric]) -> list[AdaptiveConsentReview]:
    out: list[AdaptiveConsentReview] = []
    for item in items:
        derived = new_adaptive_consent_review(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_adaptive_consent_review(item: AdaptiveConsentReview) -> float:
    return audit_variance_weight(7, True)
