"""Certification scores: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class CertificationScoreStatus(StrEnum):
    """Where a certification score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationScore:
    """A certification score as the certification team keeps it."""

    code: str
    name: str
    tags: list[str]
    created_at: int
    updated_at: int
    partition: str
    drift: float
    schema_version: int
    summary: str
    status: CertificationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationScoreStatus) -> bool:
        match self.status:
            case CertificationScoreStatus.CREATED:
                match next_:
                    case CertificationScoreStatus.PUBLISHED:
                        return True
                return False
            case CertificationScoreStatus.VALIDATED:
                return next_ == CertificationScoreStatus.PUBLISHED or next_ == CertificationScoreStatus.RETIRED
            case CertificationScoreStatus.PUBLISHED:
                match next_:
                    case CertificationScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'certification score'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.created_at) - self.drift, 2)

    def copy(self) -> CertificationScore:
        return CertificationScore(
            code=self.code,
            name=self.name,
            tags=self.tags,
            created_at=self.created_at,
            updated_at=self.updated_at,
            partition=self.partition,
            drift=self.drift,
            schema_version=self.schema_version,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_score(code: str, name: str) -> CertificationScore:
    """Starts a certification score in status created."""
    return CertificationScore(
        code=code,
        name=name,
        tags=[],
        created_at=0,
        updated_at=0,
        partition="",
        drift=0.0,
        schema_version=0,
        summary="",
        status=CertificationScoreStatus.CREATED,
    )


class CertificationScoreRule(Protocol):
    """A rule a certification score must pass. Check returns its problems, or none."""

    def check(self, item: CertificationScore) -> list[str]: ...


@dataclass
class CertificationScoreNameLengthRule:
    max_length: int

    def check(self, item: CertificationScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationScoreTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: CertificationScore) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class CertificationScorePartitionLengthRule:
    max_length: int

    def check(self, item: CertificationScore) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationScoreRequiredSummaryRule:
    message: str

    def check(self, item: CertificationScore) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationScoreValidator:
    """Runs every rule of a certification score."""

    rules: list[CertificationScoreRule]

    def validate(self, item: CertificationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_score_validator() -> CertificationScoreValidator:
    return CertificationScoreValidator(
        rules=[CertificationScoreNameLengthRule(max_length=80), CertificationScoreTagsLimitRule(max_count=32, banned=[]), CertificationScorePartitionLengthRule(max_length=3600), CertificationScoreRequiredSummaryRule(message="certification score needs an entry")],
    )


class CertificationScoreStore(Protocol):
    """Keeps certification scores by code."""

    def find(self, code: str) -> CertificationScore | None: ...

    def save(self, item: CertificationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationScore]: ...


@dataclass
class MemoryCertificationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationScore]
    order: list[str]

    def find(self, code: str) -> CertificationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationScore) -> None:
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

    def list(self) -> list[CertificationScore]:
        out: list[CertificationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_score_store() -> CertificationScoreStore:
    return MemoryCertificationScoreStore(items={}, order=[])


@dataclass
class CachedCertificationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationScoreStore
    entries: dict[str, CertificationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationScore]:
        return self.inner.list()


def new_cached_certification_score_store(
    inner: MemoryCertificationScoreStore,
    ttl: int,
    clock: Clock,
) -> CertificationScoreStore:
    return CachedCertificationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationScoreQuery:
    """Selects certification scores. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationScore]) -> list[CertificationScore]:
        matched: list[CertificationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_scores(
    store: CertificationScoreStore,
    query: CertificationScoreQuery,
) -> list[CertificationScore]:
    return query.apply(store.list())


@dataclass
class CertificationScoreManager:
    """Moves certification scores through their life cycle and keeps a journal of what it did."""

    store: CertificationScoreStore
    validator: CertificationScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification score {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationScoreStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationScoreStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_certification_score_manager(store: CertificationScoreStore, clock: Clock) -> CertificationScoreManager:
    return CertificationScoreManager(
        store=store,
        validator=default_certification_score_validator(),
        clock=clock,
        journal=[],
    )


def certification_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def certification_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32396.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32396.0:
            break
        spent += amount
        accepted += 1
    return accepted
