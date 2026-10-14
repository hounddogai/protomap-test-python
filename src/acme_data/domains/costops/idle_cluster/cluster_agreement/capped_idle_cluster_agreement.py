"""Capped idle cluster agreements: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.claim.legacy_warehouse_credit_claim import (
    normalize_legacy_warehouse_credit_claim_code,
)
from acme_data.domains.costops.warehouse_credit.claim.warehouse_credit_estimate import WarehouseCreditEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedIdleClusterAgreementStatus(StrEnum):
    """Where a capped idle cluster agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedIdleClusterAgreement:
    """A capped idle cluster agreement as the idle cluster team keeps it."""

    code: str
    name: str
    ceiling: float
    contact_email: str
    column: str
    job_id: str
    status: CappedIdleClusterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIdleClusterAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedIdleClusterAgreementStatus) -> bool:
        match self.status:
            case CappedIdleClusterAgreementStatus.PLANNED:
                match next_:
                    case CappedIdleClusterAgreementStatus.SCHEDULED | CappedIdleClusterAgreementStatus.CANCELLED:
                        return True
                return False
            case CappedIdleClusterAgreementStatus.SCHEDULED:
                return next_ == CappedIdleClusterAgreementStatus.IN_PROGRESS or next_ == CappedIdleClusterAgreementStatus.COMPLETED
            case CappedIdleClusterAgreementStatus.IN_PROGRESS:
                return next_ == CappedIdleClusterAgreementStatus.CANCELLED
            case CappedIdleClusterAgreementStatus.COMPLETED:
                match next_:
                    case CappedIdleClusterAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIdleClusterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped idle cluster agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> CappedIdleClusterAgreement:
        return CappedIdleClusterAgreement(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            column=self.column,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_idle_cluster_agreement(code: str, name: str) -> CappedIdleClusterAgreement:
    """Starts a capped idle cluster agreement in status planned."""
    return CappedIdleClusterAgreement(
        code=code,
        name=name,
        ceiling=0.0,
        contact_email="",
        column="",
        job_id="",
        status=CappedIdleClusterAgreementStatus.PLANNED,
    )


class CappedIdleClusterAgreementRule(Protocol):
    """A rule a capped idle cluster agreement must pass. Check returns its problems, or none."""

    def check(self, item: CappedIdleClusterAgreement) -> list[str]: ...


@dataclass
class CappedIdleClusterAgreementCodeLengthRule:
    max_length: int

    def check(self, item: CappedIdleClusterAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIdleClusterAgreementRequiredColumnRule:
    message: str

    def check(self, item: CappedIdleClusterAgreement) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIdleClusterAgreementRequiredNameRule:
    message: str

    def check(self, item: CappedIdleClusterAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIdleClusterAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CappedIdleClusterAgreement) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIdleClusterAgreementValidator:
    """Runs every rule of a capped idle cluster agreement."""

    rules: list[CappedIdleClusterAgreementRule]

    def validate(self, item: CappedIdleClusterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedIdleClusterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIdleClusterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_idle_cluster_agreement_validator() -> CappedIdleClusterAgreementValidator:
    return CappedIdleClusterAgreementValidator(
        rules=[CappedIdleClusterAgreementCodeLengthRule(max_length=16), CappedIdleClusterAgreementRequiredColumnRule(message="capped idle cluster agreement needs a value"), CappedIdleClusterAgreementRequiredNameRule(message="capped idle cluster agreement needs a value"), CappedIdleClusterAgreementCeilingRangeRule(min=6.4, max=266.6)],
    )


class CappedIdleClusterAgreementStore(Protocol):
    """Keeps capped idle cluster agreements by code."""

    def find(self, code: str) -> CappedIdleClusterAgreement | None: ...

    def save(self, item: CappedIdleClusterAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIdleClusterAgreement]: ...


@dataclass
class MemoryCappedIdleClusterAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIdleClusterAgreement]
    order: list[str]

    def find(self, code: str) -> CappedIdleClusterAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIdleClusterAgreement) -> None:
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

    def list(self) -> list[CappedIdleClusterAgreement]:
        out: list[CappedIdleClusterAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_idle_cluster_agreement_store() -> CappedIdleClusterAgreementStore:
    return MemoryCappedIdleClusterAgreementStore(items={}, order=[])


@dataclass
class CachedCappedIdleClusterAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIdleClusterAgreementStore
    entries: dict[str, CappedIdleClusterAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIdleClusterAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIdleClusterAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIdleClusterAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIdleClusterAgreement]:
        return self.inner.list()


def new_cached_capped_idle_cluster_agreement_store(
    inner: MemoryCappedIdleClusterAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedIdleClusterAgreementStore:
    return CachedCappedIdleClusterAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIdleClusterAgreementQuery:
    """Selects capped idle cluster agreements. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIdleClusterAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIdleClusterAgreement]) -> list[CappedIdleClusterAgreement]:
        matched: list[CappedIdleClusterAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_idle_cluster_agreements(
    store: CappedIdleClusterAgreementStore,
    query: CappedIdleClusterAgreementQuery,
) -> list[CappedIdleClusterAgreement]:
    return query.apply(store.list())


class CappedIdleClusterAgreementStep(Protocol):
    """One step of the capped idle cluster agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIdleClusterAgreement, value: float) -> float: ...


@dataclass
class RoundingCappedIdleClusterAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedIdleClusterAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameCappedIdleClusterAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedIdleClusterAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedIdleClusterAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedIdleClusterAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedIdleClusterAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedIdleClusterAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedIdleClusterAgreementEngine:
    """Runs the capped idle cluster agreement steps in order and keeps a trace of each."""

    steps: list[CappedIdleClusterAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedIdleClusterAgreement) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[CappedIdleClusterAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_idle_cluster_agreement_engine() -> CappedIdleClusterAgreementEngine:
    return CappedIdleClusterAgreementEngine(
        steps=[RoundingCappedIdleClusterAgreementAdjuster(step=0.5), NameCappedIdleClusterAgreementAdjuster(factors={"north": 1.28, "west": 0.94, "east": 1.07}), MinimumCappedIdleClusterAgreementAdjuster(minimum=12.6), PercentCappedIdleClusterAgreementAdjuster(percent=14.1)],
        trace=[],
        floor=3.9,
        ceiling=14212.4,
    )


def capped_idle_cluster_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_idle_cluster_agreement_code(code: str) -> str:
    """Puts a capped idle cluster agreement code in its canonical CICA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CICA-"):
        return clean
    return f"CICA-{clean.replace(' ', '-')}"


def summarize_warehouse_credit_estimates_for_agreement(items: list[WarehouseCreditEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_capped_idle_cluster_agreements_from_estimate(
    items: list[WarehouseCreditEstimate],
) -> list[CappedIdleClusterAgreement]:
    out: list[CappedIdleClusterAgreement] = []
    for item in items:
        derived = new_capped_idle_cluster_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_capped_idle_cluster_agreement(item: CappedIdleClusterAgreement) -> str:
    return normalize_legacy_warehouse_credit_claim_code(item.code)
