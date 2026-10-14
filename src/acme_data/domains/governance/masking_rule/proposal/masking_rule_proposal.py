"""Masking rule proposals: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.manifests.access_request_item import AccessRequestItem
from acme_data.domains.governance.access_request.manifests.access_request_review import (
    normalize_access_request_review_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MaskingRuleProposalStatus(StrEnum):
    """Where a masking rule proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleProposal:
    """A masking rule proposal. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    segment: str
    created_at: int
    maximum: float
    locale: str
    external_ref: str
    limit: int
    margin: float
    batch_size: int
    status: MaskingRuleProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleProposalStatus) -> bool:
        match self.status:
            case MaskingRuleProposalStatus.NEW:
                return next_ == MaskingRuleProposalStatus.RUNNING or next_ == MaskingRuleProposalStatus.FAILED
            case MaskingRuleProposalStatus.QUEUED:
                match next_:
                    case MaskingRuleProposalStatus.RUNNING | MaskingRuleProposalStatus.FAILED:
                        return True
                return False
            case MaskingRuleProposalStatus.RUNNING:
                return next_ == MaskingRuleProposalStatus.DONE or next_ == MaskingRuleProposalStatus.FAILED
            case MaskingRuleProposalStatus.DONE:
                match next_:
                    case MaskingRuleProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.created_at) - float(self.batch_size), 2)

    def copy(self) -> MaskingRuleProposal:
        return MaskingRuleProposal(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            segment=self.segment,
            created_at=self.created_at,
            maximum=self.maximum,
            locale=self.locale,
            external_ref=self.external_ref,
            limit=self.limit,
            margin=self.margin,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_masking_rule_proposal(code: str, title: str) -> MaskingRuleProposal:
    """Starts a masking rule proposal in status new."""
    return MaskingRuleProposal(
        code=code,
        title=title,
        expires_at=0,
        segment="",
        created_at=0,
        maximum=0.0,
        locale="",
        external_ref="",
        limit=0,
        margin=0.0,
        batch_size=0,
        status=MaskingRuleProposalStatus.NEW,
    )


class MaskingRuleProposalRule(Protocol):
    """A rule a masking rule proposal must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleProposal) -> list[str]: ...


@dataclass
class MaskingRuleProposalLimitRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleProposal) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleProposalLocaleLengthRule:
    max_length: int

    def check(self, item: MaskingRuleProposal) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleProposalRequiredSegmentRule:
    message: str

    def check(self, item: MaskingRuleProposal) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleProposalExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleProposal) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleProposalValidator:
    """Runs every rule of a masking rule proposal."""

    rules: list[MaskingRuleProposalRule]

    def validate(self, item: MaskingRuleProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_proposal_validator() -> MaskingRuleProposalValidator:
    return MaskingRuleProposalValidator(
        rules=[MaskingRuleProposalLimitRangeRule(min=16, max=16), MaskingRuleProposalLocaleLengthRule(max_length=86400), MaskingRuleProposalRequiredSegmentRule(message="masking rule proposal needs an entry"), MaskingRuleProposalExpiresAtRangeRule(min=80, max=3600)],
    )


class MaskingRuleProposalStore(Protocol):
    """Keeps masking rule proposals by code."""

    def find(self, code: str) -> MaskingRuleProposal | None: ...

    def save(self, item: MaskingRuleProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleProposal]: ...


@dataclass
class MemoryMaskingRuleProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleProposal]
    order: list[str]

    def find(self, code: str) -> MaskingRuleProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleProposal) -> None:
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

    def list(self) -> list[MaskingRuleProposal]:
        out: list[MaskingRuleProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_proposal_store() -> MaskingRuleProposalStore:
    return MemoryMaskingRuleProposalStore(items={}, order=[])


@dataclass
class CachedMaskingRuleProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleProposalStore
    entries: dict[str, MaskingRuleProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleProposal]:
        return self.inner.list()


def new_cached_masking_rule_proposal_store(
    inner: MemoryMaskingRuleProposalStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleProposalStore:
    return CachedMaskingRuleProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleProposalQuery:
    """Selects masking rule proposals. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleProposal]) -> list[MaskingRuleProposal]:
        matched: list[MaskingRuleProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_proposals(
    store: MaskingRuleProposalStore,
    query: MaskingRuleProposalQuery,
) -> list[MaskingRuleProposal]:
    return query.apply(store.list())


class MaskingRuleProposalFactor(Protocol):
    """One step of the masking rule proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleProposal, value: float) -> float: ...


@dataclass
class MaskingRuleProposalMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: MaskingRuleProposal, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class TieredMaskingRuleProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentMaskingRuleProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: MaskingRuleProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingMaskingRuleProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMaskingRuleProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMaskingRuleProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRuleProposalEngine:
    """Runs the masking rule proposal steps in order and keeps a trace of each."""

    steps: list[MaskingRuleProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MaskingRuleProposal) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_masking_rule_proposal_engine() -> MaskingRuleProposalEngine:
    return MaskingRuleProposalEngine(
        steps=[MaskingRuleProposalMarginOffsetAdjuster(weight=1.08), TieredMaskingRuleProposalAdjuster(bounds=[474.0, 5808.0], rates=[1.18, 0.85]), SegmentMaskingRuleProposalAdjuster(factors={"online": 1.0, "south": 1.24}), RoundingMaskingRuleProposalAdjuster(step=1.0), CapMaskingRuleProposalAdjuster(cap=34713.0), PercentMaskingRuleProposalAdjuster(percent=18.6)],
        trace=[],
        floor=1.5,
        ceiling=52468.3,
    )


@dataclass
class MaskingRuleProposalService:
    """Moves masking rule proposals through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleProposalStore
    validator: MaskingRuleProposalValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule proposal {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_masking_rule_proposal_service(store: MaskingRuleProposalStore, clock: Clock) -> MaskingRuleProposalService:
    return MaskingRuleProposalService(
        store=store,
        validator=default_masking_rule_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_proposal_engine(),
    )


def masking_rule_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10381.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10381.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_masking_rule_proposal(score: float) -> str:
    """Names the band a masking rule proposal score falls in."""
    if score < 17.4:
        return "high"
    if score < 82.0:
        return "minimal"
    return "medium"


def masking_rule_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_access_request_items_for_proposal(items: list[AccessRequestItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_masking_rule_proposals_from_item(items: list[AccessRequestItem]) -> list[MaskingRuleProposal]:
    out: list[MaskingRuleProposal] = []
    for item in items:
        derived = new_masking_rule_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_masking_rule_proposal(item: MaskingRuleProposal) -> str:
    return normalize_access_request_review_code(item.code)
