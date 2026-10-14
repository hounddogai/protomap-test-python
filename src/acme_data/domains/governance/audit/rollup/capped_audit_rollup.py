"""Capped audit rollups: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_template.purpose_bundle import PurposeBundle
from acme_data.domains.governance.purpose.purpose_template.weighted_purpose_profile import (
    normalize_weighted_purpose_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAuditRollupStatus(StrEnum):
    """Where a capped audit rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedAuditRollup:
    """A capped audit rollup as the audit team keeps it."""

    code: str
    label: str
    cost: float
    unit: str
    tags: list[str]
    dataset_id: str
    ceiling: float
    budget: float
    floor_value: float
    currency: str
    active: bool
    status: CappedAuditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAuditRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedAuditRollupStatus) -> bool:
        match self.status:
            case CappedAuditRollupStatus.PLANNED:
                match next_:
                    case CappedAuditRollupStatus.CANCELLED:
                        return True
                return False
            case CappedAuditRollupStatus.SCHEDULED:
                return next_ == CappedAuditRollupStatus.IN_PROGRESS
            case CappedAuditRollupStatus.IN_PROGRESS:
                match next_:
                    case CappedAuditRollupStatus.CANCELLED:
                        return True
                return False
            case CappedAuditRollupStatus.COMPLETED:
                match next_:
                    case CappedAuditRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAuditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped audit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped audit rollup'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(self.floor_value * self.budget, 2)

    def copy(self) -> CappedAuditRollup:
        return CappedAuditRollup(
            code=self.code,
            label=self.label,
            cost=self.cost,
            unit=self.unit,
            tags=self.tags,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            budget=self.budget,
            floor_value=self.floor_value,
            currency=self.currency,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_audit_rollup(code: str, label: str) -> CappedAuditRollup:
    """Starts a capped audit rollup in status planned."""
    return CappedAuditRollup(
        code=code,
        label=label,
        cost=0.0,
        unit="",
        tags=[],
        dataset_id="",
        ceiling=0.0,
        budget=0.0,
        floor_value=0.0,
        currency="",
        active=False,
        status=CappedAuditRollupStatus.PLANNED,
    )


class CappedAuditRollupRule(Protocol):
    """A rule a capped audit rollup must pass. Check returns its problems, or none."""

    def check(self, item: CappedAuditRollup) -> list[str]: ...


@dataclass
class CappedAuditRollupActiveGuardRule:
    limit: float

    def check(self, item: CappedAuditRollup) -> list[str]:
        if item.active and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while active"]
        return []


@dataclass
class CappedAuditRollupRequiredLabelRule:
    message: str

    def check(self, item: CappedAuditRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAuditRollupRequiredUnitRule:
    message: str

    def check(self, item: CappedAuditRollup) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAuditRollupAllowedUnitRule:
    allowed: list[str]

    def check(self, item: CappedAuditRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is stale"]
        return []


@dataclass
class CappedAuditRollupValidator:
    """Runs every rule of a capped audit rollup."""

    rules: list[CappedAuditRollupRule]

    def validate(self, item: CappedAuditRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedAuditRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAuditRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_audit_rollup_validator() -> CappedAuditRollupValidator:
    return CappedAuditRollupValidator(
        rules=[CappedAuditRollupActiveGuardRule(limit=5.6), CappedAuditRollupRequiredLabelRule(message="capped audit rollup needs a value"), CappedAuditRollupRequiredUnitRule(message="capped audit rollup needs this field"), CappedAuditRollupAllowedUnitRule(allowed=[])],
    )


class CappedAuditRollupStore(Protocol):
    """Keeps capped audit rollups by code."""

    def find(self, code: str) -> CappedAuditRollup | None: ...

    def save(self, item: CappedAuditRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAuditRollup]: ...


@dataclass
class MemoryCappedAuditRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAuditRollup]
    order: list[str]

    def find(self, code: str) -> CappedAuditRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAuditRollup) -> None:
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

    def list(self) -> list[CappedAuditRollup]:
        out: list[CappedAuditRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_audit_rollup_store() -> CappedAuditRollupStore:
    return MemoryCappedAuditRollupStore(items={}, order=[])


@dataclass
class CachedCappedAuditRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAuditRollupStore
    entries: dict[str, CappedAuditRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAuditRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAuditRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAuditRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAuditRollup]:
        return self.inner.list()


def new_cached_capped_audit_rollup_store(
    inner: MemoryCappedAuditRollupStore,
    ttl: int,
    clock: Clock,
) -> CappedAuditRollupStore:
    return CachedCappedAuditRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedAuditRollupQuery:
    """Selects capped audit rollups. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAuditRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAuditRollup]) -> list[CappedAuditRollup]:
        matched: list[CappedAuditRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_audit_rollups(
    store: CappedAuditRollupStore,
    query: CappedAuditRollupQuery,
) -> list[CappedAuditRollup]:
    return query.apply(store.list())


@dataclass
class CappedAuditRollupReport:
    """Totals of capped audit rollups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_capped_audit_rollup_report(
    title: str,
    items: list[CappedAuditRollup],
    clock: Clock,
) -> CappedAuditRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CappedAuditRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedAuditRollupCoordinator:
    """Moves capped audit rollups through their life cycle and keeps a journal of what it did."""

    store: CappedAuditRollupStore
    validator: CappedAuditRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped audit rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedAuditRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped audit rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedAuditRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_capped_audit_rollup_coordinator(
    store: CappedAuditRollupStore,
    clock: Clock,
) -> CappedAuditRollupCoordinator:
    return CappedAuditRollupCoordinator(
        store=store,
        validator=default_capped_audit_rollup_validator(),
        clock=clock,
        journal=[],
    )


def normalize_capped_audit_rollup_code(code: str) -> str:
    """Puts a capped audit rollup code in its canonical CAR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CAR-"):
        return clean
    return f"CAR-{clean.replace(' ', '-')}"


def capped_audit_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def capped_audit_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_capped_audit_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_purpose_bundles_for_rollup(items: list[PurposeBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_capped_audit_rollups_from_bundle(items: list[PurposeBundle]) -> list[CappedAuditRollup]:
    out: list[CappedAuditRollup] = []
    for item in items:
        derived = new_capped_audit_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_capped_audit_rollup(item: CappedAuditRollup) -> str:
    return normalize_weighted_purpose_profile_code(item.code)
