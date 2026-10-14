"""Regional metric allocations: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.bundle.regional_experiment_bundle import (
    RegionalExperimentBundle,
    classify_regional_experiment_bundle,
)
from acme_data.domains.experimentation.variant.schedule.batched_variant_agreement import (
    BatchedVariantAgreement,
    batched_variant_agreement_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalMetricAllocationStatus(StrEnum):
    """Where a regional metric allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalMetricAllocation:
    """A regional metric allocation. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    reviewer: str
    phone: str
    updated_at: int
    segment: str
    status: RegionalMetricAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricAllocationStatus) -> bool:
        match self.status:
            case RegionalMetricAllocationStatus.DRAFT:
                return next_ == RegionalMetricAllocationStatus.SUSPENDED or next_ == RegionalMetricAllocationStatus.CLOSED
            case RegionalMetricAllocationStatus.PENDING:
                return next_ == RegionalMetricAllocationStatus.SUSPENDED
            case RegionalMetricAllocationStatus.ACTIVE:
                match next_:
                    case RegionalMetricAllocationStatus.SUSPENDED:
                        return True
                return False
            case RegionalMetricAllocationStatus.SUSPENDED:
                return next_ == RegionalMetricAllocationStatus.CLOSED
        return False

    def move_to(self, next_: RegionalMetricAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional metric allocation'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.updated_at) + float(self.expires_at), 2)

    def copy(self) -> RegionalMetricAllocation:
        return RegionalMetricAllocation(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            reviewer=self.reviewer,
            phone=self.phone,
            updated_at=self.updated_at,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_metric_allocation(code: str, label: str) -> RegionalMetricAllocation:
    """Starts a regional metric allocation in status draft."""
    return RegionalMetricAllocation(
        code=code,
        label=label,
        expires_at=0,
        reviewer="",
        phone="",
        updated_at=0,
        segment="",
        status=RegionalMetricAllocationStatus.DRAFT,
    )


class RegionalMetricAllocationRule(Protocol):
    """A rule a regional metric allocation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricAllocation) -> list[str]: ...


@dataclass
class RegionalMetricAllocationRequiredCodeRule:
    message: str

    def check(self, item: RegionalMetricAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricAllocationUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMetricAllocation) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMetricAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalMetricAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RegionalMetricAllocationCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMetricAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricAllocationRequiredLabelRule:
    message: str

    def check(self, item: RegionalMetricAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricAllocationValidator:
    """Runs every rule of a regional metric allocation."""

    rules: list[RegionalMetricAllocationRule]

    def validate(self, item: RegionalMetricAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMetricAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_allocation_validator() -> RegionalMetricAllocationValidator:
    return RegionalMetricAllocationValidator(
        rules=[RegionalMetricAllocationRequiredCodeRule(message="regional metric allocation needs a value"), RegionalMetricAllocationUpdatedAtRangeRule(min=64, max=64), RegionalMetricAllocationAllowedCodeRule(allowed=["seasonal", "weighted", "capped"]), RegionalMetricAllocationCodeLengthRule(max_length=80), RegionalMetricAllocationRequiredLabelRule(message="regional metric allocation needs this field")],
    )


class RegionalMetricAllocationStore(Protocol):
    """Keeps regional metric allocations by code."""

    def find(self, code: str) -> RegionalMetricAllocation | None: ...

    def save(self, item: RegionalMetricAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMetricAllocation]: ...


@dataclass
class MemoryRegionalMetricAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMetricAllocation]
    order: list[str]

    def find(self, code: str) -> RegionalMetricAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMetricAllocation) -> None:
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

    def list(self) -> list[RegionalMetricAllocation]:
        out: list[RegionalMetricAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_metric_allocation_store() -> RegionalMetricAllocationStore:
    return MemoryRegionalMetricAllocationStore(items={}, order=[])


@dataclass
class CachedRegionalMetricAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMetricAllocationStore
    entries: dict[str, RegionalMetricAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMetricAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMetricAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMetricAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMetricAllocation]:
        return self.inner.list()


def new_cached_regional_metric_allocation_store(
    inner: MemoryRegionalMetricAllocationStore,
    ttl: int,
    clock: Clock,
) -> RegionalMetricAllocationStore:
    return CachedRegionalMetricAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMetricAllocationQuery:
    """Selects regional metric allocations. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMetricAllocation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMetricAllocation]) -> list[RegionalMetricAllocation]:
        matched: list[RegionalMetricAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_metric_allocations(
    store: RegionalMetricAllocationStore,
    query: RegionalMetricAllocationQuery,
) -> list[RegionalMetricAllocation]:
    return query.apply(store.list())


@dataclass
class RegionalMetricAllocationView:
    """How screens and exports show a regional metric allocation."""

    code: str
    label_text: str
    expires_at: str
    reviewer: str
    phone: str
    updated_at: str
    segment: str
    status_label: str


def to_regional_metric_allocation_view(item: RegionalMetricAllocation) -> RegionalMetricAllocationView:
    return RegionalMetricAllocationView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 40),
        expires_at=str(item.expires_at),
        reviewer=item.reviewer,
        phone=truncate(item.phone, 80),
        updated_at=str(item.updated_at),
        segment=truncate(item.segment, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_metric_allocation_views(
    items: list[RegionalMetricAllocation],
) -> list[RegionalMetricAllocationView]:
    views: list[RegionalMetricAllocationView] = []
    for item in items:
        views.append(to_regional_metric_allocation_view(item))
    return views


def sum_regional_metric_allocation_view(view: RegionalMetricAllocationView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_expires_at) + float(parsed_updated_at)


@dataclass
class RegionalMetricAllocationDesk:
    """Moves regional metric allocations through their life cycle and keeps a journal of what it did."""

    store: RegionalMetricAllocationStore
    validator: RegionalMetricAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional metric allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMetricAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional metric allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMetricAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_regional_metric_allocation_desk(
    store: RegionalMetricAllocationStore,
    clock: Clock,
) -> RegionalMetricAllocationDesk:
    return RegionalMetricAllocationDesk(
        store=store,
        validator=default_regional_metric_allocation_validator(),
        clock=clock,
        journal=[],
    )


def probe_regional_metric_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-metric-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_metric_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_experiment_bundles_for_allocation(items: list[RegionalExperimentBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_regional_metric_allocations_from_bundle(
    items: list[RegionalExperimentBundle],
) -> list[RegionalMetricAllocation]:
    out: list[RegionalMetricAllocation] = []
    for item in items:
        derived = new_regional_metric_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_regional_metric_allocation(item: RegionalMetricAllocation) -> str:
    return classify_regional_experiment_bundle(item.net_value())


def summarize_batched_variant_agreements_for_allocation(items: list[BatchedVariantAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_regional_metric_allocations_from_agreement(
    items: list[BatchedVariantAgreement],
) -> list[RegionalMetricAllocation]:
    out: list[RegionalMetricAllocation] = []
    for item in items:
        derived = new_regional_metric_allocation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_regional_metric_allocation(item: RegionalMetricAllocation) -> float:
    return batched_variant_agreement_weight(5, True)
