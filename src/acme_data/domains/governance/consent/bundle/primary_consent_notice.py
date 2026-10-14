"""Primary consent notices: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class PrimaryConsentNoticeStatus(StrEnum):
    """Where a primary consent notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryConsentNotice:
    """A primary consent notice. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    threshold: float
    summary: str
    checksum: str
    status: PrimaryConsentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsentNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsentNoticeStatus) -> bool:
        match self.status:
            case PrimaryConsentNoticeStatus.PLANNED:
                match next_:
                    case PrimaryConsentNoticeStatus.COMPLETED:
                        return True
                return False
            case PrimaryConsentNoticeStatus.SCHEDULED:
                match next_:
                    case PrimaryConsentNoticeStatus.IN_PROGRESS | PrimaryConsentNoticeStatus.COMPLETED:
                        return True
                return False
            case PrimaryConsentNoticeStatus.IN_PROGRESS:
                match next_:
                    case PrimaryConsentNoticeStatus.COMPLETED | PrimaryConsentNoticeStatus.CANCELLED:
                        return True
                return False
            case PrimaryConsentNoticeStatus.COMPLETED:
                match next_:
                    case PrimaryConsentNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConsentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consent notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary consent notice'} {self.code}"

    def net_volume(self) -> float:
        return round(self.threshold + float(self.quantity), 2)

    def copy(self) -> PrimaryConsentNotice:
        return PrimaryConsentNotice(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            threshold=self.threshold,
            summary=self.summary,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_consent_notice(code: str, title: str) -> PrimaryConsentNotice:
    """Starts a primary consent notice in status planned."""
    return PrimaryConsentNotice(
        code=code,
        title=title,
        quantity=0,
        threshold=0.0,
        summary="",
        checksum="",
        status=PrimaryConsentNoticeStatus.PLANNED,
    )


class PrimaryConsentNoticeRule(Protocol):
    """A rule a primary consent notice must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsentNotice) -> list[str]: ...


@dataclass
class PrimaryConsentNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryConsentNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class PrimaryConsentNoticeRequiredCodeRule:
    message: str

    def check(self, item: PrimaryConsentNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsentNoticeRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryConsentNotice) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsentNoticeCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryConsentNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsentNoticeValidator:
    """Runs every rule of a primary consent notice."""

    rules: list[PrimaryConsentNoticeRule]

    def validate(self, item: PrimaryConsentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryConsentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consent_notice_validator() -> PrimaryConsentNoticeValidator:
    return PrimaryConsentNoticeValidator(
        rules=[PrimaryConsentNoticeAllowedCodeRule(allowed=[]), PrimaryConsentNoticeRequiredCodeRule(message="primary consent notice needs this field"), PrimaryConsentNoticeRequiredSummaryRule(message="primary consent notice needs a value"), PrimaryConsentNoticeCodeLengthRule(max_length=32)],
    )


class PrimaryConsentNoticeStore(Protocol):
    """Keeps primary consent notices by code."""

    def find(self, code: str) -> PrimaryConsentNotice | None: ...

    def save(self, item: PrimaryConsentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsentNotice]: ...


@dataclass
class MemoryPrimaryConsentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsentNotice]
    order: list[str]

    def find(self, code: str) -> PrimaryConsentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsentNotice) -> None:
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

    def list(self) -> list[PrimaryConsentNotice]:
        out: list[PrimaryConsentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consent_notice_store() -> PrimaryConsentNoticeStore:
    return MemoryPrimaryConsentNoticeStore(items={}, order=[])


@dataclass
class CachedPrimaryConsentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsentNoticeStore
    entries: dict[str, PrimaryConsentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsentNotice]:
        return self.inner.list()


def new_cached_primary_consent_notice_store(
    inner: MemoryPrimaryConsentNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsentNoticeStore:
    return CachedPrimaryConsentNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsentNoticeQuery:
    """Selects primary consent notices. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsentNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsentNotice]) -> list[PrimaryConsentNotice]:
        matched: list[PrimaryConsentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consent_notices(
    store: PrimaryConsentNoticeStore,
    query: PrimaryConsentNoticeQuery,
) -> list[PrimaryConsentNotice]:
    return query.apply(store.list())


@dataclass
class PrimaryConsentNoticeView:
    """How screens and exports show a primary consent notice."""

    code: str
    title: str
    quantity_text: str
    threshold: str
    summary: str
    checksum: str
    status_label: str


def to_primary_consent_notice_view(item: PrimaryConsentNotice) -> PrimaryConsentNoticeView:
    return PrimaryConsentNoticeView(
        code=truncate(item.code, 80),
        title=truncate(item.title, 80),
        quantity_text=str(item.quantity),
        threshold=format(item.threshold, ".2f"),
        summary=item.summary,
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_primary_consent_notice_views(items: list[PrimaryConsentNotice]) -> list[PrimaryConsentNoticeView]:
    views: list[PrimaryConsentNoticeView] = []
    for item in items:
        views.append(to_primary_consent_notice_view(item))
    return views


def sum_primary_consent_notice_view(view: PrimaryConsentNoticeView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_quantity) + parsed_threshold


@dataclass
class PrimaryConsentNoticeService:
    """Moves primary consent notices through their life cycle and keeps a journal of what it did."""

    store: PrimaryConsentNoticeStore
    validator: PrimaryConsentNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryConsentNoticeStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryConsentNoticeStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_primary_consent_notice_service(
    store: PrimaryConsentNoticeStore,
    clock: Clock,
) -> PrimaryConsentNoticeService:
    return PrimaryConsentNoticeService(
        store=store,
        validator=default_primary_consent_notice_validator(),
        clock=clock,
        journal=[],
    )


def primary_consent_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49350.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49350.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_consent_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
