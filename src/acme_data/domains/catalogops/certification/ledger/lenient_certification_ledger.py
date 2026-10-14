"""Lenient certification ledgers: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LenientCertificationLedgerStatus(StrEnum):
    """Where a lenient certification ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCertificationLedger:
    """A lenient certification ledger. Its code is unique within a tenant."""

    code: str
    label: str
    tags: list[str]
    grace_days: int
    attempts: int
    job_id: str
    notes: str
    limit: int
    segment: str
    watermark: int
    source: str
    status: LenientCertificationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCertificationLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCertificationLedgerStatus) -> bool:
        match self.status:
            case LenientCertificationLedgerStatus.CREATED:
                return next_ == LenientCertificationLedgerStatus.VALIDATED
            case LenientCertificationLedgerStatus.VALIDATED:
                return next_ == LenientCertificationLedgerStatus.PUBLISHED or next_ == LenientCertificationLedgerStatus.RETIRED
            case LenientCertificationLedgerStatus.PUBLISHED:
                match next_:
                    case LenientCertificationLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientCertificationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient certification ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.grace_days) + float(self.limit), 2)

    def copy(self) -> LenientCertificationLedger:
        return LenientCertificationLedger(
            code=self.code,
            label=self.label,
            tags=self.tags,
            grace_days=self.grace_days,
            attempts=self.attempts,
            job_id=self.job_id,
            notes=self.notes,
            limit=self.limit,
            segment=self.segment,
            watermark=self.watermark,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_certification_ledger(code: str, label: str) -> LenientCertificationLedger:
    """Starts a lenient certification ledger in status created."""
    return LenientCertificationLedger(
        code=code,
        label=label,
        tags=[],
        grace_days=0,
        attempts=0,
        job_id="",
        notes="",
        limit=0,
        segment="",
        watermark=0,
        source="",
        status=LenientCertificationLedgerStatus.CREATED,
    )


class LenientCertificationLedgerRule(Protocol):
    """A rule a lenient certification ledger must pass. Check returns its problems, or none."""

    def check(self, item: LenientCertificationLedger) -> list[str]: ...


@dataclass
class LenientCertificationLedgerAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LenientCertificationLedger) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCertificationLedgerCodePrefixRule:
    prefix: str

    def check(self, item: LenientCertificationLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCertificationLedgerRequiredJobIdRule:
    message: str

    def check(self, item: LenientCertificationLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationLedgerRequiredLabelRule:
    message: str

    def check(self, item: LenientCertificationLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationLedgerValidator:
    """Runs every rule of a lenient certification ledger."""

    rules: list[LenientCertificationLedgerRule]

    def validate(self, item: LenientCertificationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCertificationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCertificationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_certification_ledger_validator() -> LenientCertificationLedgerValidator:
    return LenientCertificationLedgerValidator(
        rules=[LenientCertificationLedgerAttemptsRangeRule(min=64, max=1000), LenientCertificationLedgerCodePrefixRule(prefix="REF"), LenientCertificationLedgerRequiredJobIdRule(message="lenient certification ledger needs an entry"), LenientCertificationLedgerRequiredLabelRule(message="lenient certification ledger needs a value")],
    )


class LenientCertificationLedgerStore(Protocol):
    """Keeps lenient certification ledgers by code."""

    def find(self, code: str) -> LenientCertificationLedger | None: ...

    def save(self, item: LenientCertificationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCertificationLedger]: ...


@dataclass
class MemoryLenientCertificationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCertificationLedger]
    order: list[str]

    def find(self, code: str) -> LenientCertificationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCertificationLedger) -> None:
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

    def list(self) -> list[LenientCertificationLedger]:
        out: list[LenientCertificationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_certification_ledger_store() -> LenientCertificationLedgerStore:
    return MemoryLenientCertificationLedgerStore(items={}, order=[])


@dataclass
class CachedLenientCertificationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCertificationLedgerStore
    entries: dict[str, LenientCertificationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCertificationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCertificationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCertificationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCertificationLedger]:
        return self.inner.list()


def new_cached_lenient_certification_ledger_store(
    inner: MemoryLenientCertificationLedgerStore,
    ttl: int,
    clock: Clock,
) -> LenientCertificationLedgerStore:
    return CachedLenientCertificationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCertificationLedgerQuery:
    """Selects lenient certification ledgers. Empty fields match all."""

    segment: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCertificationLedger) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCertificationLedger]) -> list[LenientCertificationLedger]:
        matched: list[LenientCertificationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_certification_ledgers(
    store: LenientCertificationLedgerStore,
    query: LenientCertificationLedgerQuery,
) -> list[LenientCertificationLedger]:
    return query.apply(store.list())


@dataclass
class LenientCertificationLedgerView:
    """How screens and exports show a lenient certification ledger."""

    code: str
    label: str
    grace_days: str
    attempts: str
    job_id: str
    notes_text: str
    limit: str
    segment_text: str
    watermark: str
    source: str
    status_label: str


def to_lenient_certification_ledger_view(item: LenientCertificationLedger) -> LenientCertificationLedgerView:
    return LenientCertificationLedgerView(
        code=item.code,
        label=item.label,
        grace_days=str(item.grace_days),
        attempts=str(item.attempts),
        job_id=item.job_id,
        notes_text=item.notes,
        limit=str(item.limit),
        segment_text=item.segment,
        watermark=str(item.watermark),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_certification_ledger_views(
    items: list[LenientCertificationLedger],
) -> list[LenientCertificationLedgerView]:
    views: list[LenientCertificationLedgerView] = []
    for item in items:
        views.append(to_lenient_certification_ledger_view(item))
    return views


def sum_lenient_certification_ledger_view(view: LenientCertificationLedgerView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_attempts = int(view.attempts)
    parsed_limit = int(view.limit)
    return float(parsed_grace_days) + float(parsed_attempts) + float(parsed_limit)


def merge_lenient_certification_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_certification_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
