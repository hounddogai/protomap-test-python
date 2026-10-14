"""Fallback cell run estimates: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackCellRunEstimateStatus(StrEnum):
    """Where a fallback cell run estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackCellRunEstimate:
    """The record of a fallback cell run estimate and its current status."""

    code: str
    title: str
    expires_at: int
    pinned: bool
    column: str
    ratio: float
    country: str
    status: FallbackCellRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCellRunEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackCellRunEstimateStatus) -> bool:
        match self.status:
            case FallbackCellRunEstimateStatus.PROPOSED:
                match next_:
                    case FallbackCellRunEstimateStatus.APPROVED | FallbackCellRunEstimateStatus.WITHDRAWN:
                        return True
                return False
            case FallbackCellRunEstimateStatus.APPROVED:
                match next_:
                    case FallbackCellRunEstimateStatus.REJECTED | FallbackCellRunEstimateStatus.WITHDRAWN:
                        return True
                return False
            case FallbackCellRunEstimateStatus.REJECTED:
                match next_:
                    case FallbackCellRunEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCellRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cell run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(float(self.expires_at) - self.ratio, 2)

    def copy(self) -> FallbackCellRunEstimate:
        return FallbackCellRunEstimate(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            pinned=self.pinned,
            column=self.column,
            ratio=self.ratio,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_cell_run_estimate(code: str, title: str) -> FallbackCellRunEstimate:
    """Starts a fallback cell run estimate in status proposed."""
    return FallbackCellRunEstimate(
        code=code,
        title=title,
        expires_at=0,
        pinned=False,
        column="",
        ratio=0.0,
        country="",
        status=FallbackCellRunEstimateStatus.PROPOSED,
    )


class FallbackCellRunEstimateRule(Protocol):
    """A rule a fallback cell run estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCellRunEstimate) -> list[str]: ...


@dataclass
class FallbackCellRunEstimateCodeLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunEstimateCountryLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunEstimate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunEstimateCodePrefixRule:
    prefix: str

    def check(self, item: FallbackCellRunEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackCellRunEstimateTitleLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunEstimateRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCellRunEstimate) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCellRunEstimateValidator:
    """Runs every rule of a fallback cell run estimate."""

    rules: list[FallbackCellRunEstimateRule]

    def validate(self, item: FallbackCellRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCellRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCellRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cell_run_estimate_validator() -> FallbackCellRunEstimateValidator:
    return FallbackCellRunEstimateValidator(
        rules=[FallbackCellRunEstimateCodeLengthRule(max_length=16), FallbackCellRunEstimateCountryLengthRule(max_length=120), FallbackCellRunEstimateCodePrefixRule(prefix="Q"), FallbackCellRunEstimateTitleLengthRule(max_length=3600), FallbackCellRunEstimateRatioRangeRule(min=4.8, max=4249.8)],
    )


class FallbackCellRunEstimateStore(Protocol):
    """Keeps fallback cell run estimates by code."""

    def find(self, code: str) -> FallbackCellRunEstimate | None: ...

    def save(self, item: FallbackCellRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCellRunEstimate]: ...


@dataclass
class MemoryFallbackCellRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCellRunEstimate]
    order: list[str]

    def find(self, code: str) -> FallbackCellRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCellRunEstimate) -> None:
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

    def list(self) -> list[FallbackCellRunEstimate]:
        out: list[FallbackCellRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cell_run_estimate_store() -> FallbackCellRunEstimateStore:
    return MemoryFallbackCellRunEstimateStore(items={}, order=[])


@dataclass
class CachedFallbackCellRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCellRunEstimateStore
    entries: dict[str, FallbackCellRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCellRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCellRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCellRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCellRunEstimate]:
        return self.inner.list()


def new_cached_fallback_cell_run_estimate_store(
    inner: MemoryFallbackCellRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> FallbackCellRunEstimateStore:
    return CachedFallbackCellRunEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCellRunEstimateQuery:
    """Selects fallback cell run estimates. Empty fields match all."""

    country: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCellRunEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCellRunEstimate]) -> list[FallbackCellRunEstimate]:
        matched: list[FallbackCellRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cell_run_estimates(
    store: FallbackCellRunEstimateStore,
    query: FallbackCellRunEstimateQuery,
) -> list[FallbackCellRunEstimate]:
    return query.apply(store.list())


@dataclass
class FallbackCellRunEstimateDesk:
    """Moves fallback cell run estimates through their life cycle and keeps a journal of what it did."""

    store: FallbackCellRunEstimateStore
    validator: FallbackCellRunEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCellRunEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCellRunEstimateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_cell_run_estimate_desk(
    store: FallbackCellRunEstimateStore,
    clock: Clock,
) -> FallbackCellRunEstimateDesk:
    return FallbackCellRunEstimateDesk(
        store=store,
        validator=default_fallback_cell_run_estimate_validator(),
        clock=clock,
        journal=[],
    )


def probe_fallback_cell_run_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-cell-run-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_cell_run_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44893.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44893.0:
            break
        spent += amount
        accepted += 1
    return accepted
