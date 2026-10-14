"""Strict retention drafts: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictRetentionDraftStatus(StrEnum):
    """Where a strict retention draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictRetentionDraft:
    """A strict retention draft as the retention team keeps it."""

    code: str
    name: str
    limit: int
    schema_version: int
    margin: float
    checksum: str
    region: str
    status: StrictRetentionDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRetentionDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictRetentionDraftStatus) -> bool:
        match self.status:
            case StrictRetentionDraftStatus.OPEN:
                return next_ == StrictRetentionDraftStatus.ARCHIVED
            case StrictRetentionDraftStatus.IN_REVIEW:
                return next_ == StrictRetentionDraftStatus.RESOLVED
            case StrictRetentionDraftStatus.RESOLVED:
                match next_:
                    case StrictRetentionDraftStatus.REOPENED | StrictRetentionDraftStatus.ARCHIVED:
                        return True
                return False
            case StrictRetentionDraftStatus.REOPENED:
                match next_:
                    case StrictRetentionDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictRetentionDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict retention draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'strict retention draft'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.limit) - float(self.schema_version), 2)

    def copy(self) -> StrictRetentionDraft:
        return StrictRetentionDraft(
            code=self.code,
            name=self.name,
            limit=self.limit,
            schema_version=self.schema_version,
            margin=self.margin,
            checksum=self.checksum,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_retention_draft(code: str, name: str) -> StrictRetentionDraft:
    """Starts a strict retention draft in status open."""
    return StrictRetentionDraft(
        code=code,
        name=name,
        limit=0,
        schema_version=0,
        margin=0.0,
        checksum="",
        region="",
        status=StrictRetentionDraftStatus.OPEN,
    )


class StrictRetentionDraftRule(Protocol):
    """A rule a strict retention draft must pass. Check returns its problems, or none."""

    def check(self, item: StrictRetentionDraft) -> list[str]: ...


@dataclass
class StrictRetentionDraftLimitRangeRule:
    min: int
    max: int

    def check(self, item: StrictRetentionDraft) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictRetentionDraftRequiredChecksumRule:
    message: str

    def check(self, item: StrictRetentionDraft) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionDraftChecksumLengthRule:
    max_length: int

    def check(self, item: StrictRetentionDraft) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictRetentionDraftValidator:
    """Runs every rule of a strict retention draft."""

    rules: list[StrictRetentionDraftRule]

    def validate(self, item: StrictRetentionDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictRetentionDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRetentionDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_retention_draft_validator() -> StrictRetentionDraftValidator:
    return StrictRetentionDraftValidator(
        rules=[StrictRetentionDraftLimitRangeRule(min=120, max=86400), StrictRetentionDraftRequiredChecksumRule(message="strict retention draft needs a value"), StrictRetentionDraftChecksumLengthRule(max_length=3600)],
    )


class StrictRetentionDraftStore(Protocol):
    """Keeps strict retention drafts by code."""

    def find(self, code: str) -> StrictRetentionDraft | None: ...

    def save(self, item: StrictRetentionDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRetentionDraft]: ...


@dataclass
class MemoryStrictRetentionDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRetentionDraft]
    order: list[str]

    def find(self, code: str) -> StrictRetentionDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRetentionDraft) -> None:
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

    def list(self) -> list[StrictRetentionDraft]:
        out: list[StrictRetentionDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_retention_draft_store() -> StrictRetentionDraftStore:
    return MemoryStrictRetentionDraftStore(items={}, order=[])


@dataclass
class CachedStrictRetentionDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRetentionDraftStore
    entries: dict[str, StrictRetentionDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRetentionDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRetentionDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRetentionDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRetentionDraft]:
        return self.inner.list()


def new_cached_strict_retention_draft_store(
    inner: MemoryStrictRetentionDraftStore,
    ttl: int,
    clock: Clock,
) -> StrictRetentionDraftStore:
    return CachedStrictRetentionDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictRetentionDraftQuery:
    """Selects strict retention drafts. Empty fields match all."""

    region: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRetentionDraft) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRetentionDraft]) -> list[StrictRetentionDraft]:
        matched: list[StrictRetentionDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_retention_drafts(
    store: StrictRetentionDraftStore,
    query: StrictRetentionDraftQuery,
) -> list[StrictRetentionDraft]:
    return query.apply(store.list())


@dataclass
class StrictRetentionDraftService:
    """Moves strict retention drafts through their life cycle and keeps a journal of what it did."""

    store: StrictRetentionDraftStore
    validator: StrictRetentionDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictRetentionDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictRetentionDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_strict_retention_draft_service(
    store: StrictRetentionDraftStore,
    clock: Clock,
) -> StrictRetentionDraftService:
    return StrictRetentionDraftService(
        store=store,
        validator=default_strict_retention_draft_validator(),
        clock=clock,
        journal=[],
    )


def strict_retention_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_strict_retention_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-retention-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
