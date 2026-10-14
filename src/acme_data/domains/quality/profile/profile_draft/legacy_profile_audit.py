"""Legacy profile audits: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyProfileAuditStatus(StrEnum):
    """Where a legacy profile audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyProfileAudit:
    """A legacy profile audit as the profile team keeps it."""

    code: str
    label: str
    cost: float
    external_ref: str
    currency: str
    floor_value: float
    status: LegacyProfileAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyProfileAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyProfileAuditStatus) -> bool:
        match self.status:
            case LegacyProfileAuditStatus.IDLE:
                return next_ == LegacyProfileAuditStatus.WARMING or next_ == LegacyProfileAuditStatus.DRAINING
            case LegacyProfileAuditStatus.WARMING:
                match next_:
                    case LegacyProfileAuditStatus.DRAINING:
                        return True
                return False
            case LegacyProfileAuditStatus.READY:
                return next_ == LegacyProfileAuditStatus.DRAINING
            case LegacyProfileAuditStatus.DRAINING:
                match next_:
                    case LegacyProfileAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyProfileAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy profile audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(self.cost * self.floor_value, 2)

    def copy(self) -> LegacyProfileAudit:
        return LegacyProfileAudit(
            code=self.code,
            label=self.label,
            cost=self.cost,
            external_ref=self.external_ref,
            currency=self.currency,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_profile_audit(code: str, label: str) -> LegacyProfileAudit:
    """Starts a legacy profile audit in status idle."""
    return LegacyProfileAudit(
        code=code,
        label=label,
        cost=0.0,
        external_ref="",
        currency="",
        floor_value=0.0,
        status=LegacyProfileAuditStatus.IDLE,
    )


class LegacyProfileAuditRule(Protocol):
    """A rule a legacy profile audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyProfileAudit) -> list[str]: ...


@dataclass
class LegacyProfileAuditRequiredCurrencyRule:
    message: str

    def check(self, item: LegacyProfileAudit) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileAuditRequiredExternalRefRule:
    message: str

    def check(self, item: LegacyProfileAudit) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyProfileAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class LegacyProfileAuditCurrencyLengthRule:
    max_length: int

    def check(self, item: LegacyProfileAudit) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileAuditValidator:
    """Runs every rule of a legacy profile audit."""

    rules: list[LegacyProfileAuditRule]

    def validate(self, item: LegacyProfileAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyProfileAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyProfileAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_profile_audit_validator() -> LegacyProfileAuditValidator:
    return LegacyProfileAuditValidator(
        rules=[LegacyProfileAuditRequiredCurrencyRule(message="legacy profile audit needs this field"), LegacyProfileAuditRequiredExternalRefRule(message="legacy profile audit needs a value"), LegacyProfileAuditAllowedCodeRule(allowed=[]), LegacyProfileAuditCurrencyLengthRule(max_length=32)],
    )


class LegacyProfileAuditStore(Protocol):
    """Keeps legacy profile audits by code."""

    def find(self, code: str) -> LegacyProfileAudit | None: ...

    def save(self, item: LegacyProfileAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyProfileAudit]: ...


@dataclass
class MemoryLegacyProfileAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyProfileAudit]
    order: list[str]

    def find(self, code: str) -> LegacyProfileAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyProfileAudit) -> None:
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

    def list(self) -> list[LegacyProfileAudit]:
        out: list[LegacyProfileAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_profile_audit_store() -> LegacyProfileAuditStore:
    return MemoryLegacyProfileAuditStore(items={}, order=[])


@dataclass
class CachedLegacyProfileAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyProfileAuditStore
    entries: dict[str, LegacyProfileAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyProfileAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyProfileAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyProfileAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyProfileAudit]:
        return self.inner.list()


def new_cached_legacy_profile_audit_store(
    inner: MemoryLegacyProfileAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyProfileAuditStore:
    return CachedLegacyProfileAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyProfileAuditQuery:
    """Selects legacy profile audits. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyProfileAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyProfileAudit]) -> list[LegacyProfileAudit]:
        matched: list[LegacyProfileAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_profile_audits(
    store: LegacyProfileAuditStore,
    query: LegacyProfileAuditQuery,
) -> list[LegacyProfileAudit]:
    return query.apply(store.list())


@dataclass
class LegacyProfileAuditCoordinator:
    """Moves legacy profile audits through their life cycle and keeps a journal of what it did."""

    store: LegacyProfileAuditStore
    validator: LegacyProfileAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyProfileAuditStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyProfileAuditStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_legacy_profile_audit_coordinator(
    store: LegacyProfileAuditStore,
    clock: Clock,
) -> LegacyProfileAuditCoordinator:
    return LegacyProfileAuditCoordinator(
        store=store,
        validator=default_legacy_profile_audit_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_profile_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-profile-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_profile_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80961.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80961.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_profile_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
