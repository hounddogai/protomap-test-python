"""Dead letter assignments: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.checkpoint.rolling_consumer_lag_checkpoint import (
    rolling_consumer_lag_checkpoint_weight,
)
from acme_data.domains.streaming.consumer_lag.checkpoint.seasonal_consumer_lag_review import (
    SeasonalConsumerLagReview,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DeadLetterAssignmentStatus(StrEnum):
    """Where a dead letter assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterAssignment:
    """A dead letter assignment. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    sequence: int
    dataset_id: str
    phone: str
    null_ratio: float
    tags: list[str]
    amount: float
    score: float
    weight: float
    status: DeadLetterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterAssignmentStatus) -> bool:
        match self.status:
            case DeadLetterAssignmentStatus.PROPOSED:
                return next_ == DeadLetterAssignmentStatus.APPROVED or next_ == DeadLetterAssignmentStatus.WITHDRAWN
            case DeadLetterAssignmentStatus.APPROVED:
                return next_ == DeadLetterAssignmentStatus.WITHDRAWN
            case DeadLetterAssignmentStatus.REJECTED:
                return next_ == DeadLetterAssignmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeadLetterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.null_ratio - self.score, 2)

    def copy(self) -> DeadLetterAssignment:
        return DeadLetterAssignment(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            phone=self.phone,
            null_ratio=self.null_ratio,
            tags=self.tags,
            amount=self.amount,
            score=self.score,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_assignment(code: str, name: str) -> DeadLetterAssignment:
    """Starts a dead letter assignment in status proposed."""
    return DeadLetterAssignment(
        code=code,
        name=name,
        reviewer="",
        sequence=0,
        dataset_id="",
        phone="",
        null_ratio=0.0,
        tags=[],
        amount=0.0,
        score=0.0,
        weight=0.0,
        status=DeadLetterAssignmentStatus.PROPOSED,
    )


class DeadLetterAssignmentRule(Protocol):
    """A rule a dead letter assignment must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterAssignment) -> list[str]: ...


@dataclass
class DeadLetterAssignmentReviewerLengthRule:
    max_length: int

    def check(self, item: DeadLetterAssignment) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DeadLetterAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DeadLetterAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterAssignment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterAssignmentRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterAssignmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterAssignment) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterAssignmentValidator:
    """Runs every rule of a dead letter assignment."""

    rules: list[DeadLetterAssignmentRule]

    def validate(self, item: DeadLetterAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_assignment_validator() -> DeadLetterAssignmentValidator:
    return DeadLetterAssignmentValidator(
        rules=[DeadLetterAssignmentReviewerLengthRule(max_length=120), DeadLetterAssignmentTagsLimitRule(max_count=32, banned=[]), DeadLetterAssignmentCodeLengthRule(max_length=86400), DeadLetterAssignmentScoreRangeRule(min=3.5, max=2823.5), DeadLetterAssignmentRequiredCodeRule(message="dead letter assignment needs a value"), DeadLetterAssignmentNullRatioRangeRule(min=9.2, max=3209.7)],
    )


class DeadLetterAssignmentStore(Protocol):
    """Keeps dead letter assignments by code."""

    def find(self, code: str) -> DeadLetterAssignment | None: ...

    def save(self, item: DeadLetterAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterAssignment]: ...


@dataclass
class MemoryDeadLetterAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterAssignment]
    order: list[str]

    def find(self, code: str) -> DeadLetterAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterAssignment) -> None:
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

    def list(self) -> list[DeadLetterAssignment]:
        out: list[DeadLetterAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_assignment_store() -> DeadLetterAssignmentStore:
    return MemoryDeadLetterAssignmentStore(items={}, order=[])


@dataclass
class CachedDeadLetterAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterAssignmentStore
    entries: dict[str, DeadLetterAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterAssignment]:
        return self.inner.list()


def new_cached_dead_letter_assignment_store(
    inner: MemoryDeadLetterAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterAssignmentStore:
    return CachedDeadLetterAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterAssignmentQuery:
    """Selects dead letter assignments. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterAssignment]) -> list[DeadLetterAssignment]:
        matched: list[DeadLetterAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_assignments(
    store: DeadLetterAssignmentStore,
    query: DeadLetterAssignmentQuery,
) -> list[DeadLetterAssignment]:
    return query.apply(store.list())


class DeadLetterAssignmentModifier(Protocol):
    """One step of the dead letter assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterAssignment, value: float) -> float: ...


@dataclass
class NameDeadLetterAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeadLetterAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDeadLetterAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDeadLetterAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDeadLetterAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterAssignmentEngine:
    """Runs the dead letter assignment steps in order and keeps a trace of each."""

    steps: list[DeadLetterAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeadLetterAssignment) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dead_letter_assignment_engine(flags: Registry) -> DeadLetterAssignmentEngine:
    return DeadLetterAssignmentEngine(
        steps=[NameDeadLetterAssignmentAdjuster(factors={"retail": 1.0}), TieredDeadLetterAssignmentAdjuster(bounds=[1472.0, 2720.0, 3215.0, 5545.0], rates=[1.01, 1.02, 1.18, 1.09]), FlaggedDeadLetterAssignmentAdjuster(flags=flags, flag="dead-letter-assignment-strict", percent=-6.4), PercentDeadLetterAssignmentAdjuster(percent=-2.9)],
        trace=[],
        floor=0.8,
        ceiling=49769.0,
    )


@dataclass
class DeadLetterAssignmentView:
    """How screens and exports show a dead letter assignment."""

    code: str
    name_text: str
    reviewer: str
    sequence: str
    dataset_id: str
    phone: str
    null_ratio: str
    amount: str
    score: str
    weight: str
    status_label: str


def to_dead_letter_assignment_view(item: DeadLetterAssignment) -> DeadLetterAssignmentView:
    return DeadLetterAssignmentView(
        code=item.code,
        name_text=truncate(item.name, 40),
        reviewer=item.reviewer,
        sequence=str(item.sequence),
        dataset_id=item.dataset_id,
        phone=item.phone,
        null_ratio=format(item.null_ratio, ".2f"),
        amount=format(item.amount, ".2f"),
        score=format(item.score, ".2f"),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_assignment_views(items: list[DeadLetterAssignment]) -> list[DeadLetterAssignmentView]:
    views: list[DeadLetterAssignmentView] = []
    for item in items:
        views.append(to_dead_letter_assignment_view(item))
    return views


def sum_dead_letter_assignment_view(view: DeadLetterAssignmentView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_null_ratio = float(view.null_ratio)
    parsed_amount = float(view.amount)
    return float(parsed_sequence) + parsed_null_ratio + parsed_amount


@dataclass
class DeadLetterAssignmentWorkflow:
    """Moves dead letter assignments through their life cycle and keeps a journal of what it did."""

    store: DeadLetterAssignmentStore
    validator: DeadLetterAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter assignment {code} not found")
        result = self.engine.run(item)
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


def new_dead_letter_assignment_workflow(
    store: DeadLetterAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterAssignmentWorkflow:
    return DeadLetterAssignmentWorkflow(
        store=store,
        validator=default_dead_letter_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_assignment_engine(flags),
    )


def dead_letter_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def dead_letter_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91013.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91013.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_dead_letter_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dead_letter_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_consumer_lag_reviews_for_assignment(
    items: list[SeasonalConsumerLagReview],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_dead_letter_assignments_from_review(
    items: list[SeasonalConsumerLagReview],
) -> list[DeadLetterAssignment]:
    out: list[DeadLetterAssignment] = []
    for item in items:
        derived = new_dead_letter_assignment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_dead_letter_assignment(item: DeadLetterAssignment) -> float:
    return rolling_consumer_lag_checkpoint_weight(1, True)
