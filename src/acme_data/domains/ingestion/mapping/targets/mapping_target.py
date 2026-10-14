"""Mapping targets: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingTargetStatus(StrEnum):
    """Where a mapping target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingTarget:
    """The record of a mapping target and its current status."""

    code: str
    title: str
    owner_team: str
    locale: str
    accuracy: float
    reviewer: str
    starts_at: int
    expires_at: int
    summary: str
    priority: int
    status: MappingTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingTargetStatus) -> bool:
        match self.status:
            case MappingTargetStatus.PROPOSED:
                return next_ == MappingTargetStatus.WITHDRAWN
            case MappingTargetStatus.APPROVED:
                match next_:
                    case MappingTargetStatus.REJECTED | MappingTargetStatus.WITHDRAWN:
                        return True
                return False
            case MappingTargetStatus.REJECTED:
                match next_:
                    case MappingTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MappingTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'mapping target'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.starts_at), 2)

    def copy(self) -> MappingTarget:
        return MappingTarget(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            locale=self.locale,
            accuracy=self.accuracy,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            expires_at=self.expires_at,
            summary=self.summary,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_mapping_target(code: str, title: str) -> MappingTarget:
    """Starts a mapping target in status proposed."""
    return MappingTarget(
        code=code,
        title=title,
        owner_team="",
        locale="",
        accuracy=0.0,
        reviewer="",
        starts_at=0,
        expires_at=0,
        summary="",
        priority=0,
        status=MappingTargetStatus.PROPOSED,
    )


class MappingTargetRule(Protocol):
    """A rule a mapping target must pass. Check returns its problems, or none."""

    def check(self, item: MappingTarget) -> list[str]: ...


@dataclass
class MappingTargetStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingTarget) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingTargetOwnerTeamLengthRule:
    max_length: int

    def check(self, item: MappingTarget) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingTargetAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: MappingTarget) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingTargetValidator:
    """Runs every rule of a mapping target."""

    rules: list[MappingTargetRule]

    def validate(self, item: MappingTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_target_validator() -> MappingTargetValidator:
    return MappingTargetValidator(
        rules=[MappingTargetStartsAtRangeRule(min=16, max=32), MappingTargetOwnerTeamLengthRule(max_length=255), MappingTargetAccuracyRangeRule(min=3.7, max=2440.1)],
    )


class MappingTargetStore(Protocol):
    """Keeps mapping targets by code."""

    def find(self, code: str) -> MappingTarget | None: ...

    def save(self, item: MappingTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingTarget]: ...


@dataclass
class MemoryMappingTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingTarget]
    order: list[str]

    def find(self, code: str) -> MappingTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingTarget) -> None:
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

    def list(self) -> list[MappingTarget]:
        out: list[MappingTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_target_store() -> MappingTargetStore:
    return MemoryMappingTargetStore(items={}, order=[])


@dataclass
class CachedMappingTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingTargetStore
    entries: dict[str, MappingTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingTarget]:
        return self.inner.list()


def new_cached_mapping_target_store(inner: MemoryMappingTargetStore, ttl: int, clock: Clock) -> MappingTargetStore:
    return CachedMappingTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingTargetQuery:
    """Selects mapping targets. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingTarget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingTarget]) -> list[MappingTarget]:
        matched: list[MappingTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_targets(store: MappingTargetStore, query: MappingTargetQuery) -> list[MappingTarget]:
    return query.apply(store.list())


@dataclass
class MappingTargetReport:
    """Totals of mapping targets by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_mapping_target_report(title: str, items: list[MappingTarget], clock: Clock) -> MappingTargetReport:
    groups: dict[str, list[MappingTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return MappingTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingTargetDesk:
    """Moves mapping targets through their life cycle and keeps a journal of what it did."""

    store: MappingTargetStore
    validator: MappingTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping target {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_mapping_target_desk(store: MappingTargetStore, clock: Clock) -> MappingTargetDesk:
    return MappingTargetDesk(store=store, validator=default_mapping_target_validator(), clock=clock, journal=[])


def mapping_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def mapping_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89959.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89959.0:
            break
        spent += amount
        accepted += 1
    return accepted


def mapping_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
