"""Capped query plan exceptions: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedQueryPlanExceptionStatus(StrEnum):
    """Where a capped query plan exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedQueryPlanException:
    """A capped query plan exception. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    null_ratio: float
    margin: float
    maximum: float
    freshness_hours: int
    status: CappedQueryPlanExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryPlanExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryPlanExceptionStatus) -> bool:
        match self.status:
            case CappedQueryPlanExceptionStatus.IDLE:
                match next_:
                    case CappedQueryPlanExceptionStatus.WARMING | CappedQueryPlanExceptionStatus.READY:
                        return True
                return False
            case CappedQueryPlanExceptionStatus.WARMING:
                match next_:
                    case CappedQueryPlanExceptionStatus.DRAINING:
                        return True
                return False
            case CappedQueryPlanExceptionStatus.READY:
                match next_:
                    case CappedQueryPlanExceptionStatus.DRAINING:
                        return True
                return False
            case CappedQueryPlanExceptionStatus.DRAINING:
                return next_ == CappedQueryPlanExceptionStatus.STOPPED
        return False

    def move_to(self, next_: CappedQueryPlanExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query plan exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(float(self.freshness_hours) - float(self.ends_at), 2)

    def copy(self) -> CappedQueryPlanException:
        return CappedQueryPlanException(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            null_ratio=self.null_ratio,
            margin=self.margin,
            maximum=self.maximum,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_query_plan_exception(code: str, title: str) -> CappedQueryPlanException:
    """Starts a capped query plan exception in status idle."""
    return CappedQueryPlanException(
        code=code,
        title=title,
        ends_at=0,
        null_ratio=0.0,
        margin=0.0,
        maximum=0.0,
        freshness_hours=0,
        status=CappedQueryPlanExceptionStatus.IDLE,
    )


class CappedQueryPlanExceptionRule(Protocol):
    """A rule a capped query plan exception must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryPlanException) -> list[str]: ...


@dataclass
class CappedQueryPlanExceptionCodePrefixRule:
    prefix: str

    def check(self, item: CappedQueryPlanException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedQueryPlanExceptionNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedQueryPlanException) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQueryPlanExceptionMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedQueryPlanException) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQueryPlanExceptionValidator:
    """Runs every rule of a capped query plan exception."""

    rules: list[CappedQueryPlanExceptionRule]

    def validate(self, item: CappedQueryPlanException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedQueryPlanException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryPlanException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_plan_exception_validator() -> CappedQueryPlanExceptionValidator:
    return CappedQueryPlanExceptionValidator(
        rules=[CappedQueryPlanExceptionCodePrefixRule(prefix="REF"), CappedQueryPlanExceptionNullRatioRangeRule(min=6.2, max=2055.4), CappedQueryPlanExceptionMarginRangeRule(min=9.8, max=2010.3)],
    )


class CappedQueryPlanExceptionStore(Protocol):
    """Keeps capped query plan exceptions by code."""

    def find(self, code: str) -> CappedQueryPlanException | None: ...

    def save(self, item: CappedQueryPlanException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQueryPlanException]: ...


@dataclass
class MemoryCappedQueryPlanExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQueryPlanException]
    order: list[str]

    def find(self, code: str) -> CappedQueryPlanException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQueryPlanException) -> None:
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

    def list(self) -> list[CappedQueryPlanException]:
        out: list[CappedQueryPlanException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_query_plan_exception_store() -> CappedQueryPlanExceptionStore:
    return MemoryCappedQueryPlanExceptionStore(items={}, order=[])


@dataclass
class CachedCappedQueryPlanExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQueryPlanExceptionStore
    entries: dict[str, CappedQueryPlanException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQueryPlanException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQueryPlanException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQueryPlanException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQueryPlanException]:
        return self.inner.list()


def new_cached_capped_query_plan_exception_store(
    inner: MemoryCappedQueryPlanExceptionStore,
    ttl: int,
    clock: Clock,
) -> CappedQueryPlanExceptionStore:
    return CachedCappedQueryPlanExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQueryPlanExceptionQuery:
    """Selects capped query plan exceptions. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQueryPlanException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQueryPlanException]) -> list[CappedQueryPlanException]:
        matched: list[CappedQueryPlanException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_query_plan_exceptions(
    store: CappedQueryPlanExceptionStore,
    query: CappedQueryPlanExceptionQuery,
) -> list[CappedQueryPlanException]:
    return query.apply(store.list())


@dataclass
class CappedQueryPlanExceptionDesk:
    """Moves capped query plan exceptions through their life cycle and keeps a journal of what it did."""

    store: CappedQueryPlanExceptionStore
    validator: CappedQueryPlanExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query plan exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedQueryPlanExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query plan exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedQueryPlanExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_capped_query_plan_exception_desk(
    store: CappedQueryPlanExceptionStore,
    clock: Clock,
) -> CappedQueryPlanExceptionDesk:
    return CappedQueryPlanExceptionDesk(
        store=store,
        validator=default_capped_query_plan_exception_validator(),
        clock=clock,
        journal=[],
    )


def probe_capped_query_plan_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-query-plan-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_query_plan_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_query_plan_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
