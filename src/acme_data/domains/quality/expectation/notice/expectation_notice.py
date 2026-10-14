"""Expectation notices: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.review.capped_expectation_review import (
    normalize_capped_expectation_review_code,
)
from acme_data.domains.quality.expectation.review.tiered_expectation_window import TieredExpectationWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ExpectationNoticeStatus(StrEnum):
    """Where a expectation notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExpectationNotice:
    """A expectation notice as the expectation team keeps it."""

    code: str
    name: str
    timezone: str
    threshold: float
    attempts: int
    source: str
    phone: str
    priority: int
    title: str
    quantity: int
    status: ExpectationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExpectationNoticeStatus) -> bool:
        match self.status:
            case ExpectationNoticeStatus.NEW:
                return next_ == ExpectationNoticeStatus.RUNNING or next_ == ExpectationNoticeStatus.DONE
            case ExpectationNoticeStatus.QUEUED:
                return next_ == ExpectationNoticeStatus.FAILED
            case ExpectationNoticeStatus.RUNNING:
                return next_ == ExpectationNoticeStatus.DONE or next_ == ExpectationNoticeStatus.FAILED
            case ExpectationNoticeStatus.DONE:
                return next_ == ExpectationNoticeStatus.FAILED
        return False

    def move_to(self, next_: ExpectationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation notice'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.priority) * self.threshold, 2)

    def copy(self) -> ExpectationNotice:
        return ExpectationNotice(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            threshold=self.threshold,
            attempts=self.attempts,
            source=self.source,
            phone=self.phone,
            priority=self.priority,
            title=self.title,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_expectation_notice(code: str, name: str) -> ExpectationNotice:
    """Starts a expectation notice in status new."""
    return ExpectationNotice(
        code=code,
        name=name,
        timezone="",
        threshold=0.0,
        attempts=0,
        source="",
        phone="",
        priority=0,
        title="",
        quantity=0,
        status=ExpectationNoticeStatus.NEW,
    )


class ExpectationNoticeRule(Protocol):
    """A rule a expectation notice must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationNotice) -> list[str]: ...


@dataclass
class ExpectationNoticeRequiredSourceRule:
    message: str

    def check(self, item: ExpectationNotice) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationNoticeQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationNotice) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationNoticeAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationNotice) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationNoticePriorityRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationNotice) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ExpectationNoticeRequiredNameRule:
    message: str

    def check(self, item: ExpectationNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationNoticeValidator:
    """Runs every rule of a expectation notice."""

    rules: list[ExpectationNoticeRule]

    def validate(self, item: ExpectationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_notice_validator() -> ExpectationNoticeValidator:
    return ExpectationNoticeValidator(
        rules=[ExpectationNoticeRequiredSourceRule(message="expectation notice needs this field"), ExpectationNoticeQuantityRangeRule(min=32, max=80), ExpectationNoticeAttemptsRangeRule(min=32, max=120), ExpectationNoticePriorityRangeRule(min=16, max=255), ExpectationNoticeRequiredNameRule(message="expectation notice needs an entry")],
    )


class ExpectationNoticeStore(Protocol):
    """Keeps expectation notices by code."""

    def find(self, code: str) -> ExpectationNotice | None: ...

    def save(self, item: ExpectationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationNotice]: ...


@dataclass
class MemoryExpectationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationNotice]
    order: list[str]

    def find(self, code: str) -> ExpectationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationNotice) -> None:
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

    def list(self) -> list[ExpectationNotice]:
        out: list[ExpectationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_notice_store() -> ExpectationNoticeStore:
    return MemoryExpectationNoticeStore(items={}, order=[])


@dataclass
class CachedExpectationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationNoticeStore
    entries: dict[str, ExpectationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationNotice]:
        return self.inner.list()


def new_cached_expectation_notice_store(
    inner: MemoryExpectationNoticeStore,
    ttl: int,
    clock: Clock,
) -> ExpectationNoticeStore:
    return CachedExpectationNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationNoticeQuery:
    """Selects expectation notices. Empty fields match all."""

    source: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationNotice) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationNotice]) -> list[ExpectationNotice]:
        matched: list[ExpectationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_notices(
    store: ExpectationNoticeStore,
    query: ExpectationNoticeQuery,
) -> list[ExpectationNotice]:
    return query.apply(store.list())


@dataclass
class ExpectationNoticeView:
    """How screens and exports show a expectation notice."""

    code: str
    name: str
    timezone_text: str
    threshold: str
    attempts: str
    source_text: str
    phone: str
    priority: str
    title_text: str
    quantity: str
    status_label: str


def to_expectation_notice_view(item: ExpectationNotice) -> ExpectationNoticeView:
    return ExpectationNoticeView(
        code=item.code,
        name=item.name,
        timezone_text=item.timezone,
        threshold=format(item.threshold, ".2f"),
        attempts=str(item.attempts),
        source_text=truncate(item.source, 120),
        phone=truncate(item.phone, 120),
        priority=str(item.priority),
        title_text=item.title,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_notice_views(items: list[ExpectationNotice]) -> list[ExpectationNoticeView]:
    views: list[ExpectationNoticeView] = []
    for item in items:
        views.append(to_expectation_notice_view(item))
    return views


def sum_expectation_notice_view(view: ExpectationNoticeView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_attempts = int(view.attempts)
    parsed_priority = int(view.priority)
    return parsed_threshold + float(parsed_attempts) + float(parsed_priority)


@dataclass
class ExpectationNoticeCoordinator:
    """Moves expectation notices through their life cycle and keeps a journal of what it did."""

    store: ExpectationNoticeStore
    validator: ExpectationNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_expectation_notice_coordinator(store: ExpectationNoticeStore, clock: Clock) -> ExpectationNoticeCoordinator:
    return ExpectationNoticeCoordinator(
        store=store,
        validator=default_expectation_notice_validator(),
        clock=clock,
        journal=[],
    )


def classify_expectation_notice(score: float) -> str:
    """Names the band a expectation notice score falls in."""
    if score < 2.4:
        return "ok"
    if score < 6.9:
        return "low"
    if score < 30.9:
        return "elevated"
    return "medium"


def expectation_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_expectation_windows_for_notice(items: list[TieredExpectationWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_expectation_notices_from_window(items: list[TieredExpectationWindow]) -> list[ExpectationNotice]:
    out: list[ExpectationNotice] = []
    for item in items:
        derived = new_expectation_notice(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_expectation_notice_extra(item: ExpectationNotice) -> str:
    return normalize_capped_expectation_review_code(item.code)
