"""Regional parameter digests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalParameterDigestStatus(StrEnum):
    """Where a regional parameter digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalParameterDigest:
    """A regional parameter digest. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    discount: float
    margin: float
    dataset_id: str
    currency: str
    expires_at: int
    summary: str
    row_count: int
    priority: int
    status: RegionalParameterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterDigestStatus) -> bool:
        match self.status:
            case RegionalParameterDigestStatus.NEW:
                return next_ == RegionalParameterDigestStatus.QUEUED or next_ == RegionalParameterDigestStatus.FAILED
            case RegionalParameterDigestStatus.QUEUED:
                match next_:
                    case RegionalParameterDigestStatus.RUNNING:
                        return True
                return False
            case RegionalParameterDigestStatus.RUNNING:
                match next_:
                    case RegionalParameterDigestStatus.DONE | RegionalParameterDigestStatus.FAILED:
                        return True
                return False
            case RegionalParameterDigestStatus.DONE:
                return next_ == RegionalParameterDigestStatus.FAILED
        return False

    def move_to(self, next_: RegionalParameterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) * float(self.row_count), 2)

    def copy(self) -> RegionalParameterDigest:
        return RegionalParameterDigest(
            code=self.code,
            title=self.title,
            amount=self.amount,
            discount=self.discount,
            margin=self.margin,
            dataset_id=self.dataset_id,
            currency=self.currency,
            expires_at=self.expires_at,
            summary=self.summary,
            row_count=self.row_count,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_parameter_digest(code: str, title: str) -> RegionalParameterDigest:
    """Starts a regional parameter digest in status new."""
    return RegionalParameterDigest(
        code=code,
        title=title,
        amount=0.0,
        discount=0.0,
        margin=0.0,
        dataset_id="",
        currency="",
        expires_at=0,
        summary="",
        row_count=0,
        priority=0,
        status=RegionalParameterDigestStatus.NEW,
    )


class RegionalParameterDigestRule(Protocol):
    """A rule a regional parameter digest must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterDigest) -> list[str]: ...


@dataclass
class RegionalParameterDigestRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalParameterDigest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterDigestRequiredCodeRule:
    message: str

    def check(self, item: RegionalParameterDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterDigestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalParameterDigest) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalParameterDigestValidator:
    """Runs every rule of a regional parameter digest."""

    rules: list[RegionalParameterDigestRule]

    def validate(self, item: RegionalParameterDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalParameterDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_digest_validator() -> RegionalParameterDigestValidator:
    return RegionalParameterDigestValidator(
        rules=[RegionalParameterDigestRequiredDatasetIdRule(message="regional parameter digest needs this field"), RegionalParameterDigestRequiredCodeRule(message="regional parameter digest needs an entry"), RegionalParameterDigestExpiresAtRangeRule(min=64, max=120)],
    )


class RegionalParameterDigestStore(Protocol):
    """Keeps regional parameter digests by code."""

    def find(self, code: str) -> RegionalParameterDigest | None: ...

    def save(self, item: RegionalParameterDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalParameterDigest]: ...


@dataclass
class MemoryRegionalParameterDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalParameterDigest]
    order: list[str]

    def find(self, code: str) -> RegionalParameterDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalParameterDigest) -> None:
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

    def list(self) -> list[RegionalParameterDigest]:
        out: list[RegionalParameterDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_parameter_digest_store() -> RegionalParameterDigestStore:
    return MemoryRegionalParameterDigestStore(items={}, order=[])


@dataclass
class CachedRegionalParameterDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalParameterDigestStore
    entries: dict[str, RegionalParameterDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalParameterDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalParameterDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalParameterDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalParameterDigest]:
        return self.inner.list()


def new_cached_regional_parameter_digest_store(
    inner: MemoryRegionalParameterDigestStore,
    ttl: int,
    clock: Clock,
) -> RegionalParameterDigestStore:
    return CachedRegionalParameterDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalParameterDigestQuery:
    """Selects regional parameter digests. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalParameterDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalParameterDigest]) -> list[RegionalParameterDigest]:
        matched: list[RegionalParameterDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_parameter_digests(
    store: RegionalParameterDigestStore,
    query: RegionalParameterDigestQuery,
) -> list[RegionalParameterDigest]:
    return query.apply(store.list())


@dataclass
class RegionalParameterDigestDesk:
    """Moves regional parameter digests through their life cycle and keeps a journal of what it did."""

    store: RegionalParameterDigestStore
    validator: RegionalParameterDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalParameterDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalParameterDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_regional_parameter_digest_desk(
    store: RegionalParameterDigestStore,
    clock: Clock,
) -> RegionalParameterDigestDesk:
    return RegionalParameterDigestDesk(
        store=store,
        validator=default_regional_parameter_digest_validator(),
        clock=clock,
        journal=[],
    )


def regional_parameter_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68860.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68860.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_parameter_digest_code(code: str) -> str:
    """Puts a regional parameter digest code in its canonical RPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPD-"):
        return clean
    return f"RPD-{clean.replace(' ', '-')}"


def probe_regional_parameter_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-parameter-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
