"""Regional training run reviews: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.baseline.default_feature_view_tier import (
    normalize_default_feature_view_tier_code,
)
from acme_data.domains.mlops.feature_view.baseline.feature_view_baseline import FeatureViewBaseline
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalTrainingRunReviewStatus(StrEnum):
    """Where a regional training run review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalTrainingRunReview:
    """One regional training run review, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    phone: str
    approved: bool
    notes: str
    sequence: int
    accuracy: float
    batch_size: int
    attributes: dict[str, str]
    segment: str
    status: RegionalTrainingRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTrainingRunReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalTrainingRunReviewStatus) -> bool:
        match self.status:
            case RegionalTrainingRunReviewStatus.IDLE:
                return next_ == RegionalTrainingRunReviewStatus.DRAINING
            case RegionalTrainingRunReviewStatus.WARMING:
                return next_ == RegionalTrainingRunReviewStatus.DRAINING
            case RegionalTrainingRunReviewStatus.READY:
                match next_:
                    case RegionalTrainingRunReviewStatus.DRAINING | RegionalTrainingRunReviewStatus.STOPPED:
                        return True
                return False
            case RegionalTrainingRunReviewStatus.DRAINING:
                match next_:
                    case RegionalTrainingRunReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalTrainingRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional training run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.batch_size) * self.accuracy, 2)

    def copy(self) -> RegionalTrainingRunReview:
        return RegionalTrainingRunReview(
            code=self.code,
            name=self.name,
            drift=self.drift,
            phone=self.phone,
            approved=self.approved,
            notes=self.notes,
            sequence=self.sequence,
            accuracy=self.accuracy,
            batch_size=self.batch_size,
            attributes=self.attributes,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_training_run_review(code: str, name: str) -> RegionalTrainingRunReview:
    """Starts a regional training run review in status idle."""
    return RegionalTrainingRunReview(
        code=code,
        name=name,
        drift=0.0,
        phone="",
        approved=False,
        notes="",
        sequence=0,
        accuracy=0.0,
        batch_size=0,
        attributes={},
        segment="",
        status=RegionalTrainingRunReviewStatus.IDLE,
    )


class RegionalTrainingRunReviewRule(Protocol):
    """A rule a regional training run review must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTrainingRunReview) -> list[str]: ...


@dataclass
class RegionalTrainingRunReviewNotesLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunReview) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunReviewRequiredNotesRule:
    message: str

    def check(self, item: RegionalTrainingRunReview) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunReviewRequiredCodeRule:
    message: str

    def check(self, item: RegionalTrainingRunReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunReviewAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTrainingRunReview) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTrainingRunReviewValidator:
    """Runs every rule of a regional training run review."""

    rules: list[RegionalTrainingRunReviewRule]

    def validate(self, item: RegionalTrainingRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalTrainingRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTrainingRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_training_run_review_validator() -> RegionalTrainingRunReviewValidator:
    return RegionalTrainingRunReviewValidator(
        rules=[RegionalTrainingRunReviewNotesLengthRule(max_length=1000), RegionalTrainingRunReviewRequiredNotesRule(message="regional training run review needs an entry"), RegionalTrainingRunReviewRequiredCodeRule(message="regional training run review needs a value"), RegionalTrainingRunReviewAccuracyRangeRule(min=2.8, max=3581.9)],
    )


class RegionalTrainingRunReviewStore(Protocol):
    """Keeps regional training run reviews by code."""

    def find(self, code: str) -> RegionalTrainingRunReview | None: ...

    def save(self, item: RegionalTrainingRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTrainingRunReview]: ...


@dataclass
class MemoryRegionalTrainingRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTrainingRunReview]
    order: list[str]

    def find(self, code: str) -> RegionalTrainingRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTrainingRunReview) -> None:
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

    def list(self) -> list[RegionalTrainingRunReview]:
        out: list[RegionalTrainingRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_training_run_review_store() -> RegionalTrainingRunReviewStore:
    return MemoryRegionalTrainingRunReviewStore(items={}, order=[])


@dataclass
class CachedRegionalTrainingRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTrainingRunReviewStore
    entries: dict[str, RegionalTrainingRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTrainingRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTrainingRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTrainingRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTrainingRunReview]:
        return self.inner.list()


def new_cached_regional_training_run_review_store(
    inner: MemoryRegionalTrainingRunReviewStore,
    ttl: int,
    clock: Clock,
) -> RegionalTrainingRunReviewStore:
    return CachedRegionalTrainingRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTrainingRunReviewQuery:
    """Selects regional training run reviews. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTrainingRunReview) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTrainingRunReview]) -> list[RegionalTrainingRunReview]:
        matched: list[RegionalTrainingRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_training_run_reviews(
    store: RegionalTrainingRunReviewStore,
    query: RegionalTrainingRunReviewQuery,
) -> list[RegionalTrainingRunReview]:
    return query.apply(store.list())


class RegionalTrainingRunReviewAdjuster(Protocol):
    """One step of the regional training run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTrainingRunReview, value: float) -> float: ...


@dataclass
class TieredRegionalTrainingRunReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalTrainingRunReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentRegionalTrainingRunReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RegionalTrainingRunReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalTrainingRunReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalTrainingRunReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalTrainingRunReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalTrainingRunReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalTrainingRunReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalTrainingRunReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalTrainingRunReviewEngine:
    """Runs the regional training run review steps in order and keeps a trace of each."""

    steps: list[RegionalTrainingRunReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalTrainingRunReview) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalTrainingRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_training_run_review_engine(flags: Registry) -> RegionalTrainingRunReviewEngine:
    return RegionalTrainingRunReviewEngine(
        steps=[TieredRegionalTrainingRunReviewAdjuster(bounds=[7601.0, 7972.0, 8034.0], rates=[1.08, 1.07, 0.83]), SegmentRegionalTrainingRunReviewAdjuster(factors={"retail": 1.36, "central": 0.74, "east": 1.16}), RoundingRegionalTrainingRunReviewAdjuster(step=5.0), FlaggedRegionalTrainingRunReviewAdjuster(flags=flags, flag="regional-training-run-review-lenient", percent=-2.3), MinimumRegionalTrainingRunReviewAdjuster(minimum=10.9)],
        trace=[],
        floor=0.1,
        ceiling=31374.1,
    )


@dataclass
class RegionalTrainingRunReviewView:
    """How screens and exports show a regional training run review."""

    code: str
    name: str
    drift: str
    phone_text: str
    approved: str
    notes: str
    sequence: str
    accuracy: str
    batch_size: str
    segment: str
    status_label: str


def to_regional_training_run_review_view(item: RegionalTrainingRunReview) -> RegionalTrainingRunReviewView:
    return RegionalTrainingRunReviewView(
        code=truncate(item.code, 120),
        name=item.name,
        drift=format(item.drift, ".2f"),
        phone_text=item.phone,
        approved=f"{item.approved}",
        notes=truncate(item.notes, 80),
        sequence=str(item.sequence),
        accuracy=format(item.accuracy, ".2f"),
        batch_size=str(item.batch_size),
        segment=truncate(item.segment, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_training_run_review_views(
    items: list[RegionalTrainingRunReview],
) -> list[RegionalTrainingRunReviewView]:
    views: list[RegionalTrainingRunReviewView] = []
    for item in items:
        views.append(to_regional_training_run_review_view(item))
    return views


def sum_regional_training_run_review_view(view: RegionalTrainingRunReviewView) -> float:
    parsed_drift = float(view.drift)
    parsed_sequence = int(view.sequence)
    parsed_accuracy = float(view.accuracy)
    return parsed_drift + float(parsed_sequence) + parsed_accuracy


@dataclass
class RegionalTrainingRunReviewService:
    """Moves regional training run reviews through their life cycle and keeps a journal of what it did."""

    store: RegionalTrainingRunReviewStore
    validator: RegionalTrainingRunReviewValidator
    clock: Clock
    journal: list[str]
    engine: RegionalTrainingRunReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional training run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTrainingRunReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional training run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTrainingRunReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional training run review {code} not found")
        result = self.engine.evaluate(item)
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


def new_regional_training_run_review_service(
    store: RegionalTrainingRunReviewStore,
    clock: Clock,
    flags: Registry,
) -> RegionalTrainingRunReviewService:
    return RegionalTrainingRunReviewService(
        store=store,
        validator=default_regional_training_run_review_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_training_run_review_engine(flags),
    )


def probe_regional_training_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-training-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_training_run_review_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_training_run_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93286.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93286.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_regional_training_run_review(score: float) -> str:
    """Names the band a regional training run review score falls in."""
    if score < 28.6:
        return "medium"
    if score < 42.8:
        return "low"
    if score < 69.5:
        return "ok"
    if score < 72.1:
        return "elevated"
    return "watch"


def summarize_feature_view_baselines_for_review(items: list[FeatureViewBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_training_run_reviews_from_baseline(
    items: list[FeatureViewBaseline],
) -> list[RegionalTrainingRunReview]:
    out: list[RegionalTrainingRunReview] = []
    for item in items:
        derived = new_regional_training_run_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_regional_training_run_review(item: RegionalTrainingRunReview) -> str:
    return normalize_default_feature_view_tier_code(item.code)
