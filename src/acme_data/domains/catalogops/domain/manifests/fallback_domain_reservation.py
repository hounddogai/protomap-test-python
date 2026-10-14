"""Fallback domain reservations: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackDomainReservationStatus(StrEnum):
    """Where a fallback domain reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackDomainReservation:
    """One fallback domain reservation, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    external_ref: str
    channel: str
    discount: float
    status: FallbackDomainReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDomainReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackDomainReservationStatus) -> bool:
        match self.status:
            case FallbackDomainReservationStatus.OPEN:
                return next_ == FallbackDomainReservationStatus.IN_REVIEW
            case FallbackDomainReservationStatus.IN_REVIEW:
                match next_:
                    case FallbackDomainReservationStatus.RESOLVED:
                        return True
                return False
            case FallbackDomainReservationStatus.RESOLVED:
                match next_:
                    case FallbackDomainReservationStatus.REOPENED | FallbackDomainReservationStatus.ARCHIVED:
                        return True
                return False
            case FallbackDomainReservationStatus.REOPENED:
                return next_ == FallbackDomainReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackDomainReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback domain reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.discount * self.amount, 2)

    def copy(self) -> FallbackDomainReservation:
        return FallbackDomainReservation(
            code=self.code,
            title=self.title,
            amount=self.amount,
            external_ref=self.external_ref,
            channel=self.channel,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_domain_reservation(code: str, title: str) -> FallbackDomainReservation:
    """Starts a fallback domain reservation in status open."""
    return FallbackDomainReservation(
        code=code,
        title=title,
        amount=0.0,
        external_ref="",
        channel="",
        discount=0.0,
        status=FallbackDomainReservationStatus.OPEN,
    )


class FallbackDomainReservationRule(Protocol):
    """A rule a fallback domain reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDomainReservation) -> list[str]: ...


@dataclass
class FallbackDomainReservationRequiredTitleRule:
    message: str

    def check(self, item: FallbackDomainReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDomainReservationAmountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDomainReservation) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class FallbackDomainReservationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackDomainReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackDomainReservationExternalRefLengthRule:
    max_length: int

    def check(self, item: FallbackDomainReservation) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainReservationRequiredCodeRule:
    message: str

    def check(self, item: FallbackDomainReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDomainReservationTitleLengthRule:
    max_length: int

    def check(self, item: FallbackDomainReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainReservationValidator:
    """Runs every rule of a fallback domain reservation."""

    rules: list[FallbackDomainReservationRule]

    def validate(self, item: FallbackDomainReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDomainReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDomainReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_domain_reservation_validator() -> FallbackDomainReservationValidator:
    return FallbackDomainReservationValidator(
        rules=[FallbackDomainReservationRequiredTitleRule(message="fallback domain reservation needs an entry"), FallbackDomainReservationAmountRangeRule(min=9.8, max=3731.1), FallbackDomainReservationCodePrefixRule(prefix="Q"), FallbackDomainReservationExternalRefLengthRule(max_length=3600), FallbackDomainReservationRequiredCodeRule(message="fallback domain reservation needs a value"), FallbackDomainReservationTitleLengthRule(max_length=64)],
    )


class FallbackDomainReservationStore(Protocol):
    """Keeps fallback domain reservations by code."""

    def find(self, code: str) -> FallbackDomainReservation | None: ...

    def save(self, item: FallbackDomainReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDomainReservation]: ...


@dataclass
class MemoryFallbackDomainReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDomainReservation]
    order: list[str]

    def find(self, code: str) -> FallbackDomainReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDomainReservation) -> None:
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

    def list(self) -> list[FallbackDomainReservation]:
        out: list[FallbackDomainReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_domain_reservation_store() -> FallbackDomainReservationStore:
    return MemoryFallbackDomainReservationStore(items={}, order=[])


@dataclass
class CachedFallbackDomainReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDomainReservationStore
    entries: dict[str, FallbackDomainReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDomainReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDomainReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDomainReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDomainReservation]:
        return self.inner.list()


def new_cached_fallback_domain_reservation_store(
    inner: MemoryFallbackDomainReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackDomainReservationStore:
    return CachedFallbackDomainReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDomainReservationQuery:
    """Selects fallback domain reservations. Empty fields match all."""

    channel: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDomainReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDomainReservation]) -> list[FallbackDomainReservation]:
        matched: list[FallbackDomainReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_domain_reservations(
    store: FallbackDomainReservationStore,
    query: FallbackDomainReservationQuery,
) -> list[FallbackDomainReservation]:
    return query.apply(store.list())


def probe_fallback_domain_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-domain-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_domain_reservation_code(code: str) -> str:
    """Puts a fallback domain reservation code in its canonical FDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDR-"):
        return clean
    return f"FDR-{clean.replace(' ', '-')}"


def fallback_domain_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
