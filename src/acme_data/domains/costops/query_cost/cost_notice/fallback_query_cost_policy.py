"""Fallback query cost policies: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.threshold.rolling_warehouse_credit_threshold import (
    RollingWarehouseCreditThreshold,
)
from acme_data.domains.costops.warehouse_credit.threshold.weighted_warehouse_credit_request import (
    classify_weighted_warehouse_credit_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class FallbackQueryCostPolicyStatus(StrEnum):
    """Where a fallback query cost policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackQueryCostPolicy:
    """One fallback query cost policy, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    visible: bool
    title: str
    partition: str
    column: str
    region: str
    bytes_scanned: int
    status: FallbackQueryCostPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryCostPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryCostPolicyStatus) -> bool:
        match self.status:
            case FallbackQueryCostPolicyStatus.REQUESTED:
                match next_:
                    case FallbackQueryCostPolicyStatus.REVOKED | FallbackQueryCostPolicyStatus.EXPIRED:
                        return True
                return False
            case FallbackQueryCostPolicyStatus.GRANTED:
                return next_ == FallbackQueryCostPolicyStatus.REVOKED or next_ == FallbackQueryCostPolicyStatus.EXPIRED
            case FallbackQueryCostPolicyStatus.REVOKED:
                return next_ == FallbackQueryCostPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackQueryCostPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query cost policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback query cost policy'} {self.code}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> FallbackQueryCostPolicy:
        return FallbackQueryCostPolicy(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            visible=self.visible,
            title=self.title,
            partition=self.partition,
            column=self.column,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_query_cost_policy(code: str, name: str) -> FallbackQueryCostPolicy:
    """Starts a fallback query cost policy in status requested."""
    return FallbackQueryCostPolicy(
        code=code,
        name=name,
        model_id="",
        visible=False,
        title="",
        partition="",
        column="",
        region="",
        bytes_scanned=0,
        status=FallbackQueryCostPolicyStatus.REQUESTED,
    )


class FallbackQueryCostPolicyRule(Protocol):
    """A rule a fallback query cost policy must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryCostPolicy) -> list[str]: ...


@dataclass
class FallbackQueryCostPolicyCodePrefixRule:
    prefix: str

    def check(self, item: FallbackQueryCostPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackQueryCostPolicyNameLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostPolicyRequiredNameRule:
    message: str

    def check(self, item: FallbackQueryCostPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostPolicyRequiredCodeRule:
    message: str

    def check(self, item: FallbackQueryCostPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostPolicyValidator:
    """Runs every rule of a fallback query cost policy."""

    rules: list[FallbackQueryCostPolicyRule]

    def validate(self, item: FallbackQueryCostPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackQueryCostPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryCostPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_cost_policy_validator() -> FallbackQueryCostPolicyValidator:
    return FallbackQueryCostPolicyValidator(
        rules=[FallbackQueryCostPolicyCodePrefixRule(prefix="REF"), FallbackQueryCostPolicyNameLengthRule(max_length=86400), FallbackQueryCostPolicyRequiredNameRule(message="fallback query cost policy needs this field"), FallbackQueryCostPolicyRequiredCodeRule(message="fallback query cost policy needs this field")],
    )


class FallbackQueryCostPolicyStore(Protocol):
    """Keeps fallback query cost policies by code."""

    def find(self, code: str) -> FallbackQueryCostPolicy | None: ...

    def save(self, item: FallbackQueryCostPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryCostPolicy]: ...


@dataclass
class MemoryFallbackQueryCostPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryCostPolicy]
    order: list[str]

    def find(self, code: str) -> FallbackQueryCostPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryCostPolicy) -> None:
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

    def list(self) -> list[FallbackQueryCostPolicy]:
        out: list[FallbackQueryCostPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_cost_policy_store() -> FallbackQueryCostPolicyStore:
    return MemoryFallbackQueryCostPolicyStore(items={}, order=[])


@dataclass
class CachedFallbackQueryCostPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryCostPolicyStore
    entries: dict[str, FallbackQueryCostPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryCostPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryCostPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryCostPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryCostPolicy]:
        return self.inner.list()


def new_cached_fallback_query_cost_policy_store(
    inner: MemoryFallbackQueryCostPolicyStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryCostPolicyStore:
    return CachedFallbackQueryCostPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryCostPolicyQuery:
    """Selects fallback query cost policies. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryCostPolicy) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryCostPolicy]) -> list[FallbackQueryCostPolicy]:
        matched: list[FallbackQueryCostPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_cost_policies(
    store: FallbackQueryCostPolicyStore,
    query: FallbackQueryCostPolicyQuery,
) -> list[FallbackQueryCostPolicy]:
    return query.apply(store.list())


@dataclass
class FallbackQueryCostPolicyManager:
    """Moves fallback query cost policies through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryCostPolicyStore
    validator: FallbackQueryCostPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryCostPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryCostPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_fallback_query_cost_policy_manager(
    store: FallbackQueryCostPolicyStore,
    clock: Clock,
) -> FallbackQueryCostPolicyManager:
    return FallbackQueryCostPolicyManager(
        store=store,
        validator=default_fallback_query_cost_policy_validator(),
        clock=clock,
        journal=[],
    )


def fallback_query_cost_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81924.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81924.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_query_cost_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_rolling_warehouse_credit_thresholds_for_policy(
    items: list[RollingWarehouseCreditThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_fallback_query_cost_policies_from_threshold(
    items: list[RollingWarehouseCreditThreshold],
) -> list[FallbackQueryCostPolicy]:
    out: list[FallbackQueryCostPolicy] = []
    for item in items:
        derived = new_fallback_query_cost_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_fallback_query_cost_policy(item: FallbackQueryCostPolicy) -> str:
    return classify_weighted_warehouse_credit_request(item.measured_value())
