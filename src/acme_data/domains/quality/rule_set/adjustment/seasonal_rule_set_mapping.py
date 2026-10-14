"""Seasonal rule set mappings: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalRuleSetMappingStatus(StrEnum):
    """Where a seasonal rule set mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalRuleSetMapping:
    """A seasonal rule set mapping. Its code is unique within a tenant."""

    code: str
    name: str
    threshold: float
    retries: int
    title: str
    capacity: int
    status: SeasonalRuleSetMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalRuleSetMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalRuleSetMappingStatus) -> bool:
        match self.status:
            case SeasonalRuleSetMappingStatus.IDLE:
                match next_:
                    case SeasonalRuleSetMappingStatus.READY:
                        return True
                return False
            case SeasonalRuleSetMappingStatus.WARMING:
                return next_ == SeasonalRuleSetMappingStatus.READY or next_ == SeasonalRuleSetMappingStatus.STOPPED
            case SeasonalRuleSetMappingStatus.READY:
                match next_:
                    case SeasonalRuleSetMappingStatus.DRAINING | SeasonalRuleSetMappingStatus.STOPPED:
                        return True
                return False
            case SeasonalRuleSetMappingStatus.DRAINING:
                match next_:
                    case SeasonalRuleSetMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalRuleSetMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal rule set mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.retries) + float(self.capacity), 2)

    def copy(self) -> SeasonalRuleSetMapping:
        return SeasonalRuleSetMapping(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            retries=self.retries,
            title=self.title,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_rule_set_mapping(code: str, name: str) -> SeasonalRuleSetMapping:
    """Starts a seasonal rule set mapping in status idle."""
    return SeasonalRuleSetMapping(
        code=code,
        name=name,
        threshold=0.0,
        retries=0,
        title="",
        capacity=0,
        status=SeasonalRuleSetMappingStatus.IDLE,
    )


class SeasonalRuleSetMappingRule(Protocol):
    """A rule a seasonal rule set mapping must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalRuleSetMapping) -> list[str]: ...


@dataclass
class SeasonalRuleSetMappingThresholdRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalRuleSetMapping) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class SeasonalRuleSetMappingAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalRuleSetMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class SeasonalRuleSetMappingRequiredTitleRule:
    message: str

    def check(self, item: SeasonalRuleSetMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetMappingCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalRuleSetMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalRuleSetMappingValidator:
    """Runs every rule of a seasonal rule set mapping."""

    rules: list[SeasonalRuleSetMappingRule]

    def validate(self, item: SeasonalRuleSetMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalRuleSetMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalRuleSetMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_rule_set_mapping_validator() -> SeasonalRuleSetMappingValidator:
    return SeasonalRuleSetMappingValidator(
        rules=[SeasonalRuleSetMappingThresholdRangeRule(min=4.2, max=4178.9), SeasonalRuleSetMappingAllowedNameRule(allowed=["scheduled", "regional"]), SeasonalRuleSetMappingRequiredTitleRule(message="seasonal rule set mapping needs this field"), SeasonalRuleSetMappingCodePrefixRule(prefix="OPS")],
    )


class SeasonalRuleSetMappingStore(Protocol):
    """Keeps seasonal rule set mappings by code."""

    def find(self, code: str) -> SeasonalRuleSetMapping | None: ...

    def save(self, item: SeasonalRuleSetMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalRuleSetMapping]: ...


@dataclass
class MemorySeasonalRuleSetMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalRuleSetMapping]
    order: list[str]

    def find(self, code: str) -> SeasonalRuleSetMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalRuleSetMapping) -> None:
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

    def list(self) -> list[SeasonalRuleSetMapping]:
        out: list[SeasonalRuleSetMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_rule_set_mapping_store() -> SeasonalRuleSetMappingStore:
    return MemorySeasonalRuleSetMappingStore(items={}, order=[])


@dataclass
class CachedSeasonalRuleSetMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalRuleSetMappingStore
    entries: dict[str, SeasonalRuleSetMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalRuleSetMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalRuleSetMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalRuleSetMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalRuleSetMapping]:
        return self.inner.list()


def new_cached_seasonal_rule_set_mapping_store(
    inner: MemorySeasonalRuleSetMappingStore,
    ttl: int,
    clock: Clock,
) -> SeasonalRuleSetMappingStore:
    return CachedSeasonalRuleSetMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalRuleSetMappingQuery:
    """Selects seasonal rule set mappings. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalRuleSetMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalRuleSetMapping]) -> list[SeasonalRuleSetMapping]:
        matched: list[SeasonalRuleSetMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_rule_set_mappings(
    store: SeasonalRuleSetMappingStore,
    query: SeasonalRuleSetMappingQuery,
) -> list[SeasonalRuleSetMapping]:
    return query.apply(store.list())


@dataclass
class SeasonalRuleSetMappingReport:
    """Totals of seasonal rule set mappings by name."""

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


def build_seasonal_rule_set_mapping_report(
    title: str,
    items: list[SeasonalRuleSetMapping],
    clock: Clock,
) -> SeasonalRuleSetMappingReport:
    groups: dict[str, list[SeasonalRuleSetMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalRuleSetMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return SeasonalRuleSetMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalRuleSetMappingCoordinator:
    """Moves seasonal rule set mappings through their life cycle and keeps a journal of what it did."""

    store: SeasonalRuleSetMappingStore
    validator: SeasonalRuleSetMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rule set mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalRuleSetMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rule set mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalRuleSetMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_seasonal_rule_set_mapping_coordinator(
    store: SeasonalRuleSetMappingStore,
    clock: Clock,
) -> SeasonalRuleSetMappingCoordinator:
    return SeasonalRuleSetMappingCoordinator(
        store=store,
        validator=default_seasonal_rule_set_mapping_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_rule_set_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_rule_set_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def seasonal_rule_set_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94806.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94806.0:
            break
        spent += amount
        accepted += 1
    return accepted
