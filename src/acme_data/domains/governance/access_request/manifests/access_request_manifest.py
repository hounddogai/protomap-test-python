"""Access request manifests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AccessRequestManifestStatus(StrEnum):
    """Where a access request manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AccessRequestManifest:
    """One access request manifest, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    phone: str
    summary: str
    attributes: dict[str, str]
    archived: bool
    checksum: str
    segment: str
    sequence: int
    status: AccessRequestManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestManifestStatus) -> bool:
        match self.status:
            case AccessRequestManifestStatus.OPEN:
                match next_:
                    case AccessRequestManifestStatus.REOPENED:
                        return True
                return False
            case AccessRequestManifestStatus.IN_REVIEW:
                return next_ == AccessRequestManifestStatus.REOPENED or next_ == AccessRequestManifestStatus.ARCHIVED
            case AccessRequestManifestStatus.RESOLVED:
                match next_:
                    case AccessRequestManifestStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestManifestStatus.REOPENED:
                return next_ == AccessRequestManifestStatus.ARCHIVED
        return False

    def move_to(self, next_: AccessRequestManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'access request manifest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> AccessRequestManifest:
        return AccessRequestManifest(
            code=self.code,
            label=self.label,
            tags=self.tags,
            phone=self.phone,
            summary=self.summary,
            attributes=self.attributes,
            archived=self.archived,
            checksum=self.checksum,
            segment=self.segment,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_access_request_manifest(code: str, label: str) -> AccessRequestManifest:
    """Starts a access request manifest in status open."""
    return AccessRequestManifest(
        code=code,
        label=label,
        tags=[],
        phone="",
        summary="",
        attributes={},
        archived=False,
        checksum="",
        segment="",
        sequence=0,
        status=AccessRequestManifestStatus.OPEN,
    )


class AccessRequestManifestRule(Protocol):
    """A rule a access request manifest must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestManifest) -> list[str]: ...


@dataclass
class AccessRequestManifestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AccessRequestManifest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AccessRequestManifestRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestManifestRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestManifestRequiredPhoneRule:
    message: str

    def check(self, item: AccessRequestManifest) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestManifestArchivedGuardRule:
    limit: int

    def check(self, item: AccessRequestManifest) -> list[str]:
        if item.archived and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while archived"]
        return []


@dataclass
class AccessRequestManifestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AccessRequestManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class AccessRequestManifestValidator:
    """Runs every rule of a access request manifest."""

    rules: list[AccessRequestManifestRule]

    def validate(self, item: AccessRequestManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_manifest_validator() -> AccessRequestManifestValidator:
    return AccessRequestManifestValidator(
        rules=[AccessRequestManifestTagsLimitRule(max_count=80, banned=[]), AccessRequestManifestRequiredCodeRule(message="access request manifest needs an entry"), AccessRequestManifestRequiredLabelRule(message="access request manifest needs an entry"), AccessRequestManifestRequiredPhoneRule(message="access request manifest needs a value"), AccessRequestManifestArchivedGuardRule(limit=3600), AccessRequestManifestAllowedLabelRule(allowed=["weighted"])],
    )


class AccessRequestManifestStore(Protocol):
    """Keeps access request manifests by code."""

    def find(self, code: str) -> AccessRequestManifest | None: ...

    def save(self, item: AccessRequestManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestManifest]: ...


@dataclass
class MemoryAccessRequestManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestManifest]
    order: list[str]

    def find(self, code: str) -> AccessRequestManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestManifest) -> None:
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

    def list(self) -> list[AccessRequestManifest]:
        out: list[AccessRequestManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_manifest_store() -> AccessRequestManifestStore:
    return MemoryAccessRequestManifestStore(items={}, order=[])


@dataclass
class CachedAccessRequestManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestManifestStore
    entries: dict[str, AccessRequestManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestManifest]:
        return self.inner.list()


def new_cached_access_request_manifest_store(
    inner: MemoryAccessRequestManifestStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestManifestStore:
    return CachedAccessRequestManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestManifestQuery:
    """Selects access request manifests. Empty fields match all."""

    segment: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestManifest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestManifest]) -> list[AccessRequestManifest]:
        matched: list[AccessRequestManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_manifests(
    store: AccessRequestManifestStore,
    query: AccessRequestManifestQuery,
) -> list[AccessRequestManifest]:
    return query.apply(store.list())


@dataclass
class AccessRequestManifestView:
    """How screens and exports show a access request manifest."""

    code: str
    label_text: str
    phone_text: str
    summary: str
    archived: str
    checksum: str
    segment: str
    sequence_text: str
    status_label: str


def to_access_request_manifest_view(item: AccessRequestManifest) -> AccessRequestManifestView:
    return AccessRequestManifestView(
        code=item.code,
        label_text=item.label,
        phone_text=item.phone,
        summary=item.summary,
        archived=f"{item.archived}",
        checksum=item.checksum,
        segment=truncate(item.segment, 80),
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_manifest_views(items: list[AccessRequestManifest]) -> list[AccessRequestManifestView]:
    views: list[AccessRequestManifestView] = []
    for item in items:
        views.append(to_access_request_manifest_view(item))
    return views


def sum_access_request_manifest_view(view: AccessRequestManifestView) -> float:
    parsed_sequence = int(view.sequence_text)
    return float(parsed_sequence)


@dataclass
class AccessRequestManifestWorkflow:
    """Moves access request manifests through their life cycle and keeps a journal of what it did."""

    store: AccessRequestManifestStore
    validator: AccessRequestManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestManifestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestManifestStatus.ARCHIVED)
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


def new_access_request_manifest_workflow(
    store: AccessRequestManifestStore,
    clock: Clock,
) -> AccessRequestManifestWorkflow:
    return AccessRequestManifestWorkflow(
        store=store,
        validator=default_access_request_manifest_validator(),
        clock=clock,
        journal=[],
    )


def access_request_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_access_request_manifest_code(code: str) -> str:
    """Puts a access request manifest code in its canonical ARM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARM-"):
        return clean
    return f"ARM-{clean.replace(' ', '-')}"


def merge_access_request_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def access_request_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
