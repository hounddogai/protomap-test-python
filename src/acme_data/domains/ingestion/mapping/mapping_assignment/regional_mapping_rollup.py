"""Regional mapping rollups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class RegionalMappingRollupStatus(StrEnum):
    """Where a regional mapping rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalMappingRollup:
    """One regional mapping rollup, with what the planners need to act on it."""

    code: str
    name: str
    owner_team: str
    active: bool
    timezone: str
    discount: float
    status: RegionalMappingRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMappingRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalMappingRollupStatus) -> bool:
        match self.status:
            case RegionalMappingRollupStatus.NEW:
                return next_ == RegionalMappingRollupStatus.RUNNING
            case RegionalMappingRollupStatus.QUEUED:
                match next_:
                    case RegionalMappingRollupStatus.RUNNING:
                        return True
                return False
            case RegionalMappingRollupStatus.RUNNING:
                return next_ == RegionalMappingRollupStatus.FAILED
            case RegionalMappingRollupStatus.DONE:
                return next_ == RegionalMappingRollupStatus.FAILED
        return False

    def move_to(self, next_: RegionalMappingRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional mapping rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> RegionalMappingRollup:
        return RegionalMappingRollup(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            active=self.active,
            timezone=self.timezone,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_mapping_rollup(code: str, name: str) -> RegionalMappingRollup:
    """Starts a regional mapping rollup in status new."""
    return RegionalMappingRollup(
        code=code,
        name=name,
        owner_team="",
        active=False,
        timezone="",
        discount=0.0,
        status=RegionalMappingRollupStatus.NEW,
    )


class RegionalMappingRollupRule(Protocol):
    """A rule a regional mapping rollup must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMappingRollup) -> list[str]: ...


@dataclass
class RegionalMappingRollupTimezoneLengthRule:
    max_length: int

    def check(self, item: RegionalMappingRollup) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMappingRollupDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMappingRollup) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMappingRollupRequiredNameRule:
    message: str

    def check(self, item: RegionalMappingRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMappingRollupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RegionalMappingRollup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMappingRollupActiveGuardRule:
    limit: float

    def check(self, item: RegionalMappingRollup) -> list[str]:
        if item.active and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while active"]
        return []


@dataclass
class RegionalMappingRollupValidator:
    """Runs every rule of a regional mapping rollup."""

    rules: list[RegionalMappingRollupRule]

    def validate(self, item: RegionalMappingRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMappingRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMappingRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_mapping_rollup_validator() -> RegionalMappingRollupValidator:
    return RegionalMappingRollupValidator(
        rules=[RegionalMappingRollupTimezoneLengthRule(max_length=255), RegionalMappingRollupDiscountRangeRule(min=1.4, max=1956.6), RegionalMappingRollupRequiredNameRule(message="regional mapping rollup needs this field"), RegionalMappingRollupOwnerTeamLengthRule(max_length=86400), RegionalMappingRollupActiveGuardRule(limit=8.7)],
    )


class RegionalMappingRollupStore(Protocol):
    """Keeps regional mapping rollups by code."""

    def find(self, code: str) -> RegionalMappingRollup | None: ...

    def save(self, item: RegionalMappingRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMappingRollup]: ...


@dataclass
class MemoryRegionalMappingRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMappingRollup]
    order: list[str]

    def find(self, code: str) -> RegionalMappingRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMappingRollup) -> None:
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

    def list(self) -> list[RegionalMappingRollup]:
        out: list[RegionalMappingRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_mapping_rollup_store() -> RegionalMappingRollupStore:
    return MemoryRegionalMappingRollupStore(items={}, order=[])


@dataclass
class CachedRegionalMappingRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMappingRollupStore
    entries: dict[str, RegionalMappingRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMappingRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMappingRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMappingRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMappingRollup]:
        return self.inner.list()


def new_cached_regional_mapping_rollup_store(
    inner: MemoryRegionalMappingRollupStore,
    ttl: int,
    clock: Clock,
) -> RegionalMappingRollupStore:
    return CachedRegionalMappingRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMappingRollupQuery:
    """Selects regional mapping rollups. Empty fields match all."""

    owner_team: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMappingRollup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMappingRollup]) -> list[RegionalMappingRollup]:
        matched: list[RegionalMappingRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_mapping_rollups(
    store: RegionalMappingRollupStore,
    query: RegionalMappingRollupQuery,
) -> list[RegionalMappingRollup]:
    return query.apply(store.list())


@dataclass
class RegionalMappingRollupView:
    """How screens and exports show a regional mapping rollup."""

    code_text: str
    name: str
    owner_team: str
    active_text: str
    timezone: str
    discount: str
    status_label: str


def to_regional_mapping_rollup_view(item: RegionalMappingRollup) -> RegionalMappingRollupView:
    return RegionalMappingRollupView(
        code_text=item.code,
        name=item.name,
        owner_team=truncate(item.owner_team, 120),
        active_text=f"{item.active}",
        timezone=truncate(item.timezone, 80),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_mapping_rollup_views(items: list[RegionalMappingRollup]) -> list[RegionalMappingRollupView]:
    views: list[RegionalMappingRollupView] = []
    for item in items:
        views.append(to_regional_mapping_rollup_view(item))
    return views


def sum_regional_mapping_rollup_view(view: RegionalMappingRollupView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


@dataclass
class RegionalMappingRollupService:
    """Moves regional mapping rollups through their life cycle and keeps a journal of what it did."""

    store: RegionalMappingRollupStore
    validator: RegionalMappingRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional mapping rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMappingRollupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional mapping rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMappingRollupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_regional_mapping_rollup_service(
    store: RegionalMappingRollupStore,
    clock: Clock,
) -> RegionalMappingRollupService:
    return RegionalMappingRollupService(
        store=store,
        validator=default_regional_mapping_rollup_validator(),
        clock=clock,
        journal=[],
    )


def regional_mapping_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93007.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93007.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_mapping_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_regional_mapping_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
