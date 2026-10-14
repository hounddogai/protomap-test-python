"""Weighted export tiers: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedExportTierStatus(StrEnum):
    """Where a weighted export tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedExportTier:
    """The record of a weighted export tier and its current status."""

    code: str
    name: str
    partition: str
    amount: float
    region: str
    reviewer: str
    owner_id: str
    status: WeightedExportTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedExportTierStatus) -> bool:
        match self.status:
            case WeightedExportTierStatus.OPEN:
                match next_:
                    case WeightedExportTierStatus.RESOLVED:
                        return True
                return False
            case WeightedExportTierStatus.IN_REVIEW:
                match next_:
                    case WeightedExportTierStatus.ARCHIVED:
                        return True
                return False
            case WeightedExportTierStatus.RESOLVED:
                match next_:
                    case WeightedExportTierStatus.REOPENED | WeightedExportTierStatus.ARCHIVED:
                        return True
                return False
            case WeightedExportTierStatus.REOPENED:
                return next_ == WeightedExportTierStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedExportTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> WeightedExportTier:
        return WeightedExportTier(
            code=self.code,
            name=self.name,
            partition=self.partition,
            amount=self.amount,
            region=self.region,
            reviewer=self.reviewer,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_export_tier(code: str, name: str) -> WeightedExportTier:
    """Starts a weighted export tier in status open."""
    return WeightedExportTier(
        code=code,
        name=name,
        partition="",
        amount=0.0,
        region="",
        reviewer="",
        owner_id="",
        status=WeightedExportTierStatus.OPEN,
    )


class WeightedExportTierRule(Protocol):
    """A rule a weighted export tier must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExportTier) -> list[str]: ...


@dataclass
class WeightedExportTierRequiredRegionRule:
    message: str

    def check(self, item: WeightedExportTier) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportTierAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: WeightedExportTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is blocked"]
        return []


@dataclass
class WeightedExportTierRequiredCodeRule:
    message: str

    def check(self, item: WeightedExportTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportTierCodeLengthRule:
    max_length: int

    def check(self, item: WeightedExportTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportTierRequiredPartitionRule:
    message: str

    def check(self, item: WeightedExportTier) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportTierPartitionLengthRule:
    max_length: int

    def check(self, item: WeightedExportTier) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportTierValidator:
    """Runs every rule of a weighted export tier."""

    rules: list[WeightedExportTierRule]

    def validate(self, item: WeightedExportTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExportTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExportTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_export_tier_validator() -> WeightedExportTierValidator:
    return WeightedExportTierValidator(
        rules=[WeightedExportTierRequiredRegionRule(message="weighted export tier needs an entry"), WeightedExportTierAllowedOwnerIdRule(allowed=["tiered"]), WeightedExportTierRequiredCodeRule(message="weighted export tier needs a value"), WeightedExportTierCodeLengthRule(max_length=120), WeightedExportTierRequiredPartitionRule(message="weighted export tier needs a value"), WeightedExportTierPartitionLengthRule(max_length=120)],
    )


class WeightedExportTierStore(Protocol):
    """Keeps weighted export tiers by code."""

    def find(self, code: str) -> WeightedExportTier | None: ...

    def save(self, item: WeightedExportTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExportTier]: ...


@dataclass
class MemoryWeightedExportTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExportTier]
    order: list[str]

    def find(self, code: str) -> WeightedExportTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExportTier) -> None:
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

    def list(self) -> list[WeightedExportTier]:
        out: list[WeightedExportTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_export_tier_store() -> WeightedExportTierStore:
    return MemoryWeightedExportTierStore(items={}, order=[])


@dataclass
class CachedWeightedExportTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExportTierStore
    entries: dict[str, WeightedExportTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExportTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExportTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExportTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExportTier]:
        return self.inner.list()


def new_cached_weighted_export_tier_store(
    inner: MemoryWeightedExportTierStore,
    ttl: int,
    clock: Clock,
) -> WeightedExportTierStore:
    return CachedWeightedExportTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExportTierQuery:
    """Selects weighted export tiers. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExportTier) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExportTier]) -> list[WeightedExportTier]:
        matched: list[WeightedExportTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_export_tiers(
    store: WeightedExportTierStore,
    query: WeightedExportTierQuery,
) -> list[WeightedExportTier]:
    return query.apply(store.list())


@dataclass
class WeightedExportTierReport:
    """Totals of weighted export tiers by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_weighted_export_tier_report(
    title: str,
    items: list[WeightedExportTier],
    clock: Clock,
) -> WeightedExportTierReport:
    groups: dict[str, list[WeightedExportTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedExportTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return WeightedExportTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedExportTierDesk:
    """Moves weighted export tiers through their life cycle and keeps a journal of what it did."""

    store: WeightedExportTierStore
    validator: WeightedExportTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExportTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExportTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_weighted_export_tier_desk(store: WeightedExportTierStore, clock: Clock) -> WeightedExportTierDesk:
    return WeightedExportTierDesk(
        store=store,
        validator=default_weighted_export_tier_validator(),
        clock=clock,
        journal=[],
    )


def merge_weighted_export_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_export_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_weighted_export_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-export-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
