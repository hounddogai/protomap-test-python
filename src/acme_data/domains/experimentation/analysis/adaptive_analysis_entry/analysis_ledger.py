"""Analysis ledgers: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.budget.guardrail_entry import GuardrailEntry
from acme_data.domains.experimentation.guardrail.budget.scheduled_guardrail_budget import (
    scheduled_guardrail_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AnalysisLedgerStatus(StrEnum):
    """Where a analysis ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AnalysisLedger:
    """The record of a analysis ledger and its current status."""

    code: str
    title: str
    ratio: float
    active: bool
    rate: float
    version: int
    sequence: int
    ends_at: int
    status: AnalysisLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisLedgerStatus) -> bool:
        match self.status:
            case AnalysisLedgerStatus.REQUESTED:
                return next_ == AnalysisLedgerStatus.GRANTED or next_ == AnalysisLedgerStatus.EXPIRED
            case AnalysisLedgerStatus.GRANTED:
                return next_ == AnalysisLedgerStatus.REVOKED or next_ == AnalysisLedgerStatus.EXPIRED
            case AnalysisLedgerStatus.REVOKED:
                return next_ == AnalysisLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: AnalysisLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.ends_at) - self.ratio, 2)

    def copy(self) -> AnalysisLedger:
        return AnalysisLedger(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            active=self.active,
            rate=self.rate,
            version=self.version,
            sequence=self.sequence,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_analysis_ledger(code: str, title: str) -> AnalysisLedger:
    """Starts a analysis ledger in status requested."""
    return AnalysisLedger(
        code=code,
        title=title,
        ratio=0.0,
        active=False,
        rate=0.0,
        version=0,
        sequence=0,
        ends_at=0,
        status=AnalysisLedgerStatus.REQUESTED,
    )


class AnalysisLedgerRule(Protocol):
    """A rule a analysis ledger must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisLedger) -> list[str]: ...


@dataclass
class AnalysisLedgerSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisLedger) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisLedgerRatioRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisLedger) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisLedgerActiveGuardRule:
    limit: float

    def check(self, item: AnalysisLedger) -> list[str]:
        if item.active and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while active"]
        return []


@dataclass
class AnalysisLedgerVersionRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisLedger) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class AnalysisLedgerRequiredCodeRule:
    message: str

    def check(self, item: AnalysisLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisLedgerValidator:
    """Runs every rule of a analysis ledger."""

    rules: list[AnalysisLedgerRule]

    def validate(self, item: AnalysisLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_ledger_validator() -> AnalysisLedgerValidator:
    return AnalysisLedgerValidator(
        rules=[AnalysisLedgerSequenceRangeRule(min=64, max=86400), AnalysisLedgerRatioRangeRule(min=0.5, max=3597.0), AnalysisLedgerActiveGuardRule(limit=8.9), AnalysisLedgerVersionRangeRule(min=120, max=1000), AnalysisLedgerRequiredCodeRule(message="analysis ledger needs a value")],
    )


class AnalysisLedgerStore(Protocol):
    """Keeps analysis ledgers by code."""

    def find(self, code: str) -> AnalysisLedger | None: ...

    def save(self, item: AnalysisLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisLedger]: ...


@dataclass
class MemoryAnalysisLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisLedger]
    order: list[str]

    def find(self, code: str) -> AnalysisLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisLedger) -> None:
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

    def list(self) -> list[AnalysisLedger]:
        out: list[AnalysisLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_ledger_store() -> AnalysisLedgerStore:
    return MemoryAnalysisLedgerStore(items={}, order=[])


@dataclass
class CachedAnalysisLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisLedgerStore
    entries: dict[str, AnalysisLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisLedger]:
        return self.inner.list()


def new_cached_analysis_ledger_store(
    inner: MemoryAnalysisLedgerStore,
    ttl: int,
    clock: Clock,
) -> AnalysisLedgerStore:
    return CachedAnalysisLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisLedgerQuery:
    """Selects analysis ledgers. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisLedger]) -> list[AnalysisLedger]:
        matched: list[AnalysisLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_ledgers(store: AnalysisLedgerStore, query: AnalysisLedgerQuery) -> list[AnalysisLedger]:
    return query.apply(store.list())


@dataclass
class AnalysisLedgerView:
    """How screens and exports show a analysis ledger."""

    code: str
    title: str
    ratio: str
    active_text: str
    rate: str
    version_text: str
    sequence: str
    ends_at: str
    status_label: str


def to_analysis_ledger_view(item: AnalysisLedger) -> AnalysisLedgerView:
    return AnalysisLedgerView(
        code=truncate(item.code, 64),
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        active_text=f"{item.active}",
        rate=format(item.rate, ".2f"),
        version_text=str(item.version),
        sequence=str(item.sequence),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_ledger_views(items: list[AnalysisLedger]) -> list[AnalysisLedgerView]:
    views: list[AnalysisLedgerView] = []
    for item in items:
        views.append(to_analysis_ledger_view(item))
    return views


def sum_analysis_ledger_view(view: AnalysisLedgerView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_rate = float(view.rate)
    parsed_version = int(view.version_text)
    return parsed_ratio + parsed_rate + float(parsed_version)


@dataclass
class AnalysisLedgerManager:
    """Moves analysis ledgers through their life cycle and keeps a journal of what it did."""

    store: AnalysisLedgerStore
    validator: AnalysisLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_analysis_ledger_manager(store: AnalysisLedgerStore, clock: Clock) -> AnalysisLedgerManager:
    return AnalysisLedgerManager(
        store=store,
        validator=default_analysis_ledger_validator(),
        clock=clock,
        journal=[],
    )


def analysis_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_analysis_ledger_code(code: str) -> str:
    """Puts a analysis ledger code in its canonical AL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AL-"):
        return clean
    return f"AL-{clean.replace(' ', '-')}"


def summarize_guardrail_entries_for_ledger(items: list[GuardrailEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_analysis_ledgers_from_entry(items: list[GuardrailEntry]) -> list[AnalysisLedger]:
    out: list[AnalysisLedger] = []
    for item in items:
        derived = new_analysis_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_analysis_ledger(item: AnalysisLedger) -> str:
    return scheduled_guardrail_budget_bucket(item.effective_total())
