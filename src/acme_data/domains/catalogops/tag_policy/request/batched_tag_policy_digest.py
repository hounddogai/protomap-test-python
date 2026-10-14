"""Batched tag policy digests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedTagPolicyDigestStatus(StrEnum):
    """Where a batched tag policy digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedTagPolicyDigest:
    """One batched tag policy digest, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    cost: float
    ceiling: float
    status: BatchedTagPolicyDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTagPolicyDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedTagPolicyDigestStatus) -> bool:
        match self.status:
            case BatchedTagPolicyDigestStatus.NEW:
                match next_:
                    case BatchedTagPolicyDigestStatus.RUNNING | BatchedTagPolicyDigestStatus.DONE:
                        return True
                return False
            case BatchedTagPolicyDigestStatus.QUEUED:
                return next_ == BatchedTagPolicyDigestStatus.FAILED
            case BatchedTagPolicyDigestStatus.RUNNING:
                return next_ == BatchedTagPolicyDigestStatus.DONE or next_ == BatchedTagPolicyDigestStatus.FAILED
            case BatchedTagPolicyDigestStatus.DONE:
                match next_:
                    case BatchedTagPolicyDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedTagPolicyDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched tag policy digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.ceiling - self.cost, 2)

    def copy(self) -> BatchedTagPolicyDigest:
        return BatchedTagPolicyDigest(
            code=self.code,
            title=self.title,
            description=self.description,
            cost=self.cost,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_tag_policy_digest(code: str, title: str) -> BatchedTagPolicyDigest:
    """Starts a batched tag policy digest in status new."""
    return BatchedTagPolicyDigest(
        code=code,
        title=title,
        description="",
        cost=0.0,
        ceiling=0.0,
        status=BatchedTagPolicyDigestStatus.NEW,
    )


class BatchedTagPolicyDigestRule(Protocol):
    """A rule a batched tag policy digest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTagPolicyDigest) -> list[str]: ...


@dataclass
class BatchedTagPolicyDigestDescriptionLengthRule:
    max_length: int

    def check(self, item: BatchedTagPolicyDigest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTagPolicyDigestCostRangeRule:
    min: float
    max: float

    def check(self, item: BatchedTagPolicyDigest) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class BatchedTagPolicyDigestCodePrefixRule:
    prefix: str

    def check(self, item: BatchedTagPolicyDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedTagPolicyDigestValidator:
    """Runs every rule of a batched tag policy digest."""

    rules: list[BatchedTagPolicyDigestRule]

    def validate(self, item: BatchedTagPolicyDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedTagPolicyDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTagPolicyDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_tag_policy_digest_validator() -> BatchedTagPolicyDigestValidator:
    return BatchedTagPolicyDigestValidator(
        rules=[BatchedTagPolicyDigestDescriptionLengthRule(max_length=120), BatchedTagPolicyDigestCostRangeRule(min=4.4, max=3257.9), BatchedTagPolicyDigestCodePrefixRule(prefix="X")],
    )


class BatchedTagPolicyDigestStore(Protocol):
    """Keeps batched tag policy digests by code."""

    def find(self, code: str) -> BatchedTagPolicyDigest | None: ...

    def save(self, item: BatchedTagPolicyDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTagPolicyDigest]: ...


@dataclass
class MemoryBatchedTagPolicyDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTagPolicyDigest]
    order: list[str]

    def find(self, code: str) -> BatchedTagPolicyDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTagPolicyDigest) -> None:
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

    def list(self) -> list[BatchedTagPolicyDigest]:
        out: list[BatchedTagPolicyDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_tag_policy_digest_store() -> BatchedTagPolicyDigestStore:
    return MemoryBatchedTagPolicyDigestStore(items={}, order=[])


@dataclass
class CachedBatchedTagPolicyDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTagPolicyDigestStore
    entries: dict[str, BatchedTagPolicyDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTagPolicyDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTagPolicyDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTagPolicyDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTagPolicyDigest]:
        return self.inner.list()


def new_cached_batched_tag_policy_digest_store(
    inner: MemoryBatchedTagPolicyDigestStore,
    ttl: int,
    clock: Clock,
) -> BatchedTagPolicyDigestStore:
    return CachedBatchedTagPolicyDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTagPolicyDigestQuery:
    """Selects batched tag policy digests. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTagPolicyDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTagPolicyDigest]) -> list[BatchedTagPolicyDigest]:
        matched: list[BatchedTagPolicyDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_tag_policy_digests(
    store: BatchedTagPolicyDigestStore,
    query: BatchedTagPolicyDigestQuery,
) -> list[BatchedTagPolicyDigest]:
    return query.apply(store.list())


@dataclass
class BatchedTagPolicyDigestManager:
    """Moves batched tag policy digests through their life cycle and keeps a journal of what it did."""

    store: BatchedTagPolicyDigestStore
    validator: BatchedTagPolicyDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched tag policy digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedTagPolicyDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched tag policy digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedTagPolicyDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_batched_tag_policy_digest_manager(
    store: BatchedTagPolicyDigestStore,
    clock: Clock,
) -> BatchedTagPolicyDigestManager:
    return BatchedTagPolicyDigestManager(
        store=store,
        validator=default_batched_tag_policy_digest_validator(),
        clock=clock,
        journal=[],
    )


def merge_batched_tag_policy_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_tag_policy_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-tag-policy-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_tag_policy_digest_code(code: str) -> str:
    """Puts a batched tag policy digest code in its canonical BTPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTPD-"):
        return clean
    return f"BTPD-{clean.replace(' ', '-')}"
