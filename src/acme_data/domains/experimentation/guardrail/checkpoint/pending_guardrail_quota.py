"""Pending guardrail quotas: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.tier.metric_tier import metric_tier_bucket
from acme_data.domains.experimentation.metric.tier.tiered_metric_draft import TieredMetricDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingGuardrailQuotaStatus(StrEnum):
    """Where a pending guardrail quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingGuardrailQuota:
    """The record of a pending guardrail quota and its current status."""

    code: str
    name: str
    grace_days: int
    sequence: int
    rate: float
    row_count: int
    notes: str
    unit: str
    capacity: int
    status: PendingGuardrailQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGuardrailQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingGuardrailQuotaStatus) -> bool:
        match self.status:
            case PendingGuardrailQuotaStatus.REQUESTED:
                match next_:
                    case PendingGuardrailQuotaStatus.REVOKED | PendingGuardrailQuotaStatus.EXPIRED:
                        return True
                return False
            case PendingGuardrailQuotaStatus.GRANTED:
                return next_ == PendingGuardrailQuotaStatus.EXPIRED
            case PendingGuardrailQuotaStatus.REVOKED:
                match next_:
                    case PendingGuardrailQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingGuardrailQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending guardrail quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(float(self.row_count) * self.rate, 2)

    def copy(self) -> PendingGuardrailQuota:
        return PendingGuardrailQuota(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            sequence=self.sequence,
            rate=self.rate,
            row_count=self.row_count,
            notes=self.notes,
            unit=self.unit,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_guardrail_quota(code: str, name: str) -> PendingGuardrailQuota:
    """Starts a pending guardrail quota in status requested."""
    return PendingGuardrailQuota(
        code=code,
        name=name,
        grace_days=0,
        sequence=0,
        rate=0.0,
        row_count=0,
        notes="",
        unit="",
        capacity=0,
        status=PendingGuardrailQuotaStatus.REQUESTED,
    )


class PendingGuardrailQuotaRule(Protocol):
    """A rule a pending guardrail quota must pass. Check returns its problems, or none."""

    def check(self, item: PendingGuardrailQuota) -> list[str]: ...


@dataclass
class PendingGuardrailQuotaUnitLengthRule:
    max_length: int

    def check(self, item: PendingGuardrailQuota) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGuardrailQuotaRequiredUnitRule:
    message: str

    def check(self, item: PendingGuardrailQuota) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGuardrailQuotaRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PendingGuardrailQuota) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingGuardrailQuotaSequenceRangeRule:
    min: int
    max: int

    def check(self, item: PendingGuardrailQuota) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class PendingGuardrailQuotaNameLengthRule:
    max_length: int

    def check(self, item: PendingGuardrailQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGuardrailQuotaRequiredCodeRule:
    message: str

    def check(self, item: PendingGuardrailQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGuardrailQuotaValidator:
    """Runs every rule of a pending guardrail quota."""

    rules: list[PendingGuardrailQuotaRule]

    def validate(self, item: PendingGuardrailQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingGuardrailQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingGuardrailQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_guardrail_quota_validator() -> PendingGuardrailQuotaValidator:
    return PendingGuardrailQuotaValidator(
        rules=[PendingGuardrailQuotaUnitLengthRule(max_length=16), PendingGuardrailQuotaRequiredUnitRule(message="pending guardrail quota needs an entry"), PendingGuardrailQuotaRowCountRangeRule(min=80, max=120), PendingGuardrailQuotaSequenceRangeRule(min=120, max=255), PendingGuardrailQuotaNameLengthRule(max_length=120), PendingGuardrailQuotaRequiredCodeRule(message="pending guardrail quota needs an entry")],
    )


class PendingGuardrailQuotaStore(Protocol):
    """Keeps pending guardrail quotas by code."""

    def find(self, code: str) -> PendingGuardrailQuota | None: ...

    def save(self, item: PendingGuardrailQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingGuardrailQuota]: ...


@dataclass
class MemoryPendingGuardrailQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingGuardrailQuota]
    order: list[str]

    def find(self, code: str) -> PendingGuardrailQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingGuardrailQuota) -> None:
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

    def list(self) -> list[PendingGuardrailQuota]:
        out: list[PendingGuardrailQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_guardrail_quota_store() -> PendingGuardrailQuotaStore:
    return MemoryPendingGuardrailQuotaStore(items={}, order=[])


@dataclass
class CachedPendingGuardrailQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingGuardrailQuotaStore
    entries: dict[str, PendingGuardrailQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingGuardrailQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingGuardrailQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingGuardrailQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingGuardrailQuota]:
        return self.inner.list()


def new_cached_pending_guardrail_quota_store(
    inner: MemoryPendingGuardrailQuotaStore,
    ttl: int,
    clock: Clock,
) -> PendingGuardrailQuotaStore:
    return CachedPendingGuardrailQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingGuardrailQuotaQuery:
    """Selects pending guardrail quotas. Empty fields match all."""

    unit: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingGuardrailQuota) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingGuardrailQuota]) -> list[PendingGuardrailQuota]:
        matched: list[PendingGuardrailQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_guardrail_quotas(
    store: PendingGuardrailQuotaStore,
    query: PendingGuardrailQuotaQuery,
) -> list[PendingGuardrailQuota]:
    return query.apply(store.list())


class PendingGuardrailQuotaModifier(Protocol):
    """One step of the pending guardrail quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingGuardrailQuota, value: float) -> float: ...


@dataclass
class MinimumPendingGuardrailQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingGuardrailQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingGuardrailQuotaRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: PendingGuardrailQuota, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredPendingGuardrailQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingGuardrailQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingGuardrailQuotaEngine:
    """Runs the pending guardrail quota steps in order and keeps a trace of each."""

    steps: list[PendingGuardrailQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingGuardrailQuota) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingGuardrailQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_guardrail_quota_engine() -> PendingGuardrailQuotaEngine:
    return PendingGuardrailQuotaEngine(
        steps=[MinimumPendingGuardrailQuotaAdjuster(minimum=47.0), PendingGuardrailQuotaRowCountOffsetAdjuster(weight=0.59), TieredPendingGuardrailQuotaAdjuster(bounds=[1931.0, 5525.0, 6878.0, 8950.0], rates=[0.89, 1.03, 1.11, 1.0])],
        trace=[],
        floor=0.2,
        ceiling=36973.8,
    )


@dataclass
class PendingGuardrailQuotaView:
    """How screens and exports show a pending guardrail quota."""

    code: str
    name: str
    grace_days: str
    sequence: str
    rate_text: str
    row_count: str
    notes_text: str
    unit: str
    capacity_text: str
    status_label: str


def to_pending_guardrail_quota_view(item: PendingGuardrailQuota) -> PendingGuardrailQuotaView:
    return PendingGuardrailQuotaView(
        code=item.code,
        name=item.name,
        grace_days=str(item.grace_days),
        sequence=str(item.sequence),
        rate_text=format(item.rate, ".2f"),
        row_count=str(item.row_count),
        notes_text=truncate(item.notes, 80),
        unit=truncate(item.unit, 40),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_pending_guardrail_quota_views(items: list[PendingGuardrailQuota]) -> list[PendingGuardrailQuotaView]:
    views: list[PendingGuardrailQuotaView] = []
    for item in items:
        views.append(to_pending_guardrail_quota_view(item))
    return views


def sum_pending_guardrail_quota_view(view: PendingGuardrailQuotaView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_sequence = int(view.sequence)
    parsed_rate = float(view.rate_text)
    return float(parsed_grace_days) + float(parsed_sequence) + parsed_rate


def pending_guardrail_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def pending_guardrail_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52462.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52462.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_guardrail_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_tiered_metric_drafts_for_quota(items: list[TieredMetricDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_pending_guardrail_quotas_from_draft(items: list[TieredMetricDraft]) -> list[PendingGuardrailQuota]:
    out: list[PendingGuardrailQuota] = []
    for item in items:
        derived = new_pending_guardrail_quota(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_pending_guardrail_quota(item: PendingGuardrailQuota) -> str:
    return metric_tier_bucket(item.projected_load())
