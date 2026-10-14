"""Adaptive measure proposals: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.quota.primary_cache_entry_segment import (
    PrimaryCacheEntrySegment,
    normalize_primary_cache_entry_segment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveMeasureProposalStatus(StrEnum):
    """Where a adaptive measure proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveMeasureProposal:
    """A adaptive measure proposal as the measure team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    rate: float
    starts_at: int
    ratio: float
    quantity: int
    window_days: int
    retries: int
    status: AdaptiveMeasureProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMeasureProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMeasureProposalStatus) -> bool:
        match self.status:
            case AdaptiveMeasureProposalStatus.OPEN:
                match next_:
                    case AdaptiveMeasureProposalStatus.RESOLVED | AdaptiveMeasureProposalStatus.REOPENED:
                        return True
                return False
            case AdaptiveMeasureProposalStatus.IN_REVIEW:
                match next_:
                    case AdaptiveMeasureProposalStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveMeasureProposalStatus.RESOLVED:
                return next_ == AdaptiveMeasureProposalStatus.REOPENED or next_ == AdaptiveMeasureProposalStatus.ARCHIVED
            case AdaptiveMeasureProposalStatus.REOPENED:
                match next_:
                    case AdaptiveMeasureProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveMeasureProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive measure proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.rate + float(self.quantity), 2)

    def copy(self) -> AdaptiveMeasureProposal:
        return AdaptiveMeasureProposal(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            rate=self.rate,
            starts_at=self.starts_at,
            ratio=self.ratio,
            quantity=self.quantity,
            window_days=self.window_days,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_measure_proposal(code: str, name: str) -> AdaptiveMeasureProposal:
    """Starts a adaptive measure proposal in status open."""
    return AdaptiveMeasureProposal(
        code=code,
        name=name,
        attributes={},
        rate=0.0,
        starts_at=0,
        ratio=0.0,
        quantity=0,
        window_days=0,
        retries=0,
        status=AdaptiveMeasureProposalStatus.OPEN,
    )


class AdaptiveMeasureProposalRule(Protocol):
    """A rule a adaptive measure proposal must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMeasureProposal) -> list[str]: ...


@dataclass
class AdaptiveMeasureProposalRequiredNameRule:
    message: str

    def check(self, item: AdaptiveMeasureProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMeasureProposalCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveMeasureProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMeasureProposalRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveMeasureProposal) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveMeasureProposalRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveMeasureProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMeasureProposalRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveMeasureProposal) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveMeasureProposalNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveMeasureProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMeasureProposalValidator:
    """Runs every rule of a adaptive measure proposal."""

    rules: list[AdaptiveMeasureProposalRule]

    def validate(self, item: AdaptiveMeasureProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveMeasureProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMeasureProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_measure_proposal_validator() -> AdaptiveMeasureProposalValidator:
    return AdaptiveMeasureProposalValidator(
        rules=[AdaptiveMeasureProposalRequiredNameRule(message="adaptive measure proposal needs a value"), AdaptiveMeasureProposalCodeLengthRule(max_length=1000), AdaptiveMeasureProposalRatioRangeRule(min=7.3, max=4093.8), AdaptiveMeasureProposalRequiredCodeRule(message="adaptive measure proposal needs this field"), AdaptiveMeasureProposalRateRangeRule(min=2.0, max=4477.7), AdaptiveMeasureProposalNameLengthRule(max_length=32)],
    )


class AdaptiveMeasureProposalStore(Protocol):
    """Keeps adaptive measure proposals by code."""

    def find(self, code: str) -> AdaptiveMeasureProposal | None: ...

    def save(self, item: AdaptiveMeasureProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMeasureProposal]: ...


@dataclass
class MemoryAdaptiveMeasureProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMeasureProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveMeasureProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMeasureProposal) -> None:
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

    def list(self) -> list[AdaptiveMeasureProposal]:
        out: list[AdaptiveMeasureProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_measure_proposal_store() -> AdaptiveMeasureProposalStore:
    return MemoryAdaptiveMeasureProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveMeasureProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMeasureProposalStore
    entries: dict[str, AdaptiveMeasureProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMeasureProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMeasureProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMeasureProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMeasureProposal]:
        return self.inner.list()


def new_cached_adaptive_measure_proposal_store(
    inner: MemoryAdaptiveMeasureProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMeasureProposalStore:
    return CachedAdaptiveMeasureProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMeasureProposalQuery:
    """Selects adaptive measure proposals. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMeasureProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMeasureProposal]) -> list[AdaptiveMeasureProposal]:
        matched: list[AdaptiveMeasureProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_measure_proposals(
    store: AdaptiveMeasureProposalStore,
    query: AdaptiveMeasureProposalQuery,
) -> list[AdaptiveMeasureProposal]:
    return query.apply(store.list())


@dataclass
class AdaptiveMeasureProposalCoordinator:
    """Moves adaptive measure proposals through their life cycle and keeps a journal of what it did."""

    store: AdaptiveMeasureProposalStore
    validator: AdaptiveMeasureProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveMeasureProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive measure proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveMeasureProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_measure_proposal_coordinator(
    store: AdaptiveMeasureProposalStore,
    clock: Clock,
) -> AdaptiveMeasureProposalCoordinator:
    return AdaptiveMeasureProposalCoordinator(
        store=store,
        validator=default_adaptive_measure_proposal_validator(),
        clock=clock,
        journal=[],
    )


def probe_adaptive_measure_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-measure-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_measure_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_adaptive_measure_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_cache_entry_segments_for_proposal(items: list[PrimaryCacheEntrySegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_adaptive_measure_proposals_from_segment(
    items: list[PrimaryCacheEntrySegment],
) -> list[AdaptiveMeasureProposal]:
    out: list[AdaptiveMeasureProposal] = []
    for item in items:
        derived = new_adaptive_measure_proposal(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_adaptive_measure_proposal(item: AdaptiveMeasureProposal) -> str:
    return normalize_primary_cache_entry_segment_code(item.code)
