"""Pending domain reviews: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.tier.certification_policy import certification_policy_bucket
from acme_data.domains.catalogops.certification.tier.certification_tier import CertificationTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PendingDomainReviewStatus(StrEnum):
    """Where a pending domain review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingDomainReview:
    """The record of a pending domain review and its current status."""

    code: str
    title: str
    contact_email: str
    channel: str
    duration_minutes: int
    attributes: dict[str, str]
    timezone: str
    ratio: float
    batch_size: int
    status: PendingDomainReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingDomainReviewStatus) -> bool:
        match self.status:
            case PendingDomainReviewStatus.PROPOSED:
                return next_ == PendingDomainReviewStatus.REJECTED or next_ == PendingDomainReviewStatus.WITHDRAWN
            case PendingDomainReviewStatus.APPROVED:
                match next_:
                    case PendingDomainReviewStatus.WITHDRAWN:
                        return True
                return False
            case PendingDomainReviewStatus.REJECTED:
                return next_ == PendingDomainReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingDomainReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.batch_size) + self.ratio, 2)

    def copy(self) -> PendingDomainReview:
        return PendingDomainReview(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            channel=self.channel,
            duration_minutes=self.duration_minutes,
            attributes=self.attributes,
            timezone=self.timezone,
            ratio=self.ratio,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_domain_review(code: str, title: str) -> PendingDomainReview:
    """Starts a pending domain review in status proposed."""
    return PendingDomainReview(
        code=code,
        title=title,
        contact_email="",
        channel="",
        duration_minutes=0,
        attributes={},
        timezone="",
        ratio=0.0,
        batch_size=0,
        status=PendingDomainReviewStatus.PROPOSED,
    )


class PendingDomainReviewRule(Protocol):
    """A rule a pending domain review must pass. Check returns its problems, or none."""

    def check(self, item: PendingDomainReview) -> list[str]: ...


@dataclass
class PendingDomainReviewRequiredCodeRule:
    message: str

    def check(self, item: PendingDomainReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainReviewContactEmailLengthRule:
    max_length: int

    def check(self, item: PendingDomainReview) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDomainReviewBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingDomainReview) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDomainReviewRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingDomainReview) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDomainReviewValidator:
    """Runs every rule of a pending domain review."""

    rules: list[PendingDomainReviewRule]

    def validate(self, item: PendingDomainReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDomainReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDomainReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_domain_review_validator() -> PendingDomainReviewValidator:
    return PendingDomainReviewValidator(
        rules=[PendingDomainReviewRequiredCodeRule(message="pending domain review needs a value"), PendingDomainReviewContactEmailLengthRule(max_length=16), PendingDomainReviewBatchSizeRangeRule(min=64, max=1000), PendingDomainReviewRatioRangeRule(min=9.9, max=3114.5)],
    )


class PendingDomainReviewStore(Protocol):
    """Keeps pending domain reviews by code."""

    def find(self, code: str) -> PendingDomainReview | None: ...

    def save(self, item: PendingDomainReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDomainReview]: ...


@dataclass
class MemoryPendingDomainReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDomainReview]
    order: list[str]

    def find(self, code: str) -> PendingDomainReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDomainReview) -> None:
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

    def list(self) -> list[PendingDomainReview]:
        out: list[PendingDomainReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_domain_review_store() -> PendingDomainReviewStore:
    return MemoryPendingDomainReviewStore(items={}, order=[])


@dataclass
class CachedPendingDomainReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDomainReviewStore
    entries: dict[str, PendingDomainReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDomainReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDomainReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDomainReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDomainReview]:
        return self.inner.list()


def new_cached_pending_domain_review_store(
    inner: MemoryPendingDomainReviewStore,
    ttl: int,
    clock: Clock,
) -> PendingDomainReviewStore:
    return CachedPendingDomainReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDomainReviewQuery:
    """Selects pending domain reviews. Empty fields match all."""

    channel: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDomainReview) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDomainReview]) -> list[PendingDomainReview]:
        matched: list[PendingDomainReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_domain_reviews(
    store: PendingDomainReviewStore,
    query: PendingDomainReviewQuery,
) -> list[PendingDomainReview]:
    return query.apply(store.list())


@dataclass
class PendingDomainReviewView:
    """How screens and exports show a pending domain review."""

    code: str
    title: str
    contact_email: str
    channel: str
    duration_minutes_text: str
    timezone: str
    ratio_text: str
    batch_size_text: str
    status_label: str


def to_pending_domain_review_view(item: PendingDomainReview) -> PendingDomainReviewView:
    return PendingDomainReviewView(
        code=item.code,
        title=item.title,
        contact_email=truncate(item.contact_email, 120),
        channel=truncate(item.channel, 64),
        duration_minutes_text=str(item.duration_minutes),
        timezone=item.timezone,
        ratio_text=format(item.ratio, ".2f"),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_pending_domain_review_views(items: list[PendingDomainReview]) -> list[PendingDomainReviewView]:
    views: list[PendingDomainReviewView] = []
    for item in items:
        views.append(to_pending_domain_review_view(item))
    return views


def sum_pending_domain_review_view(view: PendingDomainReviewView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_ratio = float(view.ratio_text)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_duration_minutes) + parsed_ratio + float(parsed_batch_size)


@dataclass
class PendingDomainReviewCoordinator:
    """Moves pending domain reviews through their life cycle and keeps a journal of what it did."""

    store: PendingDomainReviewStore
    validator: PendingDomainReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending domain review {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingDomainReviewStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending domain review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingDomainReviewStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_pending_domain_review_coordinator(
    store: PendingDomainReviewStore,
    clock: Clock,
) -> PendingDomainReviewCoordinator:
    return PendingDomainReviewCoordinator(
        store=store,
        validator=default_pending_domain_review_validator(),
        clock=clock,
        journal=[],
    )


def classify_pending_domain_review(score: float) -> str:
    """Names the band a pending domain review score falls in."""
    if score < 77.6:
        return "critical"
    if score < 96.0:
        return "low"
    return "minimal"


def pending_domain_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_certification_tiers_for_review(items: list[CertificationTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_pending_domain_reviews_from_tier(items: list[CertificationTier]) -> list[PendingDomainReview]:
    out: list[PendingDomainReview] = []
    for item in items:
        derived = new_pending_domain_review(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_pending_domain_review(item: PendingDomainReview) -> str:
    return certification_policy_bucket(item.adjusted_value())
