"""Default dimension exceptions: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultDimensionExceptionStatus(StrEnum):
    """Where a default dimension exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultDimensionException:
    """A default dimension exception. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    source: str
    approved: bool
    updated_at: int
    discount: float
    revision: int
    rate: float
    owner_team: str
    quantity: int
    status: DefaultDimensionExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDimensionExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultDimensionExceptionStatus) -> bool:
        match self.status:
            case DefaultDimensionExceptionStatus.NEW:
                return next_ == DefaultDimensionExceptionStatus.QUEUED
            case DefaultDimensionExceptionStatus.QUEUED:
                match next_:
                    case DefaultDimensionExceptionStatus.DONE | DefaultDimensionExceptionStatus.FAILED:
                        return True
                return False
            case DefaultDimensionExceptionStatus.RUNNING:
                return next_ == DefaultDimensionExceptionStatus.DONE or next_ == DefaultDimensionExceptionStatus.FAILED
            case DefaultDimensionExceptionStatus.DONE:
                match next_:
                    case DefaultDimensionExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDimensionExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dimension exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.ratio - self.rate, 2)

    def copy(self) -> DefaultDimensionException:
        return DefaultDimensionException(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            source=self.source,
            approved=self.approved,
            updated_at=self.updated_at,
            discount=self.discount,
            revision=self.revision,
            rate=self.rate,
            owner_team=self.owner_team,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_dimension_exception(code: str, name: str) -> DefaultDimensionException:
    """Starts a default dimension exception in status new."""
    return DefaultDimensionException(
        code=code,
        name=name,
        ratio=0.0,
        source="",
        approved=False,
        updated_at=0,
        discount=0.0,
        revision=0,
        rate=0.0,
        owner_team="",
        quantity=0,
        status=DefaultDimensionExceptionStatus.NEW,
    )


class DefaultDimensionExceptionRule(Protocol):
    """A rule a default dimension exception must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDimensionException) -> list[str]: ...


@dataclass
class DefaultDimensionExceptionDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDimensionException) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDimensionExceptionAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: DefaultDimensionException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is above maximum"]
        return []


@dataclass
class DefaultDimensionExceptionNameLengthRule:
    max_length: int

    def check(self, item: DefaultDimensionException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDimensionExceptionValidator:
    """Runs every rule of a default dimension exception."""

    rules: list[DefaultDimensionExceptionRule]

    def validate(self, item: DefaultDimensionException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDimensionException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDimensionException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dimension_exception_validator() -> DefaultDimensionExceptionValidator:
    return DefaultDimensionExceptionValidator(
        rules=[DefaultDimensionExceptionDiscountRangeRule(min=4.3, max=1764.4), DefaultDimensionExceptionAllowedOwnerTeamRule(allowed=["pending", "regional", "fallback"]), DefaultDimensionExceptionNameLengthRule(max_length=80)],
    )


class DefaultDimensionExceptionStore(Protocol):
    """Keeps default dimension exceptions by code."""

    def find(self, code: str) -> DefaultDimensionException | None: ...

    def save(self, item: DefaultDimensionException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDimensionException]: ...


@dataclass
class MemoryDefaultDimensionExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDimensionException]
    order: list[str]

    def find(self, code: str) -> DefaultDimensionException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDimensionException) -> None:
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

    def list(self) -> list[DefaultDimensionException]:
        out: list[DefaultDimensionException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_dimension_exception_store() -> DefaultDimensionExceptionStore:
    return MemoryDefaultDimensionExceptionStore(items={}, order=[])


@dataclass
class CachedDefaultDimensionExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDimensionExceptionStore
    entries: dict[str, DefaultDimensionException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDimensionException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDimensionException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDimensionException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDimensionException]:
        return self.inner.list()


def new_cached_default_dimension_exception_store(
    inner: MemoryDefaultDimensionExceptionStore,
    ttl: int,
    clock: Clock,
) -> DefaultDimensionExceptionStore:
    return CachedDefaultDimensionExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDimensionExceptionQuery:
    """Selects default dimension exceptions. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDimensionException) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDimensionException]) -> list[DefaultDimensionException]:
        matched: list[DefaultDimensionException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_dimension_exceptions(
    store: DefaultDimensionExceptionStore,
    query: DefaultDimensionExceptionQuery,
) -> list[DefaultDimensionException]:
    return query.apply(store.list())


@dataclass
class DefaultDimensionExceptionView:
    """How screens and exports show a default dimension exception."""

    code: str
    name: str
    ratio_text: str
    source: str
    approved: str
    updated_at: str
    discount_text: str
    revision: str
    rate: str
    owner_team_text: str
    quantity: str
    status_label: str


def to_default_dimension_exception_view(item: DefaultDimensionException) -> DefaultDimensionExceptionView:
    return DefaultDimensionExceptionView(
        code=item.code,
        name=item.name,
        ratio_text=format(item.ratio, ".2f"),
        source=truncate(item.source, 80),
        approved=f"{item.approved}",
        updated_at=str(item.updated_at),
        discount_text=format(item.discount, ".2f"),
        revision=str(item.revision),
        rate=format(item.rate, ".2f"),
        owner_team_text=truncate(item.owner_team, 40),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_default_dimension_exception_views(
    items: list[DefaultDimensionException],
) -> list[DefaultDimensionExceptionView]:
    views: list[DefaultDimensionExceptionView] = []
    for item in items:
        views.append(to_default_dimension_exception_view(item))
    return views


def sum_default_dimension_exception_view(view: DefaultDimensionExceptionView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_updated_at = int(view.updated_at)
    parsed_discount = float(view.discount_text)
    return parsed_ratio + float(parsed_updated_at) + parsed_discount


def default_dimension_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19518.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19518.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_dimension_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_dimension_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-dimension-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
