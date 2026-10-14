"""Variant reservations: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class VariantReservationStatus(StrEnum):
    """Where a variant reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantReservation:
    """The record of a variant reservation and its current status."""

    code: str
    title: str
    column: str
    bytes_scanned: int
    label: str
    limit: int
    starts_at: int
    status: VariantReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantReservationStatus) -> bool:
        match self.status:
            case VariantReservationStatus.REQUESTED:
                match next_:
                    case VariantReservationStatus.GRANTED:
                        return True
                return False
            case VariantReservationStatus.GRANTED:
                return next_ == VariantReservationStatus.REVOKED or next_ == VariantReservationStatus.EXPIRED
            case VariantReservationStatus.REVOKED:
                return next_ == VariantReservationStatus.EXPIRED
        return False

    def move_to(self, next_: VariantReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'variant reservation'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.bytes_scanned) - float(self.starts_at), 2)

    def copy(self) -> VariantReservation:
        return VariantReservation(
            code=self.code,
            title=self.title,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            label=self.label,
            limit=self.limit,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_variant_reservation(code: str, title: str) -> VariantReservation:
    """Starts a variant reservation in status requested."""
    return VariantReservation(
        code=code,
        title=title,
        column="",
        bytes_scanned=0,
        label="",
        limit=0,
        starts_at=0,
        status=VariantReservationStatus.REQUESTED,
    )


class VariantReservationRule(Protocol):
    """A rule a variant reservation must pass. Check returns its problems, or none."""

    def check(self, item: VariantReservation) -> list[str]: ...


@dataclass
class VariantReservationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: VariantReservation) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class VariantReservationRequiredTitleRule:
    message: str

    def check(self, item: VariantReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantReservationColumnLengthRule:
    max_length: int

    def check(self, item: VariantReservation) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantReservationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: VariantReservation) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantReservationCodePrefixRule:
    prefix: str

    def check(self, item: VariantReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantReservationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: VariantReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class VariantReservationValidator:
    """Runs every rule of a variant reservation."""

    rules: list[VariantReservationRule]

    def validate(self, item: VariantReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_reservation_validator() -> VariantReservationValidator:
    return VariantReservationValidator(
        rules=[VariantReservationBytesScannedRangeRule(min=1000, max=3600), VariantReservationRequiredTitleRule(message="variant reservation needs this field"), VariantReservationColumnLengthRule(max_length=1000), VariantReservationStartsAtRangeRule(min=80, max=3600), VariantReservationCodePrefixRule(prefix="REF"), VariantReservationAllowedTitleRule(allowed=["global", "batched", "lenient"])],
    )


class VariantReservationStore(Protocol):
    """Keeps variant reservations by code."""

    def find(self, code: str) -> VariantReservation | None: ...

    def save(self, item: VariantReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantReservation]: ...


@dataclass
class MemoryVariantReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantReservation]
    order: list[str]

    def find(self, code: str) -> VariantReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantReservation) -> None:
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

    def list(self) -> list[VariantReservation]:
        out: list[VariantReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_reservation_store() -> VariantReservationStore:
    return MemoryVariantReservationStore(items={}, order=[])


@dataclass
class CachedVariantReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantReservationStore
    entries: dict[str, VariantReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantReservation]:
        return self.inner.list()


def new_cached_variant_reservation_store(
    inner: MemoryVariantReservationStore,
    ttl: int,
    clock: Clock,
) -> VariantReservationStore:
    return CachedVariantReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class VariantReservationQuery:
    """Selects variant reservations. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantReservation]) -> list[VariantReservation]:
        matched: list[VariantReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_reservations(
    store: VariantReservationStore,
    query: VariantReservationQuery,
) -> list[VariantReservation]:
    return query.apply(store.list())


@dataclass
class VariantReservationView:
    """How screens and exports show a variant reservation."""

    code: str
    title: str
    column: str
    bytes_scanned: str
    label_text: str
    limit_text: str
    starts_at: str
    status_label: str


def to_variant_reservation_view(item: VariantReservation) -> VariantReservationView:
    return VariantReservationView(
        code=item.code,
        title=truncate(item.title, 40),
        column=item.column,
        bytes_scanned=str(item.bytes_scanned),
        label_text=item.label,
        limit_text=str(item.limit),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_variant_reservation_views(items: list[VariantReservation]) -> list[VariantReservationView]:
    views: list[VariantReservationView] = []
    for item in items:
        views.append(to_variant_reservation_view(item))
    return views


def sum_variant_reservation_view(view: VariantReservationView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_limit = int(view.limit_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_bytes_scanned) + float(parsed_limit) + float(parsed_starts_at)


def classify_variant_reservation(score: float) -> str:
    """Names the band a variant reservation score falls in."""
    if score < 1.8:
        return "elevated"
    if score < 7.4:
        return "medium"
    return "low"


def normalize_variant_reservation_code(code: str) -> str:
    """Puts a variant reservation code in its canonical VR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VR-"):
        return clean
    return f"VR-{clean.replace(' ', '-')}"


def merge_variant_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
