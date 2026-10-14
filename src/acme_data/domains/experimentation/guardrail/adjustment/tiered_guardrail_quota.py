"""Tiered guardrail quotas: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TieredGuardrailQuotaStatus(StrEnum):
    """Where a tiered guardrail quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredGuardrailQuota:
    """A tiered guardrail quota. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    revision: int
    cost: float
    drift: float
    status: TieredGuardrailQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailQuotaStatus) -> bool:
        match self.status:
            case TieredGuardrailQuotaStatus.PLANNED:
                match next_:
                    case TieredGuardrailQuotaStatus.SCHEDULED | TieredGuardrailQuotaStatus.COMPLETED:
                        return True
                return False
            case TieredGuardrailQuotaStatus.SCHEDULED:
                match next_:
                    case TieredGuardrailQuotaStatus.COMPLETED | TieredGuardrailQuotaStatus.CANCELLED:
                        return True
                return False
            case TieredGuardrailQuotaStatus.IN_PROGRESS:
                return next_ == TieredGuardrailQuotaStatus.COMPLETED
            case TieredGuardrailQuotaStatus.COMPLETED:
                match next_:
                    case TieredGuardrailQuotaStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredGuardrailQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) * self.drift, 2)

    def copy(self) -> TieredGuardrailQuota:
        return TieredGuardrailQuota(
            code=self.code,
            name=self.name,
            currency=self.currency,
            revision=self.revision,
            cost=self.cost,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_guardrail_quota(code: str, name: str) -> TieredGuardrailQuota:
    """Starts a tiered guardrail quota in status planned."""
    return TieredGuardrailQuota(
        code=code,
        name=name,
        currency="",
        revision=0,
        cost=0.0,
        drift=0.0,
        status=TieredGuardrailQuotaStatus.PLANNED,
    )


class TieredGuardrailQuotaRule(Protocol):
    """A rule a tiered guardrail quota must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailQuota) -> list[str]: ...


@dataclass
class TieredGuardrailQuotaRequiredCodeRule:
    message: str

    def check(self, item: TieredGuardrailQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailQuotaCurrencyLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailQuota) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailQuotaCodeLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailQuotaValidator:
    """Runs every rule of a tiered guardrail quota."""

    rules: list[TieredGuardrailQuotaRule]

    def validate(self, item: TieredGuardrailQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredGuardrailQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_quota_validator() -> TieredGuardrailQuotaValidator:
    return TieredGuardrailQuotaValidator(
        rules=[TieredGuardrailQuotaRequiredCodeRule(message="tiered guardrail quota needs a value"), TieredGuardrailQuotaCurrencyLengthRule(max_length=3600), TieredGuardrailQuotaCodeLengthRule(max_length=16)],
    )


class TieredGuardrailQuotaStore(Protocol):
    """Keeps tiered guardrail quotas by code."""

    def find(self, code: str) -> TieredGuardrailQuota | None: ...

    def save(self, item: TieredGuardrailQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailQuota]: ...


@dataclass
class MemoryTieredGuardrailQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailQuota]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailQuota) -> None:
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

    def list(self) -> list[TieredGuardrailQuota]:
        out: list[TieredGuardrailQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_quota_store() -> TieredGuardrailQuotaStore:
    return MemoryTieredGuardrailQuotaStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailQuotaStore
    entries: dict[str, TieredGuardrailQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailQuota]:
        return self.inner.list()


def new_cached_tiered_guardrail_quota_store(
    inner: MemoryTieredGuardrailQuotaStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailQuotaStore:
    return CachedTieredGuardrailQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailQuotaQuery:
    """Selects tiered guardrail quotas. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailQuota]) -> list[TieredGuardrailQuota]:
        matched: list[TieredGuardrailQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_quotas(
    store: TieredGuardrailQuotaStore,
    query: TieredGuardrailQuotaQuery,
) -> list[TieredGuardrailQuota]:
    return query.apply(store.list())


@dataclass
class TieredGuardrailQuotaDesk:
    """Moves tiered guardrail quotas through their life cycle and keeps a journal of what it did."""

    store: TieredGuardrailQuotaStore
    validator: TieredGuardrailQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredGuardrailQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredGuardrailQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_guardrail_quota_desk(store: TieredGuardrailQuotaStore, clock: Clock) -> TieredGuardrailQuotaDesk:
    return TieredGuardrailQuotaDesk(
        store=store,
        validator=default_tiered_guardrail_quota_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_guardrail_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_guardrail_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
