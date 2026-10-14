"""Batched purpose notices: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedPurposeNoticeStatus(StrEnum):
    """Where a batched purpose notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedPurposeNotice:
    """One batched purpose notice, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    priority: int
    phone: str
    status: BatchedPurposeNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPurposeNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedPurposeNoticeStatus) -> bool:
        match self.status:
            case BatchedPurposeNoticeStatus.PROPOSED:
                return next_ == BatchedPurposeNoticeStatus.REJECTED
            case BatchedPurposeNoticeStatus.APPROVED:
                match next_:
                    case BatchedPurposeNoticeStatus.WITHDRAWN:
                        return True
                return False
            case BatchedPurposeNoticeStatus.REJECTED:
                match next_:
                    case BatchedPurposeNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedPurposeNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched purpose notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched purpose notice'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.priority) - self.margin, 2)

    def copy(self) -> BatchedPurposeNotice:
        return BatchedPurposeNotice(
            code=self.code,
            name=self.name,
            margin=self.margin,
            priority=self.priority,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_purpose_notice(code: str, name: str) -> BatchedPurposeNotice:
    """Starts a batched purpose notice in status proposed."""
    return BatchedPurposeNotice(
        code=code,
        name=name,
        margin=0.0,
        priority=0,
        phone="",
        status=BatchedPurposeNoticeStatus.PROPOSED,
    )


class BatchedPurposeNoticeRule(Protocol):
    """A rule a batched purpose notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPurposeNotice) -> list[str]: ...


@dataclass
class BatchedPurposeNoticePhoneLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeNotice) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeNoticeRequiredPhoneRule:
    message: str

    def check(self, item: BatchedPurposeNotice) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPurposeNoticeNameLengthRule:
    max_length: int

    def check(self, item: BatchedPurposeNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposeNoticeValidator:
    """Runs every rule of a batched purpose notice."""

    rules: list[BatchedPurposeNoticeRule]

    def validate(self, item: BatchedPurposeNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedPurposeNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPurposeNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_purpose_notice_validator() -> BatchedPurposeNoticeValidator:
    return BatchedPurposeNoticeValidator(
        rules=[BatchedPurposeNoticePhoneLengthRule(max_length=32), BatchedPurposeNoticeRequiredPhoneRule(message="batched purpose notice needs an entry"), BatchedPurposeNoticeNameLengthRule(max_length=32)],
    )


class BatchedPurposeNoticeStore(Protocol):
    """Keeps batched purpose notices by code."""

    def find(self, code: str) -> BatchedPurposeNotice | None: ...

    def save(self, item: BatchedPurposeNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPurposeNotice]: ...


@dataclass
class MemoryBatchedPurposeNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPurposeNotice]
    order: list[str]

    def find(self, code: str) -> BatchedPurposeNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPurposeNotice) -> None:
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

    def list(self) -> list[BatchedPurposeNotice]:
        out: list[BatchedPurposeNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_purpose_notice_store() -> BatchedPurposeNoticeStore:
    return MemoryBatchedPurposeNoticeStore(items={}, order=[])


@dataclass
class CachedBatchedPurposeNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPurposeNoticeStore
    entries: dict[str, BatchedPurposeNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPurposeNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPurposeNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPurposeNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPurposeNotice]:
        return self.inner.list()


def new_cached_batched_purpose_notice_store(
    inner: MemoryBatchedPurposeNoticeStore,
    ttl: int,
    clock: Clock,
) -> BatchedPurposeNoticeStore:
    return CachedBatchedPurposeNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPurposeNoticeQuery:
    """Selects batched purpose notices. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPurposeNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPurposeNotice]) -> list[BatchedPurposeNotice]:
        matched: list[BatchedPurposeNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_purpose_notices(
    store: BatchedPurposeNoticeStore,
    query: BatchedPurposeNoticeQuery,
) -> list[BatchedPurposeNotice]:
    return query.apply(store.list())


@dataclass
class BatchedPurposeNoticeReport:
    """Totals of batched purpose notices by name."""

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


def build_batched_purpose_notice_report(
    title: str,
    items: list[BatchedPurposeNotice],
    clock: Clock,
) -> BatchedPurposeNoticeReport:
    groups: dict[str, list[BatchedPurposeNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedPurposeNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return BatchedPurposeNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedPurposeNoticeCoordinator:
    """Moves batched purpose notices through their life cycle and keeps a journal of what it did."""

    store: BatchedPurposeNoticeStore
    validator: BatchedPurposeNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPurposeNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPurposeNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_batched_purpose_notice_coordinator(
    store: BatchedPurposeNoticeStore,
    clock: Clock,
) -> BatchedPurposeNoticeCoordinator:
    return BatchedPurposeNoticeCoordinator(
        store=store,
        validator=default_batched_purpose_notice_validator(),
        clock=clock,
        journal=[],
    )


def batched_purpose_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60496.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60496.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_purpose_notice(score: float) -> str:
    """Names the band a batched purpose notice score falls in."""
    if score < 83.9:
        return "high"
    if score < 90.0:
        return "ok"
    return "elevated"
