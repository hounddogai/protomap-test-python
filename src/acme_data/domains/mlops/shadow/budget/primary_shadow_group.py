"""Primary shadow groups: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryShadowGroupStatus(StrEnum):
    """Where a primary shadow group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryShadowGroup:
    """One primary shadow group, with what the planners need to act on it."""

    code: str
    label: str
    contact_email: str
    summary: str
    visible: bool
    created_at: int
    quantity: int
    partition: str
    status: PrimaryShadowGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryShadowGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryShadowGroupStatus) -> bool:
        match self.status:
            case PrimaryShadowGroupStatus.OPEN:
                return next_ == PrimaryShadowGroupStatus.RESOLVED
            case PrimaryShadowGroupStatus.IN_REVIEW:
                return next_ == PrimaryShadowGroupStatus.RESOLVED or next_ == PrimaryShadowGroupStatus.ARCHIVED
            case PrimaryShadowGroupStatus.RESOLVED:
                match next_:
                    case PrimaryShadowGroupStatus.REOPENED | PrimaryShadowGroupStatus.ARCHIVED:
                        return True
                return False
            case PrimaryShadowGroupStatus.REOPENED:
                match next_:
                    case PrimaryShadowGroupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryShadowGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary shadow group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary shadow group'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * float(self.created_at), 2)

    def copy(self) -> PrimaryShadowGroup:
        return PrimaryShadowGroup(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            summary=self.summary,
            visible=self.visible,
            created_at=self.created_at,
            quantity=self.quantity,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_shadow_group(code: str, label: str) -> PrimaryShadowGroup:
    """Starts a primary shadow group in status open."""
    return PrimaryShadowGroup(
        code=code,
        label=label,
        contact_email="",
        summary="",
        visible=False,
        created_at=0,
        quantity=0,
        partition="",
        status=PrimaryShadowGroupStatus.OPEN,
    )


class PrimaryShadowGroupRule(Protocol):
    """A rule a primary shadow group must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryShadowGroup) -> list[str]: ...


@dataclass
class PrimaryShadowGroupSummaryLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowGroup) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowGroupCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowGroupVisibleGuardRule:
    limit: int

    def check(self, item: PrimaryShadowGroup) -> list[str]:
        if item.visible and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class PrimaryShadowGroupLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowGroupRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryShadowGroup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowGroupValidator:
    """Runs every rule of a primary shadow group."""

    rules: list[PrimaryShadowGroupRule]

    def validate(self, item: PrimaryShadowGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryShadowGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryShadowGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_shadow_group_validator() -> PrimaryShadowGroupValidator:
    return PrimaryShadowGroupValidator(
        rules=[PrimaryShadowGroupSummaryLengthRule(max_length=80), PrimaryShadowGroupCodeLengthRule(max_length=255), PrimaryShadowGroupVisibleGuardRule(limit=255), PrimaryShadowGroupLabelLengthRule(max_length=86400), PrimaryShadowGroupRequiredSummaryRule(message="primary shadow group needs this field")],
    )


class PrimaryShadowGroupStore(Protocol):
    """Keeps primary shadow groups by code."""

    def find(self, code: str) -> PrimaryShadowGroup | None: ...

    def save(self, item: PrimaryShadowGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryShadowGroup]: ...


@dataclass
class MemoryPrimaryShadowGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryShadowGroup]
    order: list[str]

    def find(self, code: str) -> PrimaryShadowGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryShadowGroup) -> None:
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

    def list(self) -> list[PrimaryShadowGroup]:
        out: list[PrimaryShadowGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_shadow_group_store() -> PrimaryShadowGroupStore:
    return MemoryPrimaryShadowGroupStore(items={}, order=[])


@dataclass
class CachedPrimaryShadowGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryShadowGroupStore
    entries: dict[str, PrimaryShadowGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryShadowGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryShadowGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryShadowGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryShadowGroup]:
        return self.inner.list()


def new_cached_primary_shadow_group_store(
    inner: MemoryPrimaryShadowGroupStore,
    ttl: int,
    clock: Clock,
) -> PrimaryShadowGroupStore:
    return CachedPrimaryShadowGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryShadowGroupQuery:
    """Selects primary shadow groups. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryShadowGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryShadowGroup]) -> list[PrimaryShadowGroup]:
        matched: list[PrimaryShadowGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_shadow_groups(
    store: PrimaryShadowGroupStore,
    query: PrimaryShadowGroupQuery,
) -> list[PrimaryShadowGroup]:
    return query.apply(store.list())


class PrimaryShadowGroupFactor(Protocol):
    """One step of the primary shadow group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryShadowGroup, value: float) -> float: ...


@dataclass
class LabelPrimaryShadowGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryShadowGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryShadowGroupQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: PrimaryShadowGroup, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredPrimaryShadowGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryShadowGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryShadowGroupEngine:
    """Runs the primary shadow group steps in order and keeps a trace of each."""

    steps: list[PrimaryShadowGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryShadowGroup) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryShadowGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_shadow_group_engine() -> PrimaryShadowGroupEngine:
    return PrimaryShadowGroupEngine(
        steps=[LabelPrimaryShadowGroupAdjuster(factors={"south": 1.1}), PrimaryShadowGroupQuantityOffsetAdjuster(weight=0.56), TieredPrimaryShadowGroupAdjuster(bounds=[5016.0, 5665.0, 9986.0], rates=[1.0, 1.0, 0.98])],
        trace=[],
        floor=0.4,
        ceiling=84156.8,
    )


@dataclass
class PrimaryShadowGroupReport:
    """Totals of primary shadow groups by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_primary_shadow_group_report(
    title: str,
    items: list[PrimaryShadowGroup],
    clock: Clock,
) -> PrimaryShadowGroupReport:
    groups: dict[str, list[PrimaryShadowGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryShadowGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return PrimaryShadowGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryShadowGroupManager:
    """Moves primary shadow groups through their life cycle and keeps a journal of what it did."""

    store: PrimaryShadowGroupStore
    validator: PrimaryShadowGroupValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryShadowGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow group {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryShadowGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryShadowGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_primary_shadow_group_manager(store: PrimaryShadowGroupStore, clock: Clock) -> PrimaryShadowGroupManager:
    return PrimaryShadowGroupManager(
        store=store,
        validator=default_primary_shadow_group_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_shadow_group_engine(),
    )


def merge_primary_shadow_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_shadow_group_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_shadow_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
