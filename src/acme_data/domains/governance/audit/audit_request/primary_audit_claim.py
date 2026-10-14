"""Primary audit claims: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.estimate.fallback_masking_rule_score import FallbackMaskingRuleScore
from acme_data.domains.governance.masking_rule.estimate.masking_rule_estimate import classify_masking_rule_estimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class PrimaryAuditClaimStatus(StrEnum):
    """Where a primary audit claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryAuditClaim:
    """A primary audit claim. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    revision: int
    quantity: int
    segment: str
    model_id: str
    floor_value: float
    notes: str
    created_at: int
    status: PrimaryAuditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAuditClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAuditClaimStatus) -> bool:
        match self.status:
            case PrimaryAuditClaimStatus.NEW:
                match next_:
                    case PrimaryAuditClaimStatus.RUNNING | PrimaryAuditClaimStatus.DONE:
                        return True
                return False
            case PrimaryAuditClaimStatus.QUEUED:
                return next_ == PrimaryAuditClaimStatus.RUNNING or next_ == PrimaryAuditClaimStatus.DONE
            case PrimaryAuditClaimStatus.RUNNING:
                return next_ == PrimaryAuditClaimStatus.FAILED
            case PrimaryAuditClaimStatus.DONE:
                match next_:
                    case PrimaryAuditClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryAuditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary audit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.created_at) - float(self.revision), 2)

    def copy(self) -> PrimaryAuditClaim:
        return PrimaryAuditClaim(
            code=self.code,
            title=self.title,
            archived=self.archived,
            revision=self.revision,
            quantity=self.quantity,
            segment=self.segment,
            model_id=self.model_id,
            floor_value=self.floor_value,
            notes=self.notes,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_audit_claim(code: str, title: str) -> PrimaryAuditClaim:
    """Starts a primary audit claim in status new."""
    return PrimaryAuditClaim(
        code=code,
        title=title,
        archived=False,
        revision=0,
        quantity=0,
        segment="",
        model_id="",
        floor_value=0.0,
        notes="",
        created_at=0,
        status=PrimaryAuditClaimStatus.NEW,
    )


class PrimaryAuditClaimRule(Protocol):
    """A rule a primary audit claim must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAuditClaim) -> list[str]: ...


@dataclass
class PrimaryAuditClaimRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryAuditClaim) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAuditClaimSegmentLengthRule:
    max_length: int

    def check(self, item: PrimaryAuditClaim) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAuditClaimArchivedGuardRule:
    limit: int

    def check(self, item: PrimaryAuditClaim) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class PrimaryAuditClaimAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: PrimaryAuditClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is not allowed"]
        return []


@dataclass
class PrimaryAuditClaimQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryAuditClaim) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class PrimaryAuditClaimRequiredCodeRule:
    message: str

    def check(self, item: PrimaryAuditClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditClaimValidator:
    """Runs every rule of a primary audit claim."""

    rules: list[PrimaryAuditClaimRule]

    def validate(self, item: PrimaryAuditClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAuditClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAuditClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_audit_claim_validator() -> PrimaryAuditClaimValidator:
    return PrimaryAuditClaimValidator(
        rules=[PrimaryAuditClaimRevisionRangeRule(min=32, max=255), PrimaryAuditClaimSegmentLengthRule(max_length=120), PrimaryAuditClaimArchivedGuardRule(limit=3600), PrimaryAuditClaimAllowedSegmentRule(allowed=["primary", "default"]), PrimaryAuditClaimQuantityRangeRule(min=80, max=120), PrimaryAuditClaimRequiredCodeRule(message="primary audit claim needs a value")],
    )


class PrimaryAuditClaimStore(Protocol):
    """Keeps primary audit claims by code."""

    def find(self, code: str) -> PrimaryAuditClaim | None: ...

    def save(self, item: PrimaryAuditClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAuditClaim]: ...


@dataclass
class MemoryPrimaryAuditClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAuditClaim]
    order: list[str]

    def find(self, code: str) -> PrimaryAuditClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAuditClaim) -> None:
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

    def list(self) -> list[PrimaryAuditClaim]:
        out: list[PrimaryAuditClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_audit_claim_store() -> PrimaryAuditClaimStore:
    return MemoryPrimaryAuditClaimStore(items={}, order=[])


@dataclass
class CachedPrimaryAuditClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAuditClaimStore
    entries: dict[str, PrimaryAuditClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAuditClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAuditClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAuditClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAuditClaim]:
        return self.inner.list()


def new_cached_primary_audit_claim_store(
    inner: MemoryPrimaryAuditClaimStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAuditClaimStore:
    return CachedPrimaryAuditClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryAuditClaimQuery:
    """Selects primary audit claims. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAuditClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAuditClaim]) -> list[PrimaryAuditClaim]:
        matched: list[PrimaryAuditClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_audit_claims(
    store: PrimaryAuditClaimStore,
    query: PrimaryAuditClaimQuery,
) -> list[PrimaryAuditClaim]:
    return query.apply(store.list())


class PrimaryAuditClaimAdjuster(Protocol):
    """One step of the primary audit claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAuditClaim, value: float) -> float: ...


@dataclass
class PrimaryAuditClaimCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PrimaryAuditClaim, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class SegmentPrimaryAuditClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryAuditClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryAuditClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryAuditClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryAuditClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryAuditClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryAuditClaimEngine:
    """Runs the primary audit claim steps in order and keeps a trace of each."""

    steps: list[PrimaryAuditClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryAuditClaim) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryAuditClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_audit_claim_engine() -> PrimaryAuditClaimEngine:
    return PrimaryAuditClaimEngine(
        steps=[PrimaryAuditClaimCreatedAtOffsetAdjuster(weight=1.88), SegmentPrimaryAuditClaimAdjuster(factors={"west": 1.13, "retail": 0.84, "central": 1.05}), PercentPrimaryAuditClaimAdjuster(percent=23.6), TieredPrimaryAuditClaimAdjuster(bounds=[2204.0, 9525.0], rates=[1.12, 0.84])],
        trace=[],
        floor=0.4,
        ceiling=64208.0,
    )


def primary_audit_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71854.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71854.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_audit_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_primary_audit_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_masking_rule_scores_for_claim(items: list[FallbackMaskingRuleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_audit_claims_from_score(items: list[FallbackMaskingRuleScore]) -> list[PrimaryAuditClaim]:
    out: list[PrimaryAuditClaim] = []
    for item in items:
        derived = new_primary_audit_claim(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_primary_audit_claim(item: PrimaryAuditClaim) -> str:
    return classify_masking_rule_estimate(item.weighted_value())
