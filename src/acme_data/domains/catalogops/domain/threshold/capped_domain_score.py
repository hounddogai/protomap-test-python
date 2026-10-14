"""Capped domain scores: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.quota.global_glossary_term_quota import (
    normalize_global_glossary_term_quota_code,
)
from acme_data.domains.catalogops.glossary_term.quota.glossary_term_reservation import GlossaryTermReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedDomainScoreStatus(StrEnum):
    """Where a capped domain score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedDomainScore:
    """A capped domain score. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    batch_size: int
    contact_email: str
    external_ref: str
    ratio: float
    currency: str
    status: CappedDomainScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDomainScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedDomainScoreStatus) -> bool:
        match self.status:
            case CappedDomainScoreStatus.IDLE:
                return next_ == CappedDomainScoreStatus.WARMING
            case CappedDomainScoreStatus.WARMING:
                match next_:
                    case CappedDomainScoreStatus.DRAINING | CappedDomainScoreStatus.STOPPED:
                        return True
                return False
            case CappedDomainScoreStatus.READY:
                return next_ == CappedDomainScoreStatus.DRAINING
            case CappedDomainScoreStatus.DRAINING:
                return next_ == CappedDomainScoreStatus.STOPPED
        return False

    def move_to(self, next_: CappedDomainScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped domain score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(float(self.batch_size) * float(self.expires_at), 2)

    def copy(self) -> CappedDomainScore:
        return CappedDomainScore(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            batch_size=self.batch_size,
            contact_email=self.contact_email,
            external_ref=self.external_ref,
            ratio=self.ratio,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_domain_score(code: str, label: str) -> CappedDomainScore:
    """Starts a capped domain score in status idle."""
    return CappedDomainScore(
        code=code,
        label=label,
        expires_at=0,
        batch_size=0,
        contact_email="",
        external_ref="",
        ratio=0.0,
        currency="",
        status=CappedDomainScoreStatus.IDLE,
    )


class CappedDomainScoreRule(Protocol):
    """A rule a capped domain score must pass. Check returns its problems, or none."""

    def check(self, item: CappedDomainScore) -> list[str]: ...


@dataclass
class CappedDomainScoreBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedDomainScore) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class CappedDomainScoreCodePrefixRule:
    prefix: str

    def check(self, item: CappedDomainScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedDomainScoreExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedDomainScore) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedDomainScoreLabelLengthRule:
    max_length: int

    def check(self, item: CappedDomainScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDomainScoreRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedDomainScore) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class CappedDomainScoreCodeLengthRule:
    max_length: int

    def check(self, item: CappedDomainScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDomainScoreValidator:
    """Runs every rule of a capped domain score."""

    rules: list[CappedDomainScoreRule]

    def validate(self, item: CappedDomainScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedDomainScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDomainScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_domain_score_validator() -> CappedDomainScoreValidator:
    return CappedDomainScoreValidator(
        rules=[CappedDomainScoreBatchSizeRangeRule(min=16, max=120), CappedDomainScoreCodePrefixRule(prefix="OPS"), CappedDomainScoreExpiresAtRangeRule(min=1000, max=3600), CappedDomainScoreLabelLengthRule(max_length=3600), CappedDomainScoreRatioRangeRule(min=5.6, max=2440.3), CappedDomainScoreCodeLengthRule(max_length=64)],
    )


class CappedDomainScoreStore(Protocol):
    """Keeps capped domain scores by code."""

    def find(self, code: str) -> CappedDomainScore | None: ...

    def save(self, item: CappedDomainScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDomainScore]: ...


@dataclass
class MemoryCappedDomainScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDomainScore]
    order: list[str]

    def find(self, code: str) -> CappedDomainScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDomainScore) -> None:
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

    def list(self) -> list[CappedDomainScore]:
        out: list[CappedDomainScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_domain_score_store() -> CappedDomainScoreStore:
    return MemoryCappedDomainScoreStore(items={}, order=[])


@dataclass
class CachedCappedDomainScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDomainScoreStore
    entries: dict[str, CappedDomainScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDomainScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDomainScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDomainScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDomainScore]:
        return self.inner.list()


def new_cached_capped_domain_score_store(
    inner: MemoryCappedDomainScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedDomainScoreStore:
    return CachedCappedDomainScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedDomainScoreQuery:
    """Selects capped domain scores. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDomainScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDomainScore]) -> list[CappedDomainScore]:
        matched: list[CappedDomainScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_domain_scores(
    store: CappedDomainScoreStore,
    query: CappedDomainScoreQuery,
) -> list[CappedDomainScore]:
    return query.apply(store.list())


@dataclass
class CappedDomainScoreView:
    """How screens and exports show a capped domain score."""

    code: str
    label: str
    expires_at: str
    batch_size: str
    contact_email: str
    external_ref: str
    ratio: str
    currency: str
    status_label: str


def to_capped_domain_score_view(item: CappedDomainScore) -> CappedDomainScoreView:
    return CappedDomainScoreView(
        code=item.code,
        label=truncate(item.label, 80),
        expires_at=str(item.expires_at),
        batch_size=str(item.batch_size),
        contact_email=truncate(item.contact_email, 80),
        external_ref=item.external_ref,
        ratio=format(item.ratio, ".2f"),
        currency=truncate(item.currency, 80),
        status_label=f"{item.status}".upper(),
    )


def to_capped_domain_score_views(items: list[CappedDomainScore]) -> list[CappedDomainScoreView]:
    views: list[CappedDomainScoreView] = []
    for item in items:
        views.append(to_capped_domain_score_view(item))
    return views


def sum_capped_domain_score_view(view: CappedDomainScoreView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_batch_size = int(view.batch_size)
    parsed_ratio = float(view.ratio)
    return float(parsed_expires_at) + float(parsed_batch_size) + parsed_ratio


def merge_capped_domain_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_domain_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_capped_domain_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-domain-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_domain_score_code(code: str) -> str:
    """Puts a capped domain score code in its canonical CDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDS-"):
        return clean
    return f"CDS-{clean.replace(' ', '-')}"


def summarize_glossary_term_reservations_for_score(items: list[GlossaryTermReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_capped_domain_scores_from_reservation(items: list[GlossaryTermReservation]) -> list[CappedDomainScore]:
    out: list[CappedDomainScore] = []
    for item in items:
        derived = new_capped_domain_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_capped_domain_score(item: CappedDomainScore) -> str:
    return normalize_global_glossary_term_quota_code(item.code)
