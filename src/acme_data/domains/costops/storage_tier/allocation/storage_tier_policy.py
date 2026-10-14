"""Storage tier policies: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StorageTierPolicyStatus(StrEnum):
    """Where a storage tier policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierPolicy:
    """The record of a storage tier policy and its current status."""

    code: str
    name: str
    phone: str
    summary: str
    external_ref: str
    locale: str
    pinned: bool
    ratio: float
    job_id: str
    status: StorageTierPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierPolicyStatus) -> bool:
        match self.status:
            case StorageTierPolicyStatus.IDLE:
                return next_ == StorageTierPolicyStatus.DRAINING or next_ == StorageTierPolicyStatus.STOPPED
            case StorageTierPolicyStatus.WARMING:
                return next_ == StorageTierPolicyStatus.READY or next_ == StorageTierPolicyStatus.STOPPED
            case StorageTierPolicyStatus.READY:
                match next_:
                    case StorageTierPolicyStatus.DRAINING | StorageTierPolicyStatus.STOPPED:
                        return True
                return False
            case StorageTierPolicyStatus.DRAINING:
                return next_ == StorageTierPolicyStatus.STOPPED
        return False

    def move_to(self, next_: StorageTierPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> StorageTierPolicy:
        return StorageTierPolicy(
            code=self.code,
            name=self.name,
            phone=self.phone,
            summary=self.summary,
            external_ref=self.external_ref,
            locale=self.locale,
            pinned=self.pinned,
            ratio=self.ratio,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_storage_tier_policy(code: str, name: str) -> StorageTierPolicy:
    """Starts a storage tier policy in status idle."""
    return StorageTierPolicy(
        code=code,
        name=name,
        phone="",
        summary="",
        external_ref="",
        locale="",
        pinned=False,
        ratio=0.0,
        job_id="",
        status=StorageTierPolicyStatus.IDLE,
    )


class StorageTierPolicyRule(Protocol):
    """A rule a storage tier policy must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierPolicy) -> list[str]: ...


@dataclass
class StorageTierPolicyRequiredSummaryRule:
    message: str

    def check(self, item: StorageTierPolicy) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierPolicyCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierPolicyPhoneLengthRule:
    max_length: int

    def check(self, item: StorageTierPolicy) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierPolicyCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierPolicyValidator:
    """Runs every rule of a storage tier policy."""

    rules: list[StorageTierPolicyRule]

    def validate(self, item: StorageTierPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_policy_validator() -> StorageTierPolicyValidator:
    return StorageTierPolicyValidator(
        rules=[StorageTierPolicyRequiredSummaryRule(message="storage tier policy needs a value"), StorageTierPolicyCodeLengthRule(max_length=1000), StorageTierPolicyPhoneLengthRule(max_length=120), StorageTierPolicyCodePrefixRule(prefix="REF")],
    )


class StorageTierPolicyStore(Protocol):
    """Keeps storage tier policies by code."""

    def find(self, code: str) -> StorageTierPolicy | None: ...

    def save(self, item: StorageTierPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierPolicy]: ...


@dataclass
class MemoryStorageTierPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierPolicy]
    order: list[str]

    def find(self, code: str) -> StorageTierPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierPolicy) -> None:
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

    def list(self) -> list[StorageTierPolicy]:
        out: list[StorageTierPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_policy_store() -> StorageTierPolicyStore:
    return MemoryStorageTierPolicyStore(items={}, order=[])


@dataclass
class CachedStorageTierPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierPolicyStore
    entries: dict[str, StorageTierPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierPolicy]:
        return self.inner.list()


def new_cached_storage_tier_policy_store(
    inner: MemoryStorageTierPolicyStore,
    ttl: int,
    clock: Clock,
) -> StorageTierPolicyStore:
    return CachedStorageTierPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierPolicyQuery:
    """Selects storage tier policies. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierPolicy) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierPolicy]) -> list[StorageTierPolicy]:
        matched: list[StorageTierPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_policies(
    store: StorageTierPolicyStore,
    query: StorageTierPolicyQuery,
) -> list[StorageTierPolicy]:
    return query.apply(store.list())


@dataclass
class StorageTierPolicyDesk:
    """Moves storage tier policies through their life cycle and keeps a journal of what it did."""

    store: StorageTierPolicyStore
    validator: StorageTierPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierPolicyStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierPolicyStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_storage_tier_policy_desk(store: StorageTierPolicyStore, clock: Clock) -> StorageTierPolicyDesk:
    return StorageTierPolicyDesk(
        store=store,
        validator=default_storage_tier_policy_validator(),
        clock=clock,
        journal=[],
    )


def storage_tier_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_storage_tier_policy_code(code: str) -> str:
    """Puts a storage tier policy code in its canonical STP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STP-"):
        return clean
    return f"STP-{clean.replace(' ', '-')}"


def probe_storage_tier_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
