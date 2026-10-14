"""Tiered schema claims: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredSchemaClaimStatus(StrEnum):
    """Where a tiered schema claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredSchemaClaim:
    """The record of a tiered schema claim and its current status."""

    code: str
    label: str
    active: bool
    checksum: str
    reviewer: str
    score: float
    status: TieredSchemaClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaClaimStatus) -> bool:
        match self.status:
            case TieredSchemaClaimStatus.PLANNED:
                match next_:
                    case TieredSchemaClaimStatus.COMPLETED | TieredSchemaClaimStatus.CANCELLED:
                        return True
                return False
            case TieredSchemaClaimStatus.SCHEDULED:
                match next_:
                    case TieredSchemaClaimStatus.IN_PROGRESS | TieredSchemaClaimStatus.CANCELLED:
                        return True
                return False
            case TieredSchemaClaimStatus.IN_PROGRESS:
                match next_:
                    case TieredSchemaClaimStatus.CANCELLED:
                        return True
                return False
            case TieredSchemaClaimStatus.COMPLETED:
                return next_ == TieredSchemaClaimStatus.CANCELLED
        return False

    def move_to(self, next_: TieredSchemaClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> TieredSchemaClaim:
        return TieredSchemaClaim(
            code=self.code,
            label=self.label,
            active=self.active,
            checksum=self.checksum,
            reviewer=self.reviewer,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_schema_claim(code: str, label: str) -> TieredSchemaClaim:
    """Starts a tiered schema claim in status planned."""
    return TieredSchemaClaim(
        code=code,
        label=label,
        active=False,
        checksum="",
        reviewer="",
        score=0.0,
        status=TieredSchemaClaimStatus.PLANNED,
    )


class TieredSchemaClaimRule(Protocol):
    """A rule a tiered schema claim must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaClaim) -> list[str]: ...


@dataclass
class TieredSchemaClaimChecksumLengthRule:
    max_length: int

    def check(self, item: TieredSchemaClaim) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaClaimRequiredReviewerRule:
    message: str

    def check(self, item: TieredSchemaClaim) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaClaimAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: TieredSchemaClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is blocked"]
        return []


@dataclass
class TieredSchemaClaimLabelLengthRule:
    max_length: int

    def check(self, item: TieredSchemaClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaClaimValidator:
    """Runs every rule of a tiered schema claim."""

    rules: list[TieredSchemaClaimRule]

    def validate(self, item: TieredSchemaClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSchemaClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_claim_validator() -> TieredSchemaClaimValidator:
    return TieredSchemaClaimValidator(
        rules=[TieredSchemaClaimChecksumLengthRule(max_length=86400), TieredSchemaClaimRequiredReviewerRule(message="tiered schema claim needs an entry"), TieredSchemaClaimAllowedReviewerRule(allowed=["global", "manual", "legacy"]), TieredSchemaClaimLabelLengthRule(max_length=64)],
    )


class TieredSchemaClaimStore(Protocol):
    """Keeps tiered schema claims by code."""

    def find(self, code: str) -> TieredSchemaClaim | None: ...

    def save(self, item: TieredSchemaClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSchemaClaim]: ...


@dataclass
class MemoryTieredSchemaClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSchemaClaim]
    order: list[str]

    def find(self, code: str) -> TieredSchemaClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSchemaClaim) -> None:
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

    def list(self) -> list[TieredSchemaClaim]:
        out: list[TieredSchemaClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schema_claim_store() -> TieredSchemaClaimStore:
    return MemoryTieredSchemaClaimStore(items={}, order=[])


@dataclass
class CachedTieredSchemaClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSchemaClaimStore
    entries: dict[str, TieredSchemaClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSchemaClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSchemaClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSchemaClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSchemaClaim]:
        return self.inner.list()


def new_cached_tiered_schema_claim_store(
    inner: MemoryTieredSchemaClaimStore,
    ttl: int,
    clock: Clock,
) -> TieredSchemaClaimStore:
    return CachedTieredSchemaClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredSchemaClaimQuery:
    """Selects tiered schema claims. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSchemaClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSchemaClaim]) -> list[TieredSchemaClaim]:
        matched: list[TieredSchemaClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schema_claims(
    store: TieredSchemaClaimStore,
    query: TieredSchemaClaimQuery,
) -> list[TieredSchemaClaim]:
    return query.apply(store.list())


def classify_tiered_schema_claim(score: float) -> str:
    """Names the band a tiered schema claim score falls in."""
    if score < 23.6:
        return "high"
    if score < 63.3:
        return "low"
    if score < 73.2:
        return "ok"
    return "critical"


def probe_tiered_schema_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-schema-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
