"""Expectation groups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ExpectationGroupStatus(StrEnum):
    """Where a expectation group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationGroup:
    """A expectation group. Its code is unique within a tenant."""

    code: str
    title: str
    row_count: int
    checksum: str
    created_at: int
    summary: str
    country: str
    quantity: int
    discount: float
    source: str
    status: ExpectationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationGroupStatus) -> bool:
        match self.status:
            case ExpectationGroupStatus.PROPOSED:
                match next_:
                    case ExpectationGroupStatus.APPROVED | ExpectationGroupStatus.WITHDRAWN:
                        return True
                return False
            case ExpectationGroupStatus.APPROVED:
                match next_:
                    case ExpectationGroupStatus.REJECTED | ExpectationGroupStatus.WITHDRAWN:
                        return True
                return False
            case ExpectationGroupStatus.REJECTED:
                return next_ == ExpectationGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExpectationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'expectation group'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.row_count) * float(self.created_at), 2)

    def copy(self) -> ExpectationGroup:
        return ExpectationGroup(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            checksum=self.checksum,
            created_at=self.created_at,
            summary=self.summary,
            country=self.country,
            quantity=self.quantity,
            discount=self.discount,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_expectation_group(code: str, title: str) -> ExpectationGroup:
    """Starts a expectation group in status proposed."""
    return ExpectationGroup(
        code=code,
        title=title,
        row_count=0,
        checksum="",
        created_at=0,
        summary="",
        country="",
        quantity=0,
        discount=0.0,
        source="",
        status=ExpectationGroupStatus.PROPOSED,
    )


class ExpectationGroupRule(Protocol):
    """A rule a expectation group must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationGroup) -> list[str]: ...


@dataclass
class ExpectationGroupRequiredTitleRule:
    message: str

    def check(self, item: ExpectationGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationGroupSummaryLengthRule:
    max_length: int

    def check(self, item: ExpectationGroup) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationGroupTitleLengthRule:
    max_length: int

    def check(self, item: ExpectationGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationGroupCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationGroupValidator:
    """Runs every rule of a expectation group."""

    rules: list[ExpectationGroupRule]

    def validate(self, item: ExpectationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_group_validator() -> ExpectationGroupValidator:
    return ExpectationGroupValidator(
        rules=[ExpectationGroupRequiredTitleRule(message="expectation group needs this field"), ExpectationGroupSummaryLengthRule(max_length=32), ExpectationGroupTitleLengthRule(max_length=120), ExpectationGroupCodeLengthRule(max_length=32)],
    )


class ExpectationGroupStore(Protocol):
    """Keeps expectation groups by code."""

    def find(self, code: str) -> ExpectationGroup | None: ...

    def save(self, item: ExpectationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationGroup]: ...


@dataclass
class MemoryExpectationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationGroup]
    order: list[str]

    def find(self, code: str) -> ExpectationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationGroup) -> None:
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

    def list(self) -> list[ExpectationGroup]:
        out: list[ExpectationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_group_store() -> ExpectationGroupStore:
    return MemoryExpectationGroupStore(items={}, order=[])


@dataclass
class CachedExpectationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationGroupStore
    entries: dict[str, ExpectationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationGroup]:
        return self.inner.list()


def new_cached_expectation_group_store(
    inner: MemoryExpectationGroupStore,
    ttl: int,
    clock: Clock,
) -> ExpectationGroupStore:
    return CachedExpectationGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationGroupQuery:
    """Selects expectation groups. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationGroup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationGroup]) -> list[ExpectationGroup]:
        matched: list[ExpectationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_groups(store: ExpectationGroupStore, query: ExpectationGroupQuery) -> list[ExpectationGroup]:
    return query.apply(store.list())


@dataclass
class ExpectationGroupView:
    """How screens and exports show a expectation group."""

    code: str
    title: str
    row_count_text: str
    checksum: str
    created_at: str
    summary: str
    country: str
    quantity: str
    discount: str
    source_text: str
    status_label: str


def to_expectation_group_view(item: ExpectationGroup) -> ExpectationGroupView:
    return ExpectationGroupView(
        code=truncate(item.code, 64),
        title=item.title,
        row_count_text=str(item.row_count),
        checksum=item.checksum,
        created_at=str(item.created_at),
        summary=item.summary,
        country=item.country,
        quantity=str(item.quantity),
        discount=format(item.discount, ".2f"),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_expectation_group_views(items: list[ExpectationGroup]) -> list[ExpectationGroupView]:
    views: list[ExpectationGroupView] = []
    for item in items:
        views.append(to_expectation_group_view(item))
    return views


def sum_expectation_group_view(view: ExpectationGroupView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_created_at = int(view.created_at)
    parsed_quantity = int(view.quantity)
    return float(parsed_row_count) + float(parsed_created_at) + float(parsed_quantity)


@dataclass
class ExpectationGroupService:
    """Moves expectation groups through their life cycle and keeps a journal of what it did."""

    store: ExpectationGroupStore
    validator: ExpectationGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationGroupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_expectation_group_service(store: ExpectationGroupStore, clock: Clock) -> ExpectationGroupService:
    return ExpectationGroupService(
        store=store,
        validator=default_expectation_group_validator(),
        clock=clock,
        journal=[],
    )


def expectation_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44639.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44639.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_expectation_group_code(code: str) -> str:
    """Puts a expectation group code in its canonical EG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EG-"):
        return clean
    return f"EG-{clean.replace(' ', '-')}"


def classify_expectation_group(score: float) -> str:
    """Names the band a expectation group score falls in."""
    if score < 32.2:
        return "watch"
    if score < 98.7:
        return "low"
    return "ok"


def expectation_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
