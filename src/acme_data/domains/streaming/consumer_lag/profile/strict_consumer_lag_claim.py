"""Strict consumer lag claims: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class StrictConsumerLagClaimStatus(StrEnum):
    """Where a strict consumer lag claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictConsumerLagClaim:
    """A strict consumer lag claim as the consumer lag team keeps it."""

    code: str
    label: str
    maximum: float
    capacity: int
    category: str
    drift: float
    status: StrictConsumerLagClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsumerLagClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictConsumerLagClaimStatus) -> bool:
        match self.status:
            case StrictConsumerLagClaimStatus.PROPOSED:
                match next_:
                    case StrictConsumerLagClaimStatus.REJECTED | StrictConsumerLagClaimStatus.WITHDRAWN:
                        return True
                return False
            case StrictConsumerLagClaimStatus.APPROVED:
                match next_:
                    case StrictConsumerLagClaimStatus.REJECTED | StrictConsumerLagClaimStatus.WITHDRAWN:
                        return True
                return False
            case StrictConsumerLagClaimStatus.REJECTED:
                match next_:
                    case StrictConsumerLagClaimStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConsumerLagClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consumer lag claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.drift + self.maximum, 2)

    def copy(self) -> StrictConsumerLagClaim:
        return StrictConsumerLagClaim(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            capacity=self.capacity,
            category=self.category,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_consumer_lag_claim(code: str, label: str) -> StrictConsumerLagClaim:
    """Starts a strict consumer lag claim in status proposed."""
    return StrictConsumerLagClaim(
        code=code,
        label=label,
        maximum=0.0,
        capacity=0,
        category="",
        drift=0.0,
        status=StrictConsumerLagClaimStatus.PROPOSED,
    )


class StrictConsumerLagClaimRule(Protocol):
    """A rule a strict consumer lag claim must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsumerLagClaim) -> list[str]: ...


@dataclass
class StrictConsumerLagClaimRequiredCategoryRule:
    message: str

    def check(self, item: StrictConsumerLagClaim) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConsumerLagClaimCategoryLengthRule:
    max_length: int

    def check(self, item: StrictConsumerLagClaim) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsumerLagClaimCodePrefixRule:
    prefix: str

    def check(self, item: StrictConsumerLagClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictConsumerLagClaimValidator:
    """Runs every rule of a strict consumer lag claim."""

    rules: list[StrictConsumerLagClaimRule]

    def validate(self, item: StrictConsumerLagClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictConsumerLagClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsumerLagClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consumer_lag_claim_validator() -> StrictConsumerLagClaimValidator:
    return StrictConsumerLagClaimValidator(
        rules=[StrictConsumerLagClaimRequiredCategoryRule(message="strict consumer lag claim needs this field"), StrictConsumerLagClaimCategoryLengthRule(max_length=1000), StrictConsumerLagClaimCodePrefixRule(prefix="Q")],
    )


class StrictConsumerLagClaimStore(Protocol):
    """Keeps strict consumer lag claims by code."""

    def find(self, code: str) -> StrictConsumerLagClaim | None: ...

    def save(self, item: StrictConsumerLagClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConsumerLagClaim]: ...


@dataclass
class MemoryStrictConsumerLagClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConsumerLagClaim]
    order: list[str]

    def find(self, code: str) -> StrictConsumerLagClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConsumerLagClaim) -> None:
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

    def list(self) -> list[StrictConsumerLagClaim]:
        out: list[StrictConsumerLagClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_consumer_lag_claim_store() -> StrictConsumerLagClaimStore:
    return MemoryStrictConsumerLagClaimStore(items={}, order=[])


@dataclass
class CachedStrictConsumerLagClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConsumerLagClaimStore
    entries: dict[str, StrictConsumerLagClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConsumerLagClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConsumerLagClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConsumerLagClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConsumerLagClaim]:
        return self.inner.list()


def new_cached_strict_consumer_lag_claim_store(
    inner: MemoryStrictConsumerLagClaimStore,
    ttl: int,
    clock: Clock,
) -> StrictConsumerLagClaimStore:
    return CachedStrictConsumerLagClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConsumerLagClaimQuery:
    """Selects strict consumer lag claims. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConsumerLagClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConsumerLagClaim]) -> list[StrictConsumerLagClaim]:
        matched: list[StrictConsumerLagClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_consumer_lag_claims(
    store: StrictConsumerLagClaimStore,
    query: StrictConsumerLagClaimQuery,
) -> list[StrictConsumerLagClaim]:
    return query.apply(store.list())


@dataclass
class StrictConsumerLagClaimService:
    """Moves strict consumer lag claims through their life cycle and keeps a journal of what it did."""

    store: StrictConsumerLagClaimStore
    validator: StrictConsumerLagClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consumer lag claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConsumerLagClaimStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consumer lag claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConsumerLagClaimStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_strict_consumer_lag_claim_service(
    store: StrictConsumerLagClaimStore,
    clock: Clock,
) -> StrictConsumerLagClaimService:
    return StrictConsumerLagClaimService(
        store=store,
        validator=default_strict_consumer_lag_claim_validator(),
        clock=clock,
        journal=[],
    )


def strict_consumer_lag_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_strict_consumer_lag_claim_code(code: str) -> str:
    """Puts a strict consumer lag claim code in its canonical SCLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCLC-"):
        return clean
    return f"SCLC-{clean.replace(' ', '-')}"


def strict_consumer_lag_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21581.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21581.0:
            break
        spent += amount
        accepted += 1
    return accepted
