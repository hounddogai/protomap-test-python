"""Legacy warehouse credit groups: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.tier_mapping.global_storage_tier_snapshot import (
    GlobalStorageTierSnapshot,
    global_storage_tier_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyWarehouseCreditGroupStatus(StrEnum):
    """Where a legacy warehouse credit group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyWarehouseCreditGroup:
    """One legacy warehouse credit group, with what the planners need to act on it."""

    code: str
    label: str
    feature_name: str
    sequence: int
    attributes: dict[str, str]
    name: str
    grace_days: int
    status: LegacyWarehouseCreditGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditGroupStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditGroupStatus.PLANNED:
                match next_:
                    case LegacyWarehouseCreditGroupStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyWarehouseCreditGroupStatus.SCHEDULED:
                return next_ == LegacyWarehouseCreditGroupStatus.IN_PROGRESS
            case LegacyWarehouseCreditGroupStatus.IN_PROGRESS:
                match next_:
                    case LegacyWarehouseCreditGroupStatus.COMPLETED:
                        return True
                return False
            case LegacyWarehouseCreditGroupStatus.COMPLETED:
                return next_ == LegacyWarehouseCreditGroupStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyWarehouseCreditGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.sequence) * float(self.grace_days), 2)

    def copy(self) -> LegacyWarehouseCreditGroup:
        return LegacyWarehouseCreditGroup(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            sequence=self.sequence,
            attributes=self.attributes,
            name=self.name,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_warehouse_credit_group(code: str, label: str) -> LegacyWarehouseCreditGroup:
    """Starts a legacy warehouse credit group in status planned."""
    return LegacyWarehouseCreditGroup(
        code=code,
        label=label,
        feature_name="",
        sequence=0,
        attributes={},
        name="",
        grace_days=0,
        status=LegacyWarehouseCreditGroupStatus.PLANNED,
    )


class LegacyWarehouseCreditGroupRule(Protocol):
    """A rule a legacy warehouse credit group must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditGroup) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditGroupSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyWarehouseCreditGroup) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyWarehouseCreditGroupNameLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditGroupLabelLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditGroupGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyWarehouseCreditGroup) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class LegacyWarehouseCreditGroupValidator:
    """Runs every rule of a legacy warehouse credit group."""

    rules: list[LegacyWarehouseCreditGroupRule]

    def validate(self, item: LegacyWarehouseCreditGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyWarehouseCreditGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_group_validator() -> LegacyWarehouseCreditGroupValidator:
    return LegacyWarehouseCreditGroupValidator(
        rules=[LegacyWarehouseCreditGroupSequenceRangeRule(min=32, max=80), LegacyWarehouseCreditGroupNameLengthRule(max_length=3600), LegacyWarehouseCreditGroupLabelLengthRule(max_length=120), LegacyWarehouseCreditGroupGraceDaysRangeRule(min=64, max=86400)],
    )


class LegacyWarehouseCreditGroupStore(Protocol):
    """Keeps legacy warehouse credit groups by code."""

    def find(self, code: str) -> LegacyWarehouseCreditGroup | None: ...

    def save(self, item: LegacyWarehouseCreditGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyWarehouseCreditGroup]: ...


@dataclass
class MemoryLegacyWarehouseCreditGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyWarehouseCreditGroup]
    order: list[str]

    def find(self, code: str) -> LegacyWarehouseCreditGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyWarehouseCreditGroup) -> None:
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

    def list(self) -> list[LegacyWarehouseCreditGroup]:
        out: list[LegacyWarehouseCreditGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_warehouse_credit_group_store() -> LegacyWarehouseCreditGroupStore:
    return MemoryLegacyWarehouseCreditGroupStore(items={}, order=[])


@dataclass
class CachedLegacyWarehouseCreditGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyWarehouseCreditGroupStore
    entries: dict[str, LegacyWarehouseCreditGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyWarehouseCreditGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyWarehouseCreditGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyWarehouseCreditGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyWarehouseCreditGroup]:
        return self.inner.list()


def new_cached_legacy_warehouse_credit_group_store(
    inner: MemoryLegacyWarehouseCreditGroupStore,
    ttl: int,
    clock: Clock,
) -> LegacyWarehouseCreditGroupStore:
    return CachedLegacyWarehouseCreditGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyWarehouseCreditGroupQuery:
    """Selects legacy warehouse credit groups. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyWarehouseCreditGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyWarehouseCreditGroup]) -> list[LegacyWarehouseCreditGroup]:
        matched: list[LegacyWarehouseCreditGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_warehouse_credit_groups(
    store: LegacyWarehouseCreditGroupStore,
    query: LegacyWarehouseCreditGroupQuery,
) -> list[LegacyWarehouseCreditGroup]:
    return query.apply(store.list())


@dataclass
class LegacyWarehouseCreditGroupView:
    """How screens and exports show a legacy warehouse credit group."""

    code_text: str
    label: str
    feature_name: str
    sequence: str
    name_text: str
    grace_days_text: str
    status_label: str


def to_legacy_warehouse_credit_group_view(item: LegacyWarehouseCreditGroup) -> LegacyWarehouseCreditGroupView:
    return LegacyWarehouseCreditGroupView(
        code_text=item.code,
        label=truncate(item.label, 64),
        feature_name=item.feature_name,
        sequence=str(item.sequence),
        name_text=item.name,
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_warehouse_credit_group_views(
    items: list[LegacyWarehouseCreditGroup],
) -> list[LegacyWarehouseCreditGroupView]:
    views: list[LegacyWarehouseCreditGroupView] = []
    for item in items:
        views.append(to_legacy_warehouse_credit_group_view(item))
    return views


def sum_legacy_warehouse_credit_group_view(view: LegacyWarehouseCreditGroupView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_sequence) + float(parsed_grace_days)


@dataclass
class LegacyWarehouseCreditGroupReport:
    """Totals of legacy warehouse credit groups by label."""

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


def build_legacy_warehouse_credit_group_report(
    title: str,
    items: list[LegacyWarehouseCreditGroup],
    clock: Clock,
) -> LegacyWarehouseCreditGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyWarehouseCreditGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyWarehouseCreditGroupCoordinator:
    """Moves legacy warehouse credit groups through their life cycle and keeps a journal of what it did."""

    store: LegacyWarehouseCreditGroupStore
    validator: LegacyWarehouseCreditGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit group {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyWarehouseCreditGroupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyWarehouseCreditGroupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_legacy_warehouse_credit_group_coordinator(
    store: LegacyWarehouseCreditGroupStore,
    clock: Clock,
) -> LegacyWarehouseCreditGroupCoordinator:
    return LegacyWarehouseCreditGroupCoordinator(
        store=store,
        validator=default_legacy_warehouse_credit_group_validator(),
        clock=clock,
        journal=[],
    )


def classify_legacy_warehouse_credit_group(score: float) -> str:
    """Names the band a legacy warehouse credit group score falls in."""
    if score < 12.6:
        return "low"
    if score < 24.6:
        return "watch"
    return "critical"


def legacy_warehouse_credit_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93211.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93211.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_warehouse_credit_group_code(code: str) -> str:
    """Puts a legacy warehouse credit group code in its canonical LWCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LWCG-"):
        return clean
    return f"LWCG-{clean.replace(' ', '-')}"


def legacy_warehouse_credit_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_global_storage_tier_snapshots_for_group(items: list[GlobalStorageTierSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_legacy_warehouse_credit_groups_from_snapshot(
    items: list[GlobalStorageTierSnapshot],
) -> list[LegacyWarehouseCreditGroup]:
    out: list[LegacyWarehouseCreditGroup] = []
    for item in items:
        derived = new_legacy_warehouse_credit_group(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_legacy_warehouse_credit_group(item: LegacyWarehouseCreditGroup) -> float:
    return global_storage_tier_snapshot_weight(9, True)
