"""Classification manifests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ClassificationManifestStatus(StrEnum):
    """Where a classification manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ClassificationManifest:
    """A classification manifest as the classification team keeps it."""

    code: str
    title: str
    score: float
    schema_version: int
    country: str
    channel: str
    checksum: str
    status: ClassificationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ClassificationManifestStatus) -> bool:
        match self.status:
            case ClassificationManifestStatus.DRAFT:
                return next_ == ClassificationManifestStatus.ACTIVE
            case ClassificationManifestStatus.PENDING:
                match next_:
                    case ClassificationManifestStatus.ACTIVE | ClassificationManifestStatus.CLOSED:
                        return True
                return False
            case ClassificationManifestStatus.ACTIVE:
                return next_ == ClassificationManifestStatus.SUSPENDED
            case ClassificationManifestStatus.SUSPENDED:
                return next_ == ClassificationManifestStatus.CLOSED
        return False

    def move_to(self, next_: ClassificationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'classification manifest'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.score * float(self.schema_version), 2)

    def copy(self) -> ClassificationManifest:
        return ClassificationManifest(
            code=self.code,
            title=self.title,
            score=self.score,
            schema_version=self.schema_version,
            country=self.country,
            channel=self.channel,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_classification_manifest(code: str, title: str) -> ClassificationManifest:
    """Starts a classification manifest in status draft."""
    return ClassificationManifest(
        code=code,
        title=title,
        score=0.0,
        schema_version=0,
        country="",
        channel="",
        checksum="",
        status=ClassificationManifestStatus.DRAFT,
    )


class ClassificationManifestRule(Protocol):
    """A rule a classification manifest must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationManifest) -> list[str]: ...


@dataclass
class ClassificationManifestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationManifest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ClassificationManifestCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationManifestCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationManifestChannelLengthRule:
    max_length: int

    def check(self, item: ClassificationManifest) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationManifestValidator:
    """Runs every rule of a classification manifest."""

    rules: list[ClassificationManifestRule]

    def validate(self, item: ClassificationManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_manifest_validator() -> ClassificationManifestValidator:
    return ClassificationManifestValidator(
        rules=[ClassificationManifestSchemaVersionRangeRule(min=16, max=32), ClassificationManifestCodePrefixRule(prefix="X"), ClassificationManifestCodeLengthRule(max_length=16), ClassificationManifestChannelLengthRule(max_length=1000)],
    )


class ClassificationManifestStore(Protocol):
    """Keeps classification manifests by code."""

    def find(self, code: str) -> ClassificationManifest | None: ...

    def save(self, item: ClassificationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationManifest]: ...


@dataclass
class MemoryClassificationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationManifest]
    order: list[str]

    def find(self, code: str) -> ClassificationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationManifest) -> None:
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

    def list(self) -> list[ClassificationManifest]:
        out: list[ClassificationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_manifest_store() -> ClassificationManifestStore:
    return MemoryClassificationManifestStore(items={}, order=[])


@dataclass
class CachedClassificationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationManifestStore
    entries: dict[str, ClassificationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationManifest]:
        return self.inner.list()


def new_cached_classification_manifest_store(
    inner: MemoryClassificationManifestStore,
    ttl: int,
    clock: Clock,
) -> ClassificationManifestStore:
    return CachedClassificationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationManifestQuery:
    """Selects classification manifests. Empty fields match all."""

    country: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationManifest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationManifest]) -> list[ClassificationManifest]:
        matched: list[ClassificationManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_manifests(
    store: ClassificationManifestStore,
    query: ClassificationManifestQuery,
) -> list[ClassificationManifest]:
    return query.apply(store.list())


@dataclass
class ClassificationManifestDesk:
    """Moves classification manifests through their life cycle and keeps a journal of what it did."""

    store: ClassificationManifestStore
    validator: ClassificationManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationManifestStatus.CLOSED)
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


def new_classification_manifest_desk(
    store: ClassificationManifestStore,
    clock: Clock,
) -> ClassificationManifestDesk:
    return ClassificationManifestDesk(
        store=store,
        validator=default_classification_manifest_validator(),
        clock=clock,
        journal=[],
    )


def classification_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_classification_manifest_code(code: str) -> str:
    """Puts a classification manifest code in its canonical CM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CM-"):
        return clean
    return f"CM-{clean.replace(' ', '-')}"
