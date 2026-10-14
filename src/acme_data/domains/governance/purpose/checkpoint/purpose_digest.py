"""Purpose digests: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PurposeDigestStatus(StrEnum):
    """Where a purpose digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PurposeDigest:
    """The record of a purpose digest and its current status."""

    code: str
    name: str
    score: float
    region: str
    contact_email: str
    visible: bool
    updated_at: int
    status: PurposeDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeDigestStatus) -> bool:
        match self.status:
            case PurposeDigestStatus.CREATED:
                return next_ == PurposeDigestStatus.PUBLISHED
            case PurposeDigestStatus.VALIDATED:
                return next_ == PurposeDigestStatus.PUBLISHED or next_ == PurposeDigestStatus.RETIRED
            case PurposeDigestStatus.PUBLISHED:
                return next_ == PurposeDigestStatus.RETIRED
        return False

    def move_to(self, next_: PurposeDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'purpose digest'} {self.code}"

    def net_volume(self) -> float:
        return round(self.score * float(self.updated_at), 2)

    def copy(self) -> PurposeDigest:
        return PurposeDigest(
            code=self.code,
            name=self.name,
            score=self.score,
            region=self.region,
            contact_email=self.contact_email,
            visible=self.visible,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_purpose_digest(code: str, name: str) -> PurposeDigest:
    """Starts a purpose digest in status created."""
    return PurposeDigest(
        code=code,
        name=name,
        score=0.0,
        region="",
        contact_email="",
        visible=False,
        updated_at=0,
        status=PurposeDigestStatus.CREATED,
    )


class PurposeDigestRule(Protocol):
    """A rule a purpose digest must pass. Check returns its problems, or none."""

    def check(self, item: PurposeDigest) -> list[str]: ...


@dataclass
class PurposeDigestContactEmailLengthRule:
    max_length: int

    def check(self, item: PurposeDigest) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeDigestVisibleGuardRule:
    limit: float

    def check(self, item: PurposeDigest) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class PurposeDigestRequiredCodeRule:
    message: str

    def check(self, item: PurposeDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeDigestRequiredContactEmailRule:
    message: str

    def check(self, item: PurposeDigest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeDigestRequiredNameRule:
    message: str

    def check(self, item: PurposeDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeDigestValidator:
    """Runs every rule of a purpose digest."""

    rules: list[PurposeDigestRule]

    def validate(self, item: PurposeDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_digest_validator() -> PurposeDigestValidator:
    return PurposeDigestValidator(
        rules=[PurposeDigestContactEmailLengthRule(max_length=32), PurposeDigestVisibleGuardRule(limit=8.7), PurposeDigestRequiredCodeRule(message="purpose digest needs a value"), PurposeDigestRequiredContactEmailRule(message="purpose digest needs an entry"), PurposeDigestRequiredNameRule(message="purpose digest needs an entry")],
    )


class PurposeDigestStore(Protocol):
    """Keeps purpose digests by code."""

    def find(self, code: str) -> PurposeDigest | None: ...

    def save(self, item: PurposeDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeDigest]: ...


@dataclass
class MemoryPurposeDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeDigest]
    order: list[str]

    def find(self, code: str) -> PurposeDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeDigest) -> None:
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

    def list(self) -> list[PurposeDigest]:
        out: list[PurposeDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_digest_store() -> PurposeDigestStore:
    return MemoryPurposeDigestStore(items={}, order=[])


@dataclass
class CachedPurposeDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeDigestStore
    entries: dict[str, PurposeDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeDigest]:
        return self.inner.list()


def new_cached_purpose_digest_store(inner: MemoryPurposeDigestStore, ttl: int, clock: Clock) -> PurposeDigestStore:
    return CachedPurposeDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeDigestQuery:
    """Selects purpose digests. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeDigest]) -> list[PurposeDigest]:
        matched: list[PurposeDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_digests(store: PurposeDigestStore, query: PurposeDigestQuery) -> list[PurposeDigest]:
    return query.apply(store.list())


@dataclass
class PurposeDigestView:
    """How screens and exports show a purpose digest."""

    code: str
    name: str
    score_text: str
    region: str
    contact_email: str
    visible: str
    updated_at: str
    status_label: str


def to_purpose_digest_view(item: PurposeDigest) -> PurposeDigestView:
    return PurposeDigestView(
        code=item.code,
        name=truncate(item.name, 80),
        score_text=format(item.score, ".2f"),
        region=item.region,
        contact_email=truncate(item.contact_email, 80),
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_digest_views(items: list[PurposeDigest]) -> list[PurposeDigestView]:
    views: list[PurposeDigestView] = []
    for item in items:
        views.append(to_purpose_digest_view(item))
    return views


def sum_purpose_digest_view(view: PurposeDigestView) -> float:
    parsed_score = float(view.score_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_score + float(parsed_updated_at)


def purpose_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40921.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40921.0:
            break
        spent += amount
        accepted += 1
    return accepted


def purpose_digest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def purpose_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_purpose_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
