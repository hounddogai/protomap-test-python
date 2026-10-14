"""Adaptive cache entry proposals: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.plan.weighted_dimension_mapping import (
    WeightedDimensionMapping,
    weighted_dimension_mapping_weight,
)
from acme_data.domains.semantic.view.proposal.strict_view_checkpoint import StrictViewCheckpoint
from acme_data.domains.semantic.view.proposal.view_proposal import view_proposal_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class AdaptiveCacheEntryProposalStatus(StrEnum):
    """Where a adaptive cache entry proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveCacheEntryProposal:
    """One adaptive cache entry proposal, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    maximum: float
    attempts: int
    batch_size: int
    duration_minutes: int
    status: AdaptiveCacheEntryProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCacheEntryProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCacheEntryProposalStatus) -> bool:
        match self.status:
            case AdaptiveCacheEntryProposalStatus.PLANNED:
                match next_:
                    case AdaptiveCacheEntryProposalStatus.IN_PROGRESS | AdaptiveCacheEntryProposalStatus.COMPLETED:
                        return True
                return False
            case AdaptiveCacheEntryProposalStatus.SCHEDULED:
                match next_:
                    case AdaptiveCacheEntryProposalStatus.IN_PROGRESS | AdaptiveCacheEntryProposalStatus.CANCELLED:
                        return True
                return False
            case AdaptiveCacheEntryProposalStatus.IN_PROGRESS:
                return next_ == AdaptiveCacheEntryProposalStatus.CANCELLED
            case AdaptiveCacheEntryProposalStatus.COMPLETED:
                return next_ == AdaptiveCacheEntryProposalStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveCacheEntryProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cache entry proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive cache entry proposal'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.maximum * float(self.attempts), 2)

    def copy(self) -> AdaptiveCacheEntryProposal:
        return AdaptiveCacheEntryProposal(
            code=self.code,
            title=self.title,
            segment=self.segment,
            maximum=self.maximum,
            attempts=self.attempts,
            batch_size=self.batch_size,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_cache_entry_proposal(code: str, title: str) -> AdaptiveCacheEntryProposal:
    """Starts a adaptive cache entry proposal in status planned."""
    return AdaptiveCacheEntryProposal(
        code=code,
        title=title,
        segment="",
        maximum=0.0,
        attempts=0,
        batch_size=0,
        duration_minutes=0,
        status=AdaptiveCacheEntryProposalStatus.PLANNED,
    )


class AdaptiveCacheEntryProposalRule(Protocol):
    """A rule a adaptive cache entry proposal must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCacheEntryProposal) -> list[str]: ...


@dataclass
class AdaptiveCacheEntryProposalRequiredSegmentRule:
    message: str

    def check(self, item: AdaptiveCacheEntryProposal) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCacheEntryProposalRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCacheEntryProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCacheEntryProposalCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveCacheEntryProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveCacheEntryProposalDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCacheEntryProposal) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCacheEntryProposalAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCacheEntryProposal) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveCacheEntryProposalBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCacheEntryProposal) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCacheEntryProposalValidator:
    """Runs every rule of a adaptive cache entry proposal."""

    rules: list[AdaptiveCacheEntryProposalRule]

    def validate(self, item: AdaptiveCacheEntryProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveCacheEntryProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCacheEntryProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cache_entry_proposal_validator() -> AdaptiveCacheEntryProposalValidator:
    return AdaptiveCacheEntryProposalValidator(
        rules=[AdaptiveCacheEntryProposalRequiredSegmentRule(message="adaptive cache entry proposal needs an entry"), AdaptiveCacheEntryProposalRequiredCodeRule(message="adaptive cache entry proposal needs this field"), AdaptiveCacheEntryProposalCodePrefixRule(prefix="X"), AdaptiveCacheEntryProposalDurationMinutesRangeRule(min=16, max=32), AdaptiveCacheEntryProposalAttemptsRangeRule(min=80, max=80), AdaptiveCacheEntryProposalBatchSizeRangeRule(min=80, max=80)],
    )


class AdaptiveCacheEntryProposalStore(Protocol):
    """Keeps adaptive cache entry proposals by code."""

    def find(self, code: str) -> AdaptiveCacheEntryProposal | None: ...

    def save(self, item: AdaptiveCacheEntryProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCacheEntryProposal]: ...


@dataclass
class MemoryAdaptiveCacheEntryProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCacheEntryProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveCacheEntryProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCacheEntryProposal) -> None:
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

    def list(self) -> list[AdaptiveCacheEntryProposal]:
        out: list[AdaptiveCacheEntryProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_cache_entry_proposal_store() -> AdaptiveCacheEntryProposalStore:
    return MemoryAdaptiveCacheEntryProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveCacheEntryProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCacheEntryProposalStore
    entries: dict[str, AdaptiveCacheEntryProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCacheEntryProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCacheEntryProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCacheEntryProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCacheEntryProposal]:
        return self.inner.list()


def new_cached_adaptive_cache_entry_proposal_store(
    inner: MemoryAdaptiveCacheEntryProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCacheEntryProposalStore:
    return CachedAdaptiveCacheEntryProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCacheEntryProposalQuery:
    """Selects adaptive cache entry proposals. Empty fields match all."""

    segment: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCacheEntryProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCacheEntryProposal]) -> list[AdaptiveCacheEntryProposal]:
        matched: list[AdaptiveCacheEntryProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_cache_entry_proposals(
    store: AdaptiveCacheEntryProposalStore,
    query: AdaptiveCacheEntryProposalQuery,
) -> list[AdaptiveCacheEntryProposal]:
    return query.apply(store.list())


class AdaptiveCacheEntryProposalAdjuster(Protocol):
    """One step of the adaptive cache entry proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCacheEntryProposal, value: float) -> float: ...


@dataclass
class CapAdaptiveCacheEntryProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveCacheEntryProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentAdaptiveCacheEntryProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveCacheEntryProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAdaptiveCacheEntryProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCacheEntryProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveCacheEntryProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveCacheEntryProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveCacheEntryProposalBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: AdaptiveCacheEntryProposal, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class AdaptiveCacheEntryProposalEngine:
    """Runs the adaptive cache entry proposal steps in order and keeps a trace of each."""

    steps: list[AdaptiveCacheEntryProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveCacheEntryProposal) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCacheEntryProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_cache_entry_proposal_engine() -> AdaptiveCacheEntryProposalEngine:
    return AdaptiveCacheEntryProposalEngine(
        steps=[CapAdaptiveCacheEntryProposalAdjuster(cap=32947.0), SegmentAdaptiveCacheEntryProposalAdjuster(factors={"central": 0.9, "retail": 1.22}), MinimumAdaptiveCacheEntryProposalAdjuster(minimum=36.6), TieredAdaptiveCacheEntryProposalAdjuster(bounds=[609.0, 9325.0], rates=[0.88, 1.18]), AdaptiveCacheEntryProposalBatchSizeOffsetAdjuster(weight=1.66)],
        trace=[],
        floor=0.5,
        ceiling=79410.0,
    )


@dataclass
class AdaptiveCacheEntryProposalView:
    """How screens and exports show a adaptive cache entry proposal."""

    code: str
    title: str
    segment: str
    maximum_text: str
    attempts_text: str
    batch_size: str
    duration_minutes_text: str
    status_label: str


def to_adaptive_cache_entry_proposal_view(item: AdaptiveCacheEntryProposal) -> AdaptiveCacheEntryProposalView:
    return AdaptiveCacheEntryProposalView(
        code=item.code,
        title=item.title,
        segment=item.segment,
        maximum_text=format(item.maximum, ".2f"),
        attempts_text=str(item.attempts),
        batch_size=str(item.batch_size),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_cache_entry_proposal_views(
    items: list[AdaptiveCacheEntryProposal],
) -> list[AdaptiveCacheEntryProposalView]:
    views: list[AdaptiveCacheEntryProposalView] = []
    for item in items:
        views.append(to_adaptive_cache_entry_proposal_view(item))
    return views


def sum_adaptive_cache_entry_proposal_view(view: AdaptiveCacheEntryProposalView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_attempts = int(view.attempts_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_maximum + float(parsed_attempts) + float(parsed_batch_size)


@dataclass
class AdaptiveCacheEntryProposalWorkflow:
    """Moves adaptive cache entry proposals through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCacheEntryProposalStore
    validator: AdaptiveCacheEntryProposalValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveCacheEntryProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cache entry proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCacheEntryProposalStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cache entry proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCacheEntryProposalStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cache entry proposal {code} not found")
        result = self.engine.run(item)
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


def new_adaptive_cache_entry_proposal_workflow(
    store: AdaptiveCacheEntryProposalStore,
    clock: Clock,
) -> AdaptiveCacheEntryProposalWorkflow:
    return AdaptiveCacheEntryProposalWorkflow(
        store=store,
        validator=default_adaptive_cache_entry_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_cache_entry_proposal_engine(),
    )


def normalize_adaptive_cache_entry_proposal_code(code: str) -> str:
    """Puts a adaptive cache entry proposal code in its canonical ACEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACEP-"):
        return clean
    return f"ACEP-{clean.replace(' ', '-')}"


def adaptive_cache_entry_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_view_checkpoints_for_proposal(items: list[StrictViewCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_adaptive_cache_entry_proposals_from_checkpoint(
    items: list[StrictViewCheckpoint],
) -> list[AdaptiveCacheEntryProposal]:
    out: list[AdaptiveCacheEntryProposal] = []
    for item in items:
        derived = new_adaptive_cache_entry_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_adaptive_cache_entry_proposal(item: AdaptiveCacheEntryProposal) -> float:
    return view_proposal_weight(6, True)


def summarize_weighted_dimension_mappings_for_proposal(items: list[WeightedDimensionMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_adaptive_cache_entry_proposals_from_mapping(
    items: list[WeightedDimensionMapping],
) -> list[AdaptiveCacheEntryProposal]:
    out: list[AdaptiveCacheEntryProposal] = []
    for item in items:
        derived = new_adaptive_cache_entry_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_adaptive_cache_entry_proposal(item: AdaptiveCacheEntryProposal) -> float:
    return weighted_dimension_mapping_weight(1, True)
