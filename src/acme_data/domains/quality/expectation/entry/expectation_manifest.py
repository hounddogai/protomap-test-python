"""Expectation manifests: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ExpectationManifestStatus(StrEnum):
    """Where a expectation manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExpectationManifest:
    """A expectation manifest as the expectation team keeps it."""

    code: str
    name: str
    description: str
    batch_size: int
    tags: list[str]
    priority: int
    owner_id: str
    status: ExpectationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExpectationManifestStatus) -> bool:
        match self.status:
            case ExpectationManifestStatus.DRAFT:
                return next_ == ExpectationManifestStatus.ACTIVE
            case ExpectationManifestStatus.PENDING:
                match next_:
                    case ExpectationManifestStatus.ACTIVE | ExpectationManifestStatus.CLOSED:
                        return True
                return False
            case ExpectationManifestStatus.ACTIVE:
                return next_ == ExpectationManifestStatus.SUSPENDED or next_ == ExpectationManifestStatus.CLOSED
            case ExpectationManifestStatus.SUSPENDED:
                return next_ == ExpectationManifestStatus.CLOSED
        return False

    def move_to(self, next_: ExpectationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation manifest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.batch_size) - float(self.priority), 2)

    def copy(self) -> ExpectationManifest:
        return ExpectationManifest(
            code=self.code,
            name=self.name,
            description=self.description,
            batch_size=self.batch_size,
            tags=self.tags,
            priority=self.priority,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_expectation_manifest(code: str, name: str) -> ExpectationManifest:
    """Starts a expectation manifest in status draft."""
    return ExpectationManifest(
        code=code,
        name=name,
        description="",
        batch_size=0,
        tags=[],
        priority=0,
        owner_id="",
        status=ExpectationManifestStatus.DRAFT,
    )


class ExpectationManifestRule(Protocol):
    """A rule a expectation manifest must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationManifest) -> list[str]: ...


@dataclass
class ExpectationManifestOwnerIdLengthRule:
    max_length: int

    def check(self, item: ExpectationManifest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationManifestCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationManifestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ExpectationManifest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ExpectationManifestRequiredNameRule:
    message: str

    def check(self, item: ExpectationManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationManifestRequiredCodeRule:
    message: str

    def check(self, item: ExpectationManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationManifestValidator:
    """Runs every rule of a expectation manifest."""

    rules: list[ExpectationManifestRule]

    def validate(self, item: ExpectationManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_manifest_validator() -> ExpectationManifestValidator:
    return ExpectationManifestValidator(
        rules=[ExpectationManifestOwnerIdLengthRule(max_length=120), ExpectationManifestCodeLengthRule(max_length=86400), ExpectationManifestTagsLimitRule(max_count=80, banned=["seasonal", "regional"]), ExpectationManifestRequiredNameRule(message="expectation manifest needs a value"), ExpectationManifestRequiredCodeRule(message="expectation manifest needs an entry")],
    )


class ExpectationManifestStore(Protocol):
    """Keeps expectation manifests by code."""

    def find(self, code: str) -> ExpectationManifest | None: ...

    def save(self, item: ExpectationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationManifest]: ...


@dataclass
class MemoryExpectationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationManifest]
    order: list[str]

    def find(self, code: str) -> ExpectationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationManifest) -> None:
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

    def list(self) -> list[ExpectationManifest]:
        out: list[ExpectationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_manifest_store() -> ExpectationManifestStore:
    return MemoryExpectationManifestStore(items={}, order=[])


@dataclass
class CachedExpectationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationManifestStore
    entries: dict[str, ExpectationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationManifest]:
        return self.inner.list()


def new_cached_expectation_manifest_store(
    inner: MemoryExpectationManifestStore,
    ttl: int,
    clock: Clock,
) -> ExpectationManifestStore:
    return CachedExpectationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationManifestQuery:
    """Selects expectation manifests. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationManifest]) -> list[ExpectationManifest]:
        matched: list[ExpectationManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_manifests(
    store: ExpectationManifestStore,
    query: ExpectationManifestQuery,
) -> list[ExpectationManifest]:
    return query.apply(store.list())


@dataclass
class ExpectationManifestView:
    """How screens and exports show a expectation manifest."""

    code: str
    name_text: str
    description: str
    batch_size: str
    priority_text: str
    owner_id: str
    status_label: str


def to_expectation_manifest_view(item: ExpectationManifest) -> ExpectationManifestView:
    return ExpectationManifestView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 40),
        description=item.description,
        batch_size=str(item.batch_size),
        priority_text=str(item.priority),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_expectation_manifest_views(items: list[ExpectationManifest]) -> list[ExpectationManifestView]:
    views: list[ExpectationManifestView] = []
    for item in items:
        views.append(to_expectation_manifest_view(item))
    return views


def sum_expectation_manifest_view(view: ExpectationManifestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_priority = int(view.priority_text)
    return float(parsed_batch_size) + float(parsed_priority)


def classify_expectation_manifest(score: float) -> str:
    """Names the band a expectation manifest score falls in."""
    if score < 4.7:
        return "low"
    if score < 93.3:
        return "critical"
    if score < 95.3:
        return "medium"
    return "elevated"


def expectation_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64441.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64441.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_expectation_manifest_code(code: str) -> str:
    """Puts a expectation manifest code in its canonical EM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EM-"):
        return clean
    return f"EM-{clean.replace(' ', '-')}"


def expectation_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
