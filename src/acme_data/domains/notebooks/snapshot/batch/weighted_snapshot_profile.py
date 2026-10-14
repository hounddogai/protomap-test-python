"""Weighted snapshot profiles: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.estimate.batched_export_ledger import BatchedExportLedger
from acme_data.domains.notebooks.export_item.estimate.strict_export_metric import strict_export_metric_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedSnapshotProfileStatus(StrEnum):
    """Where a weighted snapshot profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedSnapshotProfile:
    """One weighted snapshot profile, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    schema_version: int
    name: str
    attributes: dict[str, str]
    status: WeightedSnapshotProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSnapshotProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedSnapshotProfileStatus) -> bool:
        match self.status:
            case WeightedSnapshotProfileStatus.PROPOSED:
                match next_:
                    case WeightedSnapshotProfileStatus.APPROVED | WeightedSnapshotProfileStatus.REJECTED:
                        return True
                return False
            case WeightedSnapshotProfileStatus.APPROVED:
                match next_:
                    case WeightedSnapshotProfileStatus.WITHDRAWN:
                        return True
                return False
            case WeightedSnapshotProfileStatus.REJECTED:
                match next_:
                    case WeightedSnapshotProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedSnapshotProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted snapshot profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.floor_value - float(self.schema_version), 2)

    def copy(self) -> WeightedSnapshotProfile:
        return WeightedSnapshotProfile(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            schema_version=self.schema_version,
            name=self.name,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_snapshot_profile(code: str, title: str) -> WeightedSnapshotProfile:
    """Starts a weighted snapshot profile in status proposed."""
    return WeightedSnapshotProfile(
        code=code,
        title=title,
        floor_value=0.0,
        schema_version=0,
        name="",
        attributes={},
        status=WeightedSnapshotProfileStatus.PROPOSED,
    )


class WeightedSnapshotProfileRule(Protocol):
    """A rule a weighted snapshot profile must pass. Check returns its problems, or none."""

    def check(self, item: WeightedSnapshotProfile) -> list[str]: ...


@dataclass
class WeightedSnapshotProfileRequiredNameRule:
    message: str

    def check(self, item: WeightedSnapshotProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSnapshotProfileTitleLengthRule:
    max_length: int

    def check(self, item: WeightedSnapshotProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSnapshotProfileFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: WeightedSnapshotProfile) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class WeightedSnapshotProfileAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedSnapshotProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class WeightedSnapshotProfileRequiredCodeRule:
    message: str

    def check(self, item: WeightedSnapshotProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSnapshotProfileNameLengthRule:
    max_length: int

    def check(self, item: WeightedSnapshotProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSnapshotProfileValidator:
    """Runs every rule of a weighted snapshot profile."""

    rules: list[WeightedSnapshotProfileRule]

    def validate(self, item: WeightedSnapshotProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedSnapshotProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedSnapshotProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_snapshot_profile_validator() -> WeightedSnapshotProfileValidator:
    return WeightedSnapshotProfileValidator(
        rules=[WeightedSnapshotProfileRequiredNameRule(message="weighted snapshot profile needs a value"), WeightedSnapshotProfileTitleLengthRule(max_length=16), WeightedSnapshotProfileFloorValueRangeRule(min=4.4, max=1914.1), WeightedSnapshotProfileAllowedNameRule(allowed=[]), WeightedSnapshotProfileRequiredCodeRule(message="weighted snapshot profile needs a value"), WeightedSnapshotProfileNameLengthRule(max_length=32)],
    )


class WeightedSnapshotProfileStore(Protocol):
    """Keeps weighted snapshot profiles by code."""

    def find(self, code: str) -> WeightedSnapshotProfile | None: ...

    def save(self, item: WeightedSnapshotProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedSnapshotProfile]: ...


@dataclass
class MemoryWeightedSnapshotProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedSnapshotProfile]
    order: list[str]

    def find(self, code: str) -> WeightedSnapshotProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedSnapshotProfile) -> None:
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

    def list(self) -> list[WeightedSnapshotProfile]:
        out: list[WeightedSnapshotProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_snapshot_profile_store() -> WeightedSnapshotProfileStore:
    return MemoryWeightedSnapshotProfileStore(items={}, order=[])


@dataclass
class CachedWeightedSnapshotProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedSnapshotProfileStore
    entries: dict[str, WeightedSnapshotProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedSnapshotProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedSnapshotProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedSnapshotProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedSnapshotProfile]:
        return self.inner.list()


def new_cached_weighted_snapshot_profile_store(
    inner: MemoryWeightedSnapshotProfileStore,
    ttl: int,
    clock: Clock,
) -> WeightedSnapshotProfileStore:
    return CachedWeightedSnapshotProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedSnapshotProfileQuery:
    """Selects weighted snapshot profiles. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedSnapshotProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedSnapshotProfile]) -> list[WeightedSnapshotProfile]:
        matched: list[WeightedSnapshotProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_snapshot_profiles(
    store: WeightedSnapshotProfileStore,
    query: WeightedSnapshotProfileQuery,
) -> list[WeightedSnapshotProfile]:
    return query.apply(store.list())


@dataclass
class WeightedSnapshotProfileView:
    """How screens and exports show a weighted snapshot profile."""

    code: str
    title: str
    floor_value: str
    schema_version_text: str
    name: str
    status_label: str


def to_weighted_snapshot_profile_view(item: WeightedSnapshotProfile) -> WeightedSnapshotProfileView:
    return WeightedSnapshotProfileView(
        code=truncate(item.code, 40),
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        schema_version_text=str(item.schema_version),
        name=truncate(item.name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_snapshot_profile_views(items: list[WeightedSnapshotProfile]) -> list[WeightedSnapshotProfileView]:
    views: list[WeightedSnapshotProfileView] = []
    for item in items:
        views.append(to_weighted_snapshot_profile_view(item))
    return views


def sum_weighted_snapshot_profile_view(view: WeightedSnapshotProfileView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_floor_value + float(parsed_schema_version)


@dataclass
class WeightedSnapshotProfileReport:
    """Totals of weighted snapshot profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_weighted_snapshot_profile_report(
    title: str,
    items: list[WeightedSnapshotProfile],
    clock: Clock,
) -> WeightedSnapshotProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedSnapshotProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedSnapshotProfileManager:
    """Moves weighted snapshot profiles through their life cycle and keeps a journal of what it did."""

    store: WeightedSnapshotProfileStore
    validator: WeightedSnapshotProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted snapshot profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedSnapshotProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted snapshot profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedSnapshotProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_weighted_snapshot_profile_manager(
    store: WeightedSnapshotProfileStore,
    clock: Clock,
) -> WeightedSnapshotProfileManager:
    return WeightedSnapshotProfileManager(
        store=store,
        validator=default_weighted_snapshot_profile_validator(),
        clock=clock,
        journal=[],
    )


def weighted_snapshot_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92740.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92740.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_snapshot_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_export_ledgers_for_profile(items: list[BatchedExportLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_snapshot_profiles_from_ledger(
    items: list[BatchedExportLedger],
) -> list[WeightedSnapshotProfile]:
    out: list[WeightedSnapshotProfile] = []
    for item in items:
        derived = new_weighted_snapshot_profile(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_weighted_snapshot_profile(item: WeightedSnapshotProfile) -> str:
    return strict_export_metric_bucket(item.weighted_exposure())
