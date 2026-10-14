"""Legacy schema policies: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_proposal.fallback_replay_proposal import (
    fallback_replay_proposal_bucket,
)
from acme_data.domains.streaming.replay.replay_proposal.replay_allocation import ReplayAllocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacySchemaPolicyStatus(StrEnum):
    """Where a legacy schema policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacySchemaPolicy:
    """A legacy schema policy as the schema team keeps it."""

    code: str
    name: str
    phone: str
    budget: float
    threshold: float
    timezone: str
    sequence: int
    status: LegacySchemaPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacySchemaPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacySchemaPolicyStatus) -> bool:
        match self.status:
            case LegacySchemaPolicyStatus.REQUESTED:
                return next_ == LegacySchemaPolicyStatus.EXPIRED
            case LegacySchemaPolicyStatus.GRANTED:
                return next_ == LegacySchemaPolicyStatus.REVOKED
            case LegacySchemaPolicyStatus.REVOKED:
                match next_:
                    case LegacySchemaPolicyStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacySchemaPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schema policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy schema policy'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.budget * float(self.sequence), 2)

    def copy(self) -> LegacySchemaPolicy:
        return LegacySchemaPolicy(
            code=self.code,
            name=self.name,
            phone=self.phone,
            budget=self.budget,
            threshold=self.threshold,
            timezone=self.timezone,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_schema_policy(code: str, name: str) -> LegacySchemaPolicy:
    """Starts a legacy schema policy in status requested."""
    return LegacySchemaPolicy(
        code=code,
        name=name,
        phone="",
        budget=0.0,
        threshold=0.0,
        timezone="",
        sequence=0,
        status=LegacySchemaPolicyStatus.REQUESTED,
    )


class LegacySchemaPolicyRule(Protocol):
    """A rule a legacy schema policy must pass. Check returns its problems, or none."""

    def check(self, item: LegacySchemaPolicy) -> list[str]: ...


@dataclass
class LegacySchemaPolicyCodeLengthRule:
    max_length: int

    def check(self, item: LegacySchemaPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacySchemaPolicyBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LegacySchemaPolicy) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class LegacySchemaPolicyRequiredTimezoneRule:
    message: str

    def check(self, item: LegacySchemaPolicy) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySchemaPolicyRequiredPhoneRule:
    message: str

    def check(self, item: LegacySchemaPolicy) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySchemaPolicyValidator:
    """Runs every rule of a legacy schema policy."""

    rules: list[LegacySchemaPolicyRule]

    def validate(self, item: LegacySchemaPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacySchemaPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacySchemaPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schema_policy_validator() -> LegacySchemaPolicyValidator:
    return LegacySchemaPolicyValidator(
        rules=[LegacySchemaPolicyCodeLengthRule(max_length=86400), LegacySchemaPolicyBudgetRangeRule(min=2.6, max=454.3), LegacySchemaPolicyRequiredTimezoneRule(message="legacy schema policy needs a value"), LegacySchemaPolicyRequiredPhoneRule(message="legacy schema policy needs an entry")],
    )


class LegacySchemaPolicyStore(Protocol):
    """Keeps legacy schema policies by code."""

    def find(self, code: str) -> LegacySchemaPolicy | None: ...

    def save(self, item: LegacySchemaPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacySchemaPolicy]: ...


@dataclass
class MemoryLegacySchemaPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacySchemaPolicy]
    order: list[str]

    def find(self, code: str) -> LegacySchemaPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacySchemaPolicy) -> None:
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

    def list(self) -> list[LegacySchemaPolicy]:
        out: list[LegacySchemaPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schema_policy_store() -> LegacySchemaPolicyStore:
    return MemoryLegacySchemaPolicyStore(items={}, order=[])


@dataclass
class CachedLegacySchemaPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacySchemaPolicyStore
    entries: dict[str, LegacySchemaPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacySchemaPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacySchemaPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacySchemaPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacySchemaPolicy]:
        return self.inner.list()


def new_cached_legacy_schema_policy_store(
    inner: MemoryLegacySchemaPolicyStore,
    ttl: int,
    clock: Clock,
) -> LegacySchemaPolicyStore:
    return CachedLegacySchemaPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacySchemaPolicyQuery:
    """Selects legacy schema policies. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacySchemaPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacySchemaPolicy]) -> list[LegacySchemaPolicy]:
        matched: list[LegacySchemaPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schema_policies(
    store: LegacySchemaPolicyStore,
    query: LegacySchemaPolicyQuery,
) -> list[LegacySchemaPolicy]:
    return query.apply(store.list())


@dataclass
class LegacySchemaPolicyCoordinator:
    """Moves legacy schema policies through their life cycle and keeps a journal of what it did."""

    store: LegacySchemaPolicyStore
    validator: LegacySchemaPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schema policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacySchemaPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schema policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacySchemaPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_legacy_schema_policy_coordinator(
    store: LegacySchemaPolicyStore,
    clock: Clock,
) -> LegacySchemaPolicyCoordinator:
    return LegacySchemaPolicyCoordinator(
        store=store,
        validator=default_legacy_schema_policy_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_schema_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-schema-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_schema_policy_code(code: str) -> str:
    """Puts a legacy schema policy code in its canonical LSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSP-"):
        return clean
    return f"LSP-{clean.replace(' ', '-')}"


def legacy_schema_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22407.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22407.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_schema_policy(score: float) -> str:
    """Names the band a legacy schema policy score falls in."""
    if score < 10.3:
        return "high"
    if score < 50.0:
        return "elevated"
    if score < 97.4:
        return "low"
    return "medium"


def summarize_replay_allocations_for_policy(items: list[ReplayAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_schema_policies_from_allocation(items: list[ReplayAllocation]) -> list[LegacySchemaPolicy]:
    out: list[LegacySchemaPolicy] = []
    for item in items:
        derived = new_legacy_schema_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_legacy_schema_policy(item: LegacySchemaPolicy) -> str:
    return fallback_replay_proposal_bucket(item.adjusted_value())
