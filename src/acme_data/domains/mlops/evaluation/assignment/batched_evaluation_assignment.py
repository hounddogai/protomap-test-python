"""Batched evaluation assignments: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedEvaluationAssignmentStatus(StrEnum):
    """Where a batched evaluation assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedEvaluationAssignment:
    """The record of a batched evaluation assignment and its current status."""

    code: str
    name: str
    dataset_id: str
    ratio: float
    limit: int
    phone: str
    grace_days: int
    active: bool
    status: BatchedEvaluationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedEvaluationAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedEvaluationAssignmentStatus) -> bool:
        match self.status:
            case BatchedEvaluationAssignmentStatus.OPEN:
                match next_:
                    case BatchedEvaluationAssignmentStatus.IN_REVIEW | BatchedEvaluationAssignmentStatus.REOPENED:
                        return True
                return False
            case BatchedEvaluationAssignmentStatus.IN_REVIEW:
                return next_ == BatchedEvaluationAssignmentStatus.REOPENED or next_ == BatchedEvaluationAssignmentStatus.ARCHIVED
            case BatchedEvaluationAssignmentStatus.RESOLVED:
                return next_ == BatchedEvaluationAssignmentStatus.ARCHIVED
            case BatchedEvaluationAssignmentStatus.REOPENED:
                match next_:
                    case BatchedEvaluationAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedEvaluationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched evaluation assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(self.ratio + float(self.limit), 2)

    def copy(self) -> BatchedEvaluationAssignment:
        return BatchedEvaluationAssignment(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            limit=self.limit,
            phone=self.phone,
            grace_days=self.grace_days,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_evaluation_assignment(code: str, name: str) -> BatchedEvaluationAssignment:
    """Starts a batched evaluation assignment in status open."""
    return BatchedEvaluationAssignment(
        code=code,
        name=name,
        dataset_id="",
        ratio=0.0,
        limit=0,
        phone="",
        grace_days=0,
        active=False,
        status=BatchedEvaluationAssignmentStatus.OPEN,
    )


class BatchedEvaluationAssignmentRule(Protocol):
    """A rule a batched evaluation assignment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedEvaluationAssignment) -> list[str]: ...


@dataclass
class BatchedEvaluationAssignmentRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedEvaluationAssignment) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedEvaluationAssignmentDatasetIdLengthRule:
    max_length: int

    def check(self, item: BatchedEvaluationAssignment) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedEvaluationAssignmentGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: BatchedEvaluationAssignment) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class BatchedEvaluationAssignmentValidator:
    """Runs every rule of a batched evaluation assignment."""

    rules: list[BatchedEvaluationAssignmentRule]

    def validate(self, item: BatchedEvaluationAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedEvaluationAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedEvaluationAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_evaluation_assignment_validator() -> BatchedEvaluationAssignmentValidator:
    return BatchedEvaluationAssignmentValidator(
        rules=[BatchedEvaluationAssignmentRatioRangeRule(min=4.2, max=906.4), BatchedEvaluationAssignmentDatasetIdLengthRule(max_length=32), BatchedEvaluationAssignmentGraceDaysRangeRule(min=16, max=64)],
    )


class BatchedEvaluationAssignmentStore(Protocol):
    """Keeps batched evaluation assignments by code."""

    def find(self, code: str) -> BatchedEvaluationAssignment | None: ...

    def save(self, item: BatchedEvaluationAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedEvaluationAssignment]: ...


@dataclass
class MemoryBatchedEvaluationAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedEvaluationAssignment]
    order: list[str]

    def find(self, code: str) -> BatchedEvaluationAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedEvaluationAssignment) -> None:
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

    def list(self) -> list[BatchedEvaluationAssignment]:
        out: list[BatchedEvaluationAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_evaluation_assignment_store() -> BatchedEvaluationAssignmentStore:
    return MemoryBatchedEvaluationAssignmentStore(items={}, order=[])


@dataclass
class CachedBatchedEvaluationAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedEvaluationAssignmentStore
    entries: dict[str, BatchedEvaluationAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedEvaluationAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedEvaluationAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedEvaluationAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedEvaluationAssignment]:
        return self.inner.list()


def new_cached_batched_evaluation_assignment_store(
    inner: MemoryBatchedEvaluationAssignmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedEvaluationAssignmentStore:
    return CachedBatchedEvaluationAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedEvaluationAssignmentQuery:
    """Selects batched evaluation assignments. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedEvaluationAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedEvaluationAssignment]) -> list[BatchedEvaluationAssignment]:
        matched: list[BatchedEvaluationAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_evaluation_assignments(
    store: BatchedEvaluationAssignmentStore,
    query: BatchedEvaluationAssignmentQuery,
) -> list[BatchedEvaluationAssignment]:
    return query.apply(store.list())


class BatchedEvaluationAssignmentModifier(Protocol):
    """One step of the batched evaluation assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedEvaluationAssignment, value: float) -> float: ...


@dataclass
class MinimumBatchedEvaluationAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedEvaluationAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBatchedEvaluationAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedEvaluationAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedEvaluationAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedEvaluationAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameBatchedEvaluationAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedEvaluationAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedEvaluationAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedEvaluationAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedEvaluationAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedEvaluationAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedEvaluationAssignmentEngine:
    """Runs the batched evaluation assignment steps in order and keeps a trace of each."""

    steps: list[BatchedEvaluationAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedEvaluationAssignment) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[BatchedEvaluationAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_evaluation_assignment_engine(flags: Registry) -> BatchedEvaluationAssignmentEngine:
    return BatchedEvaluationAssignmentEngine(
        steps=[MinimumBatchedEvaluationAssignmentAdjuster(minimum=23.7), FlaggedBatchedEvaluationAssignmentAdjuster(flags=flags, flag="batched-evaluation-assignment-seasonal", percent=2.5), TieredBatchedEvaluationAssignmentAdjuster(bounds=[1156.0, 9523.0], rates=[1.19, 1.13]), NameBatchedEvaluationAssignmentAdjuster(factors={"east": 1.08, "retail": 0.86, "online": 0.8}), PercentBatchedEvaluationAssignmentAdjuster(percent=-16.9), RoundingBatchedEvaluationAssignmentAdjuster(step=5.0)],
        trace=[],
        floor=2.5,
        ceiling=6185.9,
    )


@dataclass
class BatchedEvaluationAssignmentView:
    """How screens and exports show a batched evaluation assignment."""

    code: str
    name_text: str
    dataset_id_text: str
    ratio_text: str
    limit: str
    phone: str
    grace_days_text: str
    active: str
    status_label: str


def to_batched_evaluation_assignment_view(item: BatchedEvaluationAssignment) -> BatchedEvaluationAssignmentView:
    return BatchedEvaluationAssignmentView(
        code=item.code,
        name_text=item.name,
        dataset_id_text=item.dataset_id,
        ratio_text=format(item.ratio, ".2f"),
        limit=str(item.limit),
        phone=item.phone,
        grace_days_text=str(item.grace_days),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_evaluation_assignment_views(
    items: list[BatchedEvaluationAssignment],
) -> list[BatchedEvaluationAssignmentView]:
    views: list[BatchedEvaluationAssignmentView] = []
    for item in items:
        views.append(to_batched_evaluation_assignment_view(item))
    return views


def sum_batched_evaluation_assignment_view(view: BatchedEvaluationAssignmentView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_limit = int(view.limit)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_ratio + float(parsed_limit) + float(parsed_grace_days)


@dataclass
class BatchedEvaluationAssignmentManager:
    """Moves batched evaluation assignments through their life cycle and keeps a journal of what it did."""

    store: BatchedEvaluationAssignmentStore
    validator: BatchedEvaluationAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: BatchedEvaluationAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedEvaluationAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedEvaluationAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation assignment {code} not found")
        result = self.engine.compute(item)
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


def new_batched_evaluation_assignment_manager(
    store: BatchedEvaluationAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> BatchedEvaluationAssignmentManager:
    return BatchedEvaluationAssignmentManager(
        store=store,
        validator=default_batched_evaluation_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_evaluation_assignment_engine(flags),
    )


def batched_evaluation_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_batched_evaluation_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_evaluation_assignment_code(code: str) -> str:
    """Puts a batched evaluation assignment code in its canonical BEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BEA-"):
        return clean
    return f"BEA-{clean.replace(' ', '-')}"


def probe_batched_evaluation_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-evaluation-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
