"""Capped storage tier manifests: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.proposal.adaptive_budget_proposal import (
    normalize_adaptive_budget_proposal_code,
)
from acme_data.domains.costops.budget.proposal.rolling_budget_cycle import RollingBudgetCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedStorageTierManifestStatus(StrEnum):
    """Where a capped storage tier manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedStorageTierManifest:
    """A capped storage tier manifest. Its code is unique within a tenant."""

    code: str
    label: str
    created_at: int
    owner_id: str
    job_id: str
    description: str
    reviewer: str
    sample_rate: float
    column: str
    status: CappedStorageTierManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStorageTierManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedStorageTierManifestStatus) -> bool:
        match self.status:
            case CappedStorageTierManifestStatus.PROPOSED:
                return next_ == CappedStorageTierManifestStatus.WITHDRAWN
            case CappedStorageTierManifestStatus.APPROVED:
                match next_:
                    case CappedStorageTierManifestStatus.REJECTED | CappedStorageTierManifestStatus.WITHDRAWN:
                        return True
                return False
            case CappedStorageTierManifestStatus.REJECTED:
                return next_ == CappedStorageTierManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedStorageTierManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped storage tier manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped storage tier manifest'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.created_at) - self.sample_rate, 2)

    def copy(self) -> CappedStorageTierManifest:
        return CappedStorageTierManifest(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            owner_id=self.owner_id,
            job_id=self.job_id,
            description=self.description,
            reviewer=self.reviewer,
            sample_rate=self.sample_rate,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_storage_tier_manifest(code: str, label: str) -> CappedStorageTierManifest:
    """Starts a capped storage tier manifest in status proposed."""
    return CappedStorageTierManifest(
        code=code,
        label=label,
        created_at=0,
        owner_id="",
        job_id="",
        description="",
        reviewer="",
        sample_rate=0.0,
        column="",
        status=CappedStorageTierManifestStatus.PROPOSED,
    )


class CappedStorageTierManifestRule(Protocol):
    """A rule a capped storage tier manifest must pass. Check returns its problems, or none."""

    def check(self, item: CappedStorageTierManifest) -> list[str]: ...


@dataclass
class CappedStorageTierManifestCodePrefixRule:
    prefix: str

    def check(self, item: CappedStorageTierManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedStorageTierManifestRequiredJobIdRule:
    message: str

    def check(self, item: CappedStorageTierManifest) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStorageTierManifestJobIdLengthRule:
    max_length: int

    def check(self, item: CappedStorageTierManifest) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStorageTierManifestRequiredCodeRule:
    message: str

    def check(self, item: CappedStorageTierManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStorageTierManifestLabelLengthRule:
    max_length: int

    def check(self, item: CappedStorageTierManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStorageTierManifestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedStorageTierManifest) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedStorageTierManifestValidator:
    """Runs every rule of a capped storage tier manifest."""

    rules: list[CappedStorageTierManifestRule]

    def validate(self, item: CappedStorageTierManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedStorageTierManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStorageTierManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_storage_tier_manifest_validator() -> CappedStorageTierManifestValidator:
    return CappedStorageTierManifestValidator(
        rules=[CappedStorageTierManifestCodePrefixRule(prefix="Q"), CappedStorageTierManifestRequiredJobIdRule(message="capped storage tier manifest needs an entry"), CappedStorageTierManifestJobIdLengthRule(max_length=80), CappedStorageTierManifestRequiredCodeRule(message="capped storage tier manifest needs a value"), CappedStorageTierManifestLabelLengthRule(max_length=32), CappedStorageTierManifestCreatedAtRangeRule(min=80, max=255)],
    )


class CappedStorageTierManifestStore(Protocol):
    """Keeps capped storage tier manifests by code."""

    def find(self, code: str) -> CappedStorageTierManifest | None: ...

    def save(self, item: CappedStorageTierManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStorageTierManifest]: ...


@dataclass
class MemoryCappedStorageTierManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStorageTierManifest]
    order: list[str]

    def find(self, code: str) -> CappedStorageTierManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStorageTierManifest) -> None:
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

    def list(self) -> list[CappedStorageTierManifest]:
        out: list[CappedStorageTierManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_storage_tier_manifest_store() -> CappedStorageTierManifestStore:
    return MemoryCappedStorageTierManifestStore(items={}, order=[])


@dataclass
class CachedCappedStorageTierManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStorageTierManifestStore
    entries: dict[str, CappedStorageTierManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStorageTierManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStorageTierManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStorageTierManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStorageTierManifest]:
        return self.inner.list()


def new_cached_capped_storage_tier_manifest_store(
    inner: MemoryCappedStorageTierManifestStore,
    ttl: int,
    clock: Clock,
) -> CappedStorageTierManifestStore:
    return CachedCappedStorageTierManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStorageTierManifestQuery:
    """Selects capped storage tier manifests. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStorageTierManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStorageTierManifest]) -> list[CappedStorageTierManifest]:
        matched: list[CappedStorageTierManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_storage_tier_manifests(
    store: CappedStorageTierManifestStore,
    query: CappedStorageTierManifestQuery,
) -> list[CappedStorageTierManifest]:
    return query.apply(store.list())


@dataclass
class CappedStorageTierManifestView:
    """How screens and exports show a capped storage tier manifest."""

    code: str
    label: str
    created_at: str
    owner_id: str
    job_id: str
    description: str
    reviewer: str
    sample_rate: str
    column: str
    status_label: str


def to_capped_storage_tier_manifest_view(item: CappedStorageTierManifest) -> CappedStorageTierManifestView:
    return CappedStorageTierManifestView(
        code=item.code,
        label=item.label,
        created_at=str(item.created_at),
        owner_id=item.owner_id,
        job_id=item.job_id,
        description=truncate(item.description, 40),
        reviewer=item.reviewer,
        sample_rate=format(item.sample_rate, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_capped_storage_tier_manifest_views(
    items: list[CappedStorageTierManifest],
) -> list[CappedStorageTierManifestView]:
    views: list[CappedStorageTierManifestView] = []
    for item in items:
        views.append(to_capped_storage_tier_manifest_view(item))
    return views


def sum_capped_storage_tier_manifest_view(view: CappedStorageTierManifestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_created_at) + parsed_sample_rate


@dataclass
class CappedStorageTierManifestReport:
    """Totals of capped storage tier manifests by label."""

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


def build_capped_storage_tier_manifest_report(
    title: str,
    items: list[CappedStorageTierManifest],
    clock: Clock,
) -> CappedStorageTierManifestReport:
    groups: dict[str, list[CappedStorageTierManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedStorageTierManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return CappedStorageTierManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_storage_tier_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88461.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88461.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_storage_tier_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_budget_cycles_for_manifest(items: list[RollingBudgetCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_storage_tier_manifests_from_cycle(
    items: list[RollingBudgetCycle],
) -> list[CappedStorageTierManifest]:
    out: list[CappedStorageTierManifest] = []
    for item in items:
        derived = new_capped_storage_tier_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_capped_storage_tier_manifest(item: CappedStorageTierManifest) -> str:
    return normalize_adaptive_budget_proposal_code(item.code)
