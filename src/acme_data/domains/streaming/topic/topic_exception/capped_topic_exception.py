"""Capped topic exceptions: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.reservation.pending_dead_letter_audit import (
    PendingDeadLetterAudit,
    pending_dead_letter_audit_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedTopicExceptionStatus(StrEnum):
    """Where a capped topic exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedTopicException:
    """A capped topic exception as the topic team keeps it."""

    code: str
    name: str
    margin: float
    timezone: str
    phone: str
    amount: float
    weight: float
    status: CappedTopicExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTopicExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedTopicExceptionStatus) -> bool:
        match self.status:
            case CappedTopicExceptionStatus.DRAFT:
                match next_:
                    case CappedTopicExceptionStatus.ACTIVE:
                        return True
                return False
            case CappedTopicExceptionStatus.PENDING:
                return next_ == CappedTopicExceptionStatus.ACTIVE or next_ == CappedTopicExceptionStatus.CLOSED
            case CappedTopicExceptionStatus.ACTIVE:
                match next_:
                    case CappedTopicExceptionStatus.CLOSED:
                        return True
                return False
            case CappedTopicExceptionStatus.SUSPENDED:
                return next_ == CappedTopicExceptionStatus.CLOSED
        return False

    def move_to(self, next_: CappedTopicExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped topic exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.weight + self.margin, 2)

    def copy(self) -> CappedTopicException:
        return CappedTopicException(
            code=self.code,
            name=self.name,
            margin=self.margin,
            timezone=self.timezone,
            phone=self.phone,
            amount=self.amount,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_topic_exception(code: str, name: str) -> CappedTopicException:
    """Starts a capped topic exception in status draft."""
    return CappedTopicException(
        code=code,
        name=name,
        margin=0.0,
        timezone="",
        phone="",
        amount=0.0,
        weight=0.0,
        status=CappedTopicExceptionStatus.DRAFT,
    )


class CappedTopicExceptionRule(Protocol):
    """A rule a capped topic exception must pass. Check returns its problems, or none."""

    def check(self, item: CappedTopicException) -> list[str]: ...


@dataclass
class CappedTopicExceptionMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedTopicException) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedTopicExceptionAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: CappedTopicException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is blocked"]
        return []


@dataclass
class CappedTopicExceptionPhoneLengthRule:
    max_length: int

    def check(self, item: CappedTopicException) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTopicExceptionWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedTopicException) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class CappedTopicExceptionCodePrefixRule:
    prefix: str

    def check(self, item: CappedTopicException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedTopicExceptionAmountRangeRule:
    min: float
    max: float

    def check(self, item: CappedTopicException) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedTopicExceptionValidator:
    """Runs every rule of a capped topic exception."""

    rules: list[CappedTopicExceptionRule]

    def validate(self, item: CappedTopicException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTopicException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTopicException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_topic_exception_validator() -> CappedTopicExceptionValidator:
    return CappedTopicExceptionValidator(
        rules=[CappedTopicExceptionMarginRangeRule(min=1.5, max=2846.8), CappedTopicExceptionAllowedTimezoneRule(allowed=["weighted", "rolling", "legacy"]), CappedTopicExceptionPhoneLengthRule(max_length=80), CappedTopicExceptionWeightRangeRule(min=6.7, max=2889.3), CappedTopicExceptionCodePrefixRule(prefix="X"), CappedTopicExceptionAmountRangeRule(min=3.3, max=2206.3)],
    )


class CappedTopicExceptionStore(Protocol):
    """Keeps capped topic exceptions by code."""

    def find(self, code: str) -> CappedTopicException | None: ...

    def save(self, item: CappedTopicException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTopicException]: ...


@dataclass
class MemoryCappedTopicExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTopicException]
    order: list[str]

    def find(self, code: str) -> CappedTopicException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTopicException) -> None:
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

    def list(self) -> list[CappedTopicException]:
        out: list[CappedTopicException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_topic_exception_store() -> CappedTopicExceptionStore:
    return MemoryCappedTopicExceptionStore(items={}, order=[])


@dataclass
class CachedCappedTopicExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTopicExceptionStore
    entries: dict[str, CappedTopicException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTopicException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTopicException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTopicException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTopicException]:
        return self.inner.list()


def new_cached_capped_topic_exception_store(
    inner: MemoryCappedTopicExceptionStore,
    ttl: int,
    clock: Clock,
) -> CappedTopicExceptionStore:
    return CachedCappedTopicExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedTopicExceptionQuery:
    """Selects capped topic exceptions. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTopicException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTopicException]) -> list[CappedTopicException]:
        matched: list[CappedTopicException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_topic_exceptions(
    store: CappedTopicExceptionStore,
    query: CappedTopicExceptionQuery,
) -> list[CappedTopicException]:
    return query.apply(store.list())


@dataclass
class CappedTopicExceptionView:
    """How screens and exports show a capped topic exception."""

    code: str
    name_text: str
    margin: str
    timezone_text: str
    phone: str
    amount: str
    weight: str
    status_label: str


def to_capped_topic_exception_view(item: CappedTopicException) -> CappedTopicExceptionView:
    return CappedTopicExceptionView(
        code=truncate(item.code, 40),
        name_text=item.name,
        margin=format(item.margin, ".2f"),
        timezone_text=truncate(item.timezone, 80),
        phone=item.phone,
        amount=format(item.amount, ".2f"),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_topic_exception_views(items: list[CappedTopicException]) -> list[CappedTopicExceptionView]:
    views: list[CappedTopicExceptionView] = []
    for item in items:
        views.append(to_capped_topic_exception_view(item))
    return views


def sum_capped_topic_exception_view(view: CappedTopicExceptionView) -> float:
    parsed_margin = float(view.margin)
    parsed_amount = float(view.amount)
    parsed_weight = float(view.weight)
    return parsed_margin + parsed_amount + parsed_weight


@dataclass
class CappedTopicExceptionReport:
    """Totals of capped topic exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_capped_topic_exception_report(
    title: str,
    items: list[CappedTopicException],
    clock: Clock,
) -> CappedTopicExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedTopicExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedTopicExceptionService:
    """Moves capped topic exceptions through their life cycle and keeps a journal of what it did."""

    store: CappedTopicExceptionStore
    validator: CappedTopicExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped topic exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedTopicExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped topic exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedTopicExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_capped_topic_exception_service(
    store: CappedTopicExceptionStore,
    clock: Clock,
) -> CappedTopicExceptionService:
    return CappedTopicExceptionService(
        store=store,
        validator=default_capped_topic_exception_validator(),
        clock=clock,
        journal=[],
    )


def capped_topic_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_capped_topic_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_dead_letter_audits_for_exception(items: list[PendingDeadLetterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_capped_topic_exceptions_from_audit(items: list[PendingDeadLetterAudit]) -> list[CappedTopicException]:
    out: list[CappedTopicException] = []
    for item in items:
        derived = new_capped_topic_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_capped_topic_exception(item: CappedTopicException) -> float:
    return pending_dead_letter_audit_weight(3, True)
