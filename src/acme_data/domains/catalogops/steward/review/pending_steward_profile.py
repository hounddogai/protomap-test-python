"""Pending steward profiles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingStewardProfileStatus(StrEnum):
    """Where a pending steward profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingStewardProfile:
    """The record of a pending steward profile and its current status."""

    code: str
    title: str
    country: str
    row_count: int
    ratio: float
    archived: bool
    retries: int
    checksum: str
    locale: str
    feature_name: str
    status: PendingStewardProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStewardProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingStewardProfileStatus) -> bool:
        match self.status:
            case PendingStewardProfileStatus.DRAFT:
                return next_ == PendingStewardProfileStatus.ACTIVE
            case PendingStewardProfileStatus.PENDING:
                match next_:
                    case PendingStewardProfileStatus.SUSPENDED | PendingStewardProfileStatus.CLOSED:
                        return True
                return False
            case PendingStewardProfileStatus.ACTIVE:
                match next_:
                    case PendingStewardProfileStatus.SUSPENDED:
                        return True
                return False
            case PendingStewardProfileStatus.SUSPENDED:
                return next_ == PendingStewardProfileStatus.CLOSED
        return False

    def move_to(self, next_: PendingStewardProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending steward profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_load(self) -> float:
        return round(float(self.row_count) + float(self.retries), 2)

    def copy(self) -> PendingStewardProfile:
        return PendingStewardProfile(
            code=self.code,
            title=self.title,
            country=self.country,
            row_count=self.row_count,
            ratio=self.ratio,
            archived=self.archived,
            retries=self.retries,
            checksum=self.checksum,
            locale=self.locale,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_steward_profile(code: str, title: str) -> PendingStewardProfile:
    """Starts a pending steward profile in status draft."""
    return PendingStewardProfile(
        code=code,
        title=title,
        country="",
        row_count=0,
        ratio=0.0,
        archived=False,
        retries=0,
        checksum="",
        locale="",
        feature_name="",
        status=PendingStewardProfileStatus.DRAFT,
    )


class PendingStewardProfileRule(Protocol):
    """A rule a pending steward profile must pass. Check returns its problems, or none."""

    def check(self, item: PendingStewardProfile) -> list[str]: ...


@dataclass
class PendingStewardProfileCodePrefixRule:
    prefix: str

    def check(self, item: PendingStewardProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingStewardProfileCountryLengthRule:
    max_length: int

    def check(self, item: PendingStewardProfile) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingStewardProfileArchivedGuardRule:
    limit: int

    def check(self, item: PendingStewardProfile) -> list[str]:
        if item.archived and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingStewardProfileValidator:
    """Runs every rule of a pending steward profile."""

    rules: list[PendingStewardProfileRule]

    def validate(self, item: PendingStewardProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingStewardProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingStewardProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_steward_profile_validator() -> PendingStewardProfileValidator:
    return PendingStewardProfileValidator(
        rules=[PendingStewardProfileCodePrefixRule(prefix="REF"), PendingStewardProfileCountryLengthRule(max_length=120), PendingStewardProfileArchivedGuardRule(limit=1000)],
    )


class PendingStewardProfileStore(Protocol):
    """Keeps pending steward profiles by code."""

    def find(self, code: str) -> PendingStewardProfile | None: ...

    def save(self, item: PendingStewardProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingStewardProfile]: ...


@dataclass
class MemoryPendingStewardProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingStewardProfile]
    order: list[str]

    def find(self, code: str) -> PendingStewardProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingStewardProfile) -> None:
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

    def list(self) -> list[PendingStewardProfile]:
        out: list[PendingStewardProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_steward_profile_store() -> PendingStewardProfileStore:
    return MemoryPendingStewardProfileStore(items={}, order=[])


@dataclass
class CachedPendingStewardProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingStewardProfileStore
    entries: dict[str, PendingStewardProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingStewardProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingStewardProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingStewardProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingStewardProfile]:
        return self.inner.list()


def new_cached_pending_steward_profile_store(
    inner: MemoryPendingStewardProfileStore,
    ttl: int,
    clock: Clock,
) -> PendingStewardProfileStore:
    return CachedPendingStewardProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingStewardProfileQuery:
    """Selects pending steward profiles. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingStewardProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingStewardProfile]) -> list[PendingStewardProfile]:
        matched: list[PendingStewardProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_steward_profiles(
    store: PendingStewardProfileStore,
    query: PendingStewardProfileQuery,
) -> list[PendingStewardProfile]:
    return query.apply(store.list())


@dataclass
class PendingStewardProfileView:
    """How screens and exports show a pending steward profile."""

    code: str
    title: str
    country: str
    row_count: str
    ratio: str
    archived: str
    retries: str
    checksum: str
    locale: str
    feature_name: str
    status_label: str


def to_pending_steward_profile_view(item: PendingStewardProfile) -> PendingStewardProfileView:
    return PendingStewardProfileView(
        code=truncate(item.code, 40),
        title=item.title,
        country=item.country,
        row_count=str(item.row_count),
        ratio=format(item.ratio, ".2f"),
        archived=f"{item.archived}",
        retries=str(item.retries),
        checksum=item.checksum,
        locale=truncate(item.locale, 120),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_pending_steward_profile_views(items: list[PendingStewardProfile]) -> list[PendingStewardProfileView]:
    views: list[PendingStewardProfileView] = []
    for item in items:
        views.append(to_pending_steward_profile_view(item))
    return views


def sum_pending_steward_profile_view(view: PendingStewardProfileView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_ratio = float(view.ratio)
    parsed_retries = int(view.retries)
    return float(parsed_row_count) + parsed_ratio + float(parsed_retries)


@dataclass
class PendingStewardProfileService:
    """Moves pending steward profiles through their life cycle and keeps a journal of what it did."""

    store: PendingStewardProfileStore
    validator: PendingStewardProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingStewardProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingStewardProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_pending_steward_profile_service(
    store: PendingStewardProfileStore,
    clock: Clock,
) -> PendingStewardProfileService:
    return PendingStewardProfileService(
        store=store,
        validator=default_pending_steward_profile_validator(),
        clock=clock,
        journal=[],
    )


def pending_steward_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_steward_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-steward-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_steward_profile(score: float) -> str:
    """Names the band a pending steward profile score falls in."""
    if score < 18.2:
        return "ok"
    if score < 40.0:
        return "medium"
    if score < 98.4:
        return "high"
    return "elevated"


def merge_pending_steward_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
