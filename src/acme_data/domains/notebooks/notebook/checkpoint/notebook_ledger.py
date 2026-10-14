"""Notebook ledgers: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class NotebookLedgerStatus(StrEnum):
    """Where a notebook ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class NotebookLedger:
    """A notebook ledger. Its code is unique within a tenant."""

    code: str
    name: str
    rate: float
    revision: int
    reviewer: str
    status: NotebookLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookLedgerStatus) -> bool:
        match self.status:
            case NotebookLedgerStatus.REQUESTED:
                return next_ == NotebookLedgerStatus.EXPIRED
            case NotebookLedgerStatus.GRANTED:
                return next_ == NotebookLedgerStatus.REVOKED or next_ == NotebookLedgerStatus.EXPIRED
            case NotebookLedgerStatus.REVOKED:
                return next_ == NotebookLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: NotebookLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'notebook ledger'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.revision) * self.rate, 2)

    def copy(self) -> NotebookLedger:
        return NotebookLedger(
            code=self.code,
            name=self.name,
            rate=self.rate,
            revision=self.revision,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_ledger(code: str, name: str) -> NotebookLedger:
    """Starts a notebook ledger in status requested."""
    return NotebookLedger(
        code=code,
        name=name,
        rate=0.0,
        revision=0,
        reviewer="",
        status=NotebookLedgerStatus.REQUESTED,
    )


class NotebookLedgerRule(Protocol):
    """A rule a notebook ledger must pass. Check returns its problems, or none."""

    def check(self, item: NotebookLedger) -> list[str]: ...


@dataclass
class NotebookLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class NotebookLedgerRequiredReviewerRule:
    message: str

    def check(self, item: NotebookLedger) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookLedgerRevisionRangeRule:
    min: int
    max: int

    def check(self, item: NotebookLedger) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookLedgerRequiredCodeRule:
    message: str

    def check(self, item: NotebookLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookLedgerReviewerLengthRule:
    max_length: int

    def check(self, item: NotebookLedger) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookLedgerRateRangeRule:
    min: float
    max: float

    def check(self, item: NotebookLedger) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookLedgerValidator:
    """Runs every rule of a notebook ledger."""

    rules: list[NotebookLedgerRule]

    def validate(self, item: NotebookLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_ledger_validator() -> NotebookLedgerValidator:
    return NotebookLedgerValidator(
        rules=[NotebookLedgerAllowedCodeRule(allowed=["seasonal", "strict"]), NotebookLedgerRequiredReviewerRule(message="notebook ledger needs this field"), NotebookLedgerRevisionRangeRule(min=80, max=3600), NotebookLedgerRequiredCodeRule(message="notebook ledger needs an entry"), NotebookLedgerReviewerLengthRule(max_length=3600), NotebookLedgerRateRangeRule(min=2.8, max=4236.9)],
    )


class NotebookLedgerStore(Protocol):
    """Keeps notebook ledgers by code."""

    def find(self, code: str) -> NotebookLedger | None: ...

    def save(self, item: NotebookLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookLedger]: ...


@dataclass
class MemoryNotebookLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookLedger]
    order: list[str]

    def find(self, code: str) -> NotebookLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookLedger) -> None:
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

    def list(self) -> list[NotebookLedger]:
        out: list[NotebookLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_ledger_store() -> NotebookLedgerStore:
    return MemoryNotebookLedgerStore(items={}, order=[])


@dataclass
class CachedNotebookLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookLedgerStore
    entries: dict[str, NotebookLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookLedger]:
        return self.inner.list()


def new_cached_notebook_ledger_store(
    inner: MemoryNotebookLedgerStore,
    ttl: int,
    clock: Clock,
) -> NotebookLedgerStore:
    return CachedNotebookLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookLedgerQuery:
    """Selects notebook ledgers. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookLedger]) -> list[NotebookLedger]:
        matched: list[NotebookLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_ledgers(store: NotebookLedgerStore, query: NotebookLedgerQuery) -> list[NotebookLedger]:
    return query.apply(store.list())


@dataclass
class NotebookLedgerView:
    """How screens and exports show a notebook ledger."""

    code: str
    name: str
    rate: str
    revision: str
    reviewer: str
    status_label: str


def to_notebook_ledger_view(item: NotebookLedger) -> NotebookLedgerView:
    return NotebookLedgerView(
        code=item.code,
        name=item.name,
        rate=format(item.rate, ".2f"),
        revision=str(item.revision),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_notebook_ledger_views(items: list[NotebookLedger]) -> list[NotebookLedgerView]:
    views: list[NotebookLedgerView] = []
    for item in items:
        views.append(to_notebook_ledger_view(item))
    return views


def sum_notebook_ledger_view(view: NotebookLedgerView) -> float:
    parsed_rate = float(view.rate)
    parsed_revision = int(view.revision)
    return parsed_rate + float(parsed_revision)


def normalize_notebook_ledger_code(code: str) -> str:
    """Puts a notebook ledger code in its canonical NL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NL-"):
        return clean
    return f"NL-{clean.replace(' ', '-')}"


def notebook_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
