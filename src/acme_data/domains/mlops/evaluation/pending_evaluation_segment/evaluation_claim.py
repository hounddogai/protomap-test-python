"""Evaluation claims: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_adjustment.evaluation_reservation import EvaluationReservation
from acme_data.domains.mlops.evaluation.evaluation_adjustment.primary_evaluation_adjustment import (
    normalize_primary_evaluation_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationClaimStatus(StrEnum):
    """Where a evaluation claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class EvaluationClaim:
    """A evaluation claim as the evaluation team keeps it."""

    code: str
    label: str
    retries: int
    source: str
    owner_team: str
    threshold: float
    sequence: int
    pinned: bool
    null_ratio: float
    description: str
    status: EvaluationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: EvaluationClaimStatus) -> bool:
        match self.status:
            case EvaluationClaimStatus.OPEN:
                return next_ == EvaluationClaimStatus.REOPENED
            case EvaluationClaimStatus.IN_REVIEW:
                return next_ == EvaluationClaimStatus.ARCHIVED
            case EvaluationClaimStatus.RESOLVED:
                match next_:
                    case EvaluationClaimStatus.REOPENED | EvaluationClaimStatus.ARCHIVED:
                        return True
                return False
            case EvaluationClaimStatus.REOPENED:
                return next_ == EvaluationClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: EvaluationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) + self.threshold, 2)

    def copy(self) -> EvaluationClaim:
        return EvaluationClaim(
            code=self.code,
            label=self.label,
            retries=self.retries,
            source=self.source,
            owner_team=self.owner_team,
            threshold=self.threshold,
            sequence=self.sequence,
            pinned=self.pinned,
            null_ratio=self.null_ratio,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_evaluation_claim(code: str, label: str) -> EvaluationClaim:
    """Starts a evaluation claim in status open."""
    return EvaluationClaim(
        code=code,
        label=label,
        retries=0,
        source="",
        owner_team="",
        threshold=0.0,
        sequence=0,
        pinned=False,
        null_ratio=0.0,
        description="",
        status=EvaluationClaimStatus.OPEN,
    )


class EvaluationClaimRule(Protocol):
    """A rule a evaluation claim must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationClaim) -> list[str]: ...


@dataclass
class EvaluationClaimRequiredSourceRule:
    message: str

    def check(self, item: EvaluationClaim) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationClaimSourceLengthRule:
    max_length: int

    def check(self, item: EvaluationClaim) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationClaimRequiredOwnerTeamRule:
    message: str

    def check(self, item: EvaluationClaim) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationClaimLabelLengthRule:
    max_length: int

    def check(self, item: EvaluationClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationClaimValidator:
    """Runs every rule of a evaluation claim."""

    rules: list[EvaluationClaimRule]

    def validate(self, item: EvaluationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_claim_validator() -> EvaluationClaimValidator:
    return EvaluationClaimValidator(
        rules=[EvaluationClaimRequiredSourceRule(message="evaluation claim needs a value"), EvaluationClaimSourceLengthRule(max_length=1000), EvaluationClaimRequiredOwnerTeamRule(message="evaluation claim needs a value"), EvaluationClaimLabelLengthRule(max_length=255)],
    )


class EvaluationClaimStore(Protocol):
    """Keeps evaluation claims by code."""

    def find(self, code: str) -> EvaluationClaim | None: ...

    def save(self, item: EvaluationClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationClaim]: ...


@dataclass
class MemoryEvaluationClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationClaim]
    order: list[str]

    def find(self, code: str) -> EvaluationClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationClaim) -> None:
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

    def list(self) -> list[EvaluationClaim]:
        out: list[EvaluationClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_claim_store() -> EvaluationClaimStore:
    return MemoryEvaluationClaimStore(items={}, order=[])


@dataclass
class CachedEvaluationClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationClaimStore
    entries: dict[str, EvaluationClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationClaim]:
        return self.inner.list()


def new_cached_evaluation_claim_store(
    inner: MemoryEvaluationClaimStore,
    ttl: int,
    clock: Clock,
) -> EvaluationClaimStore:
    return CachedEvaluationClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationClaimQuery:
    """Selects evaluation claims. Empty fields match all."""

    source: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationClaim) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationClaim]) -> list[EvaluationClaim]:
        matched: list[EvaluationClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_claims(store: EvaluationClaimStore, query: EvaluationClaimQuery) -> list[EvaluationClaim]:
    return query.apply(store.list())


class EvaluationClaimModifier(Protocol):
    """One step of the evaluation claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationClaim, value: float) -> float: ...


@dataclass
class RoundingEvaluationClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumEvaluationClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class EvaluationClaimSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: EvaluationClaim, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class TieredEvaluationClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedEvaluationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapEvaluationClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class EvaluationClaimEngine:
    """Runs the evaluation claim steps in order and keeps a trace of each."""

    steps: list[EvaluationClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: EvaluationClaim) -> float:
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

    def evaluate_all(self, items: list[EvaluationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_evaluation_claim_engine(flags: Registry) -> EvaluationClaimEngine:
    return EvaluationClaimEngine(
        steps=[RoundingEvaluationClaimAdjuster(step=0.05), MinimumEvaluationClaimAdjuster(minimum=32.1), EvaluationClaimSequenceOffsetAdjuster(weight=1.18), TieredEvaluationClaimAdjuster(bounds=[2428.0, 6456.0, 8108.0], rates=[1.0, 0.88, 0.96]), FlaggedEvaluationClaimAdjuster(flags=flags, flag="evaluation-claim-scheduled", percent=2.4), CapEvaluationClaimAdjuster(cap=3543.0)],
        trace=[],
        floor=0.8,
        ceiling=54137.7,
    )


@dataclass
class EvaluationClaimReport:
    """Totals of evaluation claims by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_evaluation_claim_report(title: str, items: list[EvaluationClaim], clock: Clock) -> EvaluationClaimReport:
    groups: dict[str, list[EvaluationClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[EvaluationClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return EvaluationClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_evaluation_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_evaluation_reservations_for_claim(items: list[EvaluationReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_evaluation_claims_from_reservation(items: list[EvaluationReservation]) -> list[EvaluationClaim]:
    out: list[EvaluationClaim] = []
    for item in items:
        derived = new_evaluation_claim(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_evaluation_claim(item: EvaluationClaim) -> str:
    return normalize_primary_evaluation_adjustment_code(item.code)
