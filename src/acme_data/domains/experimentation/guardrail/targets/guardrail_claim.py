"""Guardrail claims: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.draft.adaptive_exposure_draft import adaptive_exposure_draft_bucket
from acme_data.domains.experimentation.exposure.draft.exposure_record import ExposureRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GuardrailClaimStatus(StrEnum):
    """Where a guardrail claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GuardrailClaim:
    """One guardrail claim, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    attributes: dict[str, str]
    version: int
    status: GuardrailClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GuardrailClaimStatus) -> bool:
        match self.status:
            case GuardrailClaimStatus.DRAFT:
                match next_:
                    case GuardrailClaimStatus.ACTIVE:
                        return True
                return False
            case GuardrailClaimStatus.PENDING:
                match next_:
                    case GuardrailClaimStatus.CLOSED:
                        return True
                return False
            case GuardrailClaimStatus.ACTIVE:
                match next_:
                    case GuardrailClaimStatus.CLOSED:
                        return True
                return False
            case GuardrailClaimStatus.SUSPENDED:
                match next_:
                    case GuardrailClaimStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> GuardrailClaim:
        return GuardrailClaim(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            attributes=self.attributes,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_claim(code: str, name: str) -> GuardrailClaim:
    """Starts a guardrail claim in status draft."""
    return GuardrailClaim(
        code=code,
        name=name,
        owner_id="",
        attributes={},
        version=0,
        status=GuardrailClaimStatus.DRAFT,
    )


class GuardrailClaimRule(Protocol):
    """A rule a guardrail claim must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailClaim) -> list[str]: ...


@dataclass
class GuardrailClaimRequiredOwnerIdRule:
    message: str

    def check(self, item: GuardrailClaim) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailClaimRequiredCodeRule:
    message: str

    def check(self, item: GuardrailClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailClaimCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailClaimValidator:
    """Runs every rule of a guardrail claim."""

    rules: list[GuardrailClaimRule]

    def validate(self, item: GuardrailClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_claim_validator() -> GuardrailClaimValidator:
    return GuardrailClaimValidator(
        rules=[GuardrailClaimRequiredOwnerIdRule(message="guardrail claim needs a value"), GuardrailClaimRequiredCodeRule(message="guardrail claim needs this field"), GuardrailClaimCodeLengthRule(max_length=80)],
    )


class GuardrailClaimStore(Protocol):
    """Keeps guardrail claims by code."""

    def find(self, code: str) -> GuardrailClaim | None: ...

    def save(self, item: GuardrailClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailClaim]: ...


@dataclass
class MemoryGuardrailClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailClaim]
    order: list[str]

    def find(self, code: str) -> GuardrailClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailClaim) -> None:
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

    def list(self) -> list[GuardrailClaim]:
        out: list[GuardrailClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_claim_store() -> GuardrailClaimStore:
    return MemoryGuardrailClaimStore(items={}, order=[])


@dataclass
class CachedGuardrailClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailClaimStore
    entries: dict[str, GuardrailClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailClaim]:
        return self.inner.list()


def new_cached_guardrail_claim_store(
    inner: MemoryGuardrailClaimStore,
    ttl: int,
    clock: Clock,
) -> GuardrailClaimStore:
    return CachedGuardrailClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailClaimQuery:
    """Selects guardrail claims. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailClaim) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailClaim]) -> list[GuardrailClaim]:
        matched: list[GuardrailClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_claims(store: GuardrailClaimStore, query: GuardrailClaimQuery) -> list[GuardrailClaim]:
    return query.apply(store.list())


@dataclass
class GuardrailClaimService:
    """Moves guardrail claims through their life cycle and keeps a journal of what it did."""

    store: GuardrailClaimStore
    validator: GuardrailClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_guardrail_claim_service(store: GuardrailClaimStore, clock: Clock) -> GuardrailClaimService:
    return GuardrailClaimService(
        store=store,
        validator=default_guardrail_claim_validator(),
        clock=clock,
        journal=[],
    )


def guardrail_claim_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_guardrail_claim(score: float) -> str:
    """Names the band a guardrail claim score falls in."""
    if score < 30.2:
        return "high"
    if score < 73.7:
        return "minimal"
    if score < 87.1:
        return "elevated"
    return "medium"


def summarize_exposure_records_for_claim(items: list[ExposureRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_guardrail_claims_from_record(items: list[ExposureRecord]) -> list[GuardrailClaim]:
    out: list[GuardrailClaim] = []
    for item in items:
        derived = new_guardrail_claim(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_guardrail_claim(item: GuardrailClaim) -> str:
    return adaptive_exposure_draft_bucket(item.measured_value())
