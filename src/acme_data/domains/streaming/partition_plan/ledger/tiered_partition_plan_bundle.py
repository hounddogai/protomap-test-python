"""Tiered partition plan bundles: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.snapshot.rolling_dead_letter_snapshot import (
    RollingDeadLetterSnapshot,
    normalize_rolling_dead_letter_snapshot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredPartitionPlanBundleStatus(StrEnum):
    """Where a tiered partition plan bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredPartitionPlanBundle:
    """A tiered partition plan bundle. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    sequence: int
    updated_at: int
    cost: float
    owner_team: str
    status: TieredPartitionPlanBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPartitionPlanBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredPartitionPlanBundleStatus) -> bool:
        match self.status:
            case TieredPartitionPlanBundleStatus.PROPOSED:
                return next_ == TieredPartitionPlanBundleStatus.REJECTED or next_ == TieredPartitionPlanBundleStatus.WITHDRAWN
            case TieredPartitionPlanBundleStatus.APPROVED:
                match next_:
                    case TieredPartitionPlanBundleStatus.REJECTED:
                        return True
                return False
            case TieredPartitionPlanBundleStatus.REJECTED:
                match next_:
                    case TieredPartitionPlanBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredPartitionPlanBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered partition plan bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered partition plan bundle'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.sequence) - self.cost, 2)

    def copy(self) -> TieredPartitionPlanBundle:
        return TieredPartitionPlanBundle(
            code=self.code,
            label=self.label,
            active=self.active,
            sequence=self.sequence,
            updated_at=self.updated_at,
            cost=self.cost,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_partition_plan_bundle(code: str, label: str) -> TieredPartitionPlanBundle:
    """Starts a tiered partition plan bundle in status proposed."""
    return TieredPartitionPlanBundle(
        code=code,
        label=label,
        active=False,
        sequence=0,
        updated_at=0,
        cost=0.0,
        owner_team="",
        status=TieredPartitionPlanBundleStatus.PROPOSED,
    )


class TieredPartitionPlanBundleRule(Protocol):
    """A rule a tiered partition plan bundle must pass. Check returns its problems, or none."""

    def check(self, item: TieredPartitionPlanBundle) -> list[str]: ...


@dataclass
class TieredPartitionPlanBundleRequiredOwnerTeamRule:
    message: str

    def check(self, item: TieredPartitionPlanBundle) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPartitionPlanBundleActiveGuardRule:
    limit: int

    def check(self, item: TieredPartitionPlanBundle) -> list[str]:
        if item.active and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while active"]
        return []


@dataclass
class TieredPartitionPlanBundleRequiredCodeRule:
    message: str

    def check(self, item: TieredPartitionPlanBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPartitionPlanBundleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanBundle) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanBundleCodeLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanBundleValidator:
    """Runs every rule of a tiered partition plan bundle."""

    rules: list[TieredPartitionPlanBundleRule]

    def validate(self, item: TieredPartitionPlanBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredPartitionPlanBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPartitionPlanBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_partition_plan_bundle_validator() -> TieredPartitionPlanBundleValidator:
    return TieredPartitionPlanBundleValidator(
        rules=[TieredPartitionPlanBundleRequiredOwnerTeamRule(message="tiered partition plan bundle needs this field"), TieredPartitionPlanBundleActiveGuardRule(limit=120), TieredPartitionPlanBundleRequiredCodeRule(message="tiered partition plan bundle needs this field"), TieredPartitionPlanBundleOwnerTeamLengthRule(max_length=3600), TieredPartitionPlanBundleCodeLengthRule(max_length=32)],
    )


class TieredPartitionPlanBundleStore(Protocol):
    """Keeps tiered partition plan bundles by code."""

    def find(self, code: str) -> TieredPartitionPlanBundle | None: ...

    def save(self, item: TieredPartitionPlanBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredPartitionPlanBundle]: ...


@dataclass
class MemoryTieredPartitionPlanBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredPartitionPlanBundle]
    order: list[str]

    def find(self, code: str) -> TieredPartitionPlanBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredPartitionPlanBundle) -> None:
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

    def list(self) -> list[TieredPartitionPlanBundle]:
        out: list[TieredPartitionPlanBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_partition_plan_bundle_store() -> TieredPartitionPlanBundleStore:
    return MemoryTieredPartitionPlanBundleStore(items={}, order=[])


@dataclass
class CachedTieredPartitionPlanBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredPartitionPlanBundleStore
    entries: dict[str, TieredPartitionPlanBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredPartitionPlanBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredPartitionPlanBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredPartitionPlanBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredPartitionPlanBundle]:
        return self.inner.list()


def new_cached_tiered_partition_plan_bundle_store(
    inner: MemoryTieredPartitionPlanBundleStore,
    ttl: int,
    clock: Clock,
) -> TieredPartitionPlanBundleStore:
    return CachedTieredPartitionPlanBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredPartitionPlanBundleQuery:
    """Selects tiered partition plan bundles. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredPartitionPlanBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredPartitionPlanBundle]) -> list[TieredPartitionPlanBundle]:
        matched: list[TieredPartitionPlanBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_partition_plan_bundles(
    store: TieredPartitionPlanBundleStore,
    query: TieredPartitionPlanBundleQuery,
) -> list[TieredPartitionPlanBundle]:
    return query.apply(store.list())


@dataclass
class TieredPartitionPlanBundleView:
    """How screens and exports show a tiered partition plan bundle."""

    code: str
    label: str
    active: str
    sequence: str
    updated_at: str
    cost_text: str
    owner_team_text: str
    status_label: str


def to_tiered_partition_plan_bundle_view(item: TieredPartitionPlanBundle) -> TieredPartitionPlanBundleView:
    return TieredPartitionPlanBundleView(
        code=item.code,
        label=item.label,
        active=f"{item.active}",
        sequence=str(item.sequence),
        updated_at=str(item.updated_at),
        cost_text=format(item.cost, ".2f"),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_partition_plan_bundle_views(
    items: list[TieredPartitionPlanBundle],
) -> list[TieredPartitionPlanBundleView]:
    views: list[TieredPartitionPlanBundleView] = []
    for item in items:
        views.append(to_tiered_partition_plan_bundle_view(item))
    return views


def sum_tiered_partition_plan_bundle_view(view: TieredPartitionPlanBundleView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_updated_at = int(view.updated_at)
    parsed_cost = float(view.cost_text)
    return float(parsed_sequence) + float(parsed_updated_at) + parsed_cost


@dataclass
class TieredPartitionPlanBundleReport:
    """Totals of tiered partition plan bundles by owner team."""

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


def build_tiered_partition_plan_bundle_report(
    title: str,
    items: list[TieredPartitionPlanBundle],
    clock: Clock,
) -> TieredPartitionPlanBundleReport:
    groups: dict[str, list[TieredPartitionPlanBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredPartitionPlanBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return TieredPartitionPlanBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredPartitionPlanBundleDesk:
    """Moves tiered partition plan bundles through their life cycle and keeps a journal of what it did."""

    store: TieredPartitionPlanBundleStore
    validator: TieredPartitionPlanBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredPartitionPlanBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredPartitionPlanBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_partition_plan_bundle_desk(
    store: TieredPartitionPlanBundleStore,
    clock: Clock,
) -> TieredPartitionPlanBundleDesk:
    return TieredPartitionPlanBundleDesk(
        store=store,
        validator=default_tiered_partition_plan_bundle_validator(),
        clock=clock,
        journal=[],
    )


def tiered_partition_plan_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_partition_plan_bundle(score: float) -> str:
    """Names the band a tiered partition plan bundle score falls in."""
    if score < 6.6:
        return "watch"
    if score < 28.8:
        return "low"
    if score < 41.3:
        return "medium"
    if score < 84.3:
        return "minimal"
    return "critical"


def merge_tiered_partition_plan_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_dead_letter_snapshots_for_bundle(items: list[RollingDeadLetterSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_partition_plan_bundles_from_snapshot(
    items: list[RollingDeadLetterSnapshot],
) -> list[TieredPartitionPlanBundle]:
    out: list[TieredPartitionPlanBundle] = []
    for item in items:
        derived = new_tiered_partition_plan_bundle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_tiered_partition_plan_bundle(item: TieredPartitionPlanBundle) -> str:
    return normalize_rolling_dead_letter_snapshot_code(item.code)
