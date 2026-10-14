"""Global purpose manifests: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.milestone.masking_rule_milestone import MaskingRuleMilestone
from acme_data.domains.governance.masking_rule.milestone.tiered_masking_rule_policy import (
    classify_tiered_masking_rule_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalPurposeManifestStatus(StrEnum):
    """Where a global purpose manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalPurposeManifest:
    """The record of a global purpose manifest and its current status."""

    code: str
    label: str
    ends_at: int
    approved: bool
    schema_version: int
    duration_minutes: int
    locale: str
    starts_at: int
    description: str
    row_count: int
    cost: float
    status: GlobalPurposeManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPurposeManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalPurposeManifestStatus) -> bool:
        match self.status:
            case GlobalPurposeManifestStatus.NEW:
                return next_ == GlobalPurposeManifestStatus.DONE or next_ == GlobalPurposeManifestStatus.FAILED
            case GlobalPurposeManifestStatus.QUEUED:
                match next_:
                    case GlobalPurposeManifestStatus.RUNNING:
                        return True
                return False
            case GlobalPurposeManifestStatus.RUNNING:
                return next_ == GlobalPurposeManifestStatus.FAILED
            case GlobalPurposeManifestStatus.DONE:
                return next_ == GlobalPurposeManifestStatus.FAILED
        return False

    def move_to(self, next_: GlobalPurposeManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global purpose manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'global purpose manifest'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.cost + float(self.schema_version), 2)

    def copy(self) -> GlobalPurposeManifest:
        return GlobalPurposeManifest(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            approved=self.approved,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            locale=self.locale,
            starts_at=self.starts_at,
            description=self.description,
            row_count=self.row_count,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_purpose_manifest(code: str, label: str) -> GlobalPurposeManifest:
    """Starts a global purpose manifest in status new."""
    return GlobalPurposeManifest(
        code=code,
        label=label,
        ends_at=0,
        approved=False,
        schema_version=0,
        duration_minutes=0,
        locale="",
        starts_at=0,
        description="",
        row_count=0,
        cost=0.0,
        status=GlobalPurposeManifestStatus.NEW,
    )


class GlobalPurposeManifestRule(Protocol):
    """A rule a global purpose manifest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalPurposeManifest) -> list[str]: ...


@dataclass
class GlobalPurposeManifestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalPurposeManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalPurposeManifestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalPurposeManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class GlobalPurposeManifestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalPurposeManifest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class GlobalPurposeManifestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalPurposeManifest) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class GlobalPurposeManifestLabelLengthRule:
    max_length: int

    def check(self, item: GlobalPurposeManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPurposeManifestWindowRule:
    max_span: int

    def check(self, item: GlobalPurposeManifest) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class GlobalPurposeManifestValidator:
    """Runs every rule of a global purpose manifest."""

    rules: list[GlobalPurposeManifestRule]

    def validate(self, item: GlobalPurposeManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalPurposeManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalPurposeManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_purpose_manifest_validator() -> GlobalPurposeManifestValidator:
    return GlobalPurposeManifestValidator(
        rules=[GlobalPurposeManifestCodePrefixRule(prefix="OPS"), GlobalPurposeManifestAllowedLabelRule(allowed=["primary", "primary"]), GlobalPurposeManifestSchemaVersionRangeRule(min=16, max=86400), GlobalPurposeManifestStartsAtRangeRule(min=80, max=86400), GlobalPurposeManifestLabelLengthRule(max_length=120), GlobalPurposeManifestWindowRule(max_span=120)],
    )


class GlobalPurposeManifestStore(Protocol):
    """Keeps global purpose manifests by code."""

    def find(self, code: str) -> GlobalPurposeManifest | None: ...

    def save(self, item: GlobalPurposeManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalPurposeManifest]: ...


@dataclass
class MemoryGlobalPurposeManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalPurposeManifest]
    order: list[str]

    def find(self, code: str) -> GlobalPurposeManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalPurposeManifest) -> None:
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

    def list(self) -> list[GlobalPurposeManifest]:
        out: list[GlobalPurposeManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_purpose_manifest_store() -> GlobalPurposeManifestStore:
    return MemoryGlobalPurposeManifestStore(items={}, order=[])


@dataclass
class CachedGlobalPurposeManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalPurposeManifestStore
    entries: dict[str, GlobalPurposeManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalPurposeManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalPurposeManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalPurposeManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalPurposeManifest]:
        return self.inner.list()


def new_cached_global_purpose_manifest_store(
    inner: MemoryGlobalPurposeManifestStore,
    ttl: int,
    clock: Clock,
) -> GlobalPurposeManifestStore:
    return CachedGlobalPurposeManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalPurposeManifestQuery:
    """Selects global purpose manifests. Empty fields match all."""

    locale: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalPurposeManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalPurposeManifest]) -> list[GlobalPurposeManifest]:
        matched: list[GlobalPurposeManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_purpose_manifests(
    store: GlobalPurposeManifestStore,
    query: GlobalPurposeManifestQuery,
) -> list[GlobalPurposeManifest]:
    return query.apply(store.list())


@dataclass
class GlobalPurposeManifestView:
    """How screens and exports show a global purpose manifest."""

    code_text: str
    label: str
    ends_at: str
    approved_text: str
    schema_version: str
    duration_minutes: str
    locale: str
    starts_at: str
    description_text: str
    row_count: str
    cost: str
    status_label: str


def to_global_purpose_manifest_view(item: GlobalPurposeManifest) -> GlobalPurposeManifestView:
    return GlobalPurposeManifestView(
        code_text=truncate(item.code, 40),
        label=item.label,
        ends_at=str(item.ends_at),
        approved_text=f"{item.approved}",
        schema_version=str(item.schema_version),
        duration_minutes=str(item.duration_minutes),
        locale=truncate(item.locale, 120),
        starts_at=str(item.starts_at),
        description_text=item.description,
        row_count=str(item.row_count),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_purpose_manifest_views(items: list[GlobalPurposeManifest]) -> list[GlobalPurposeManifestView]:
    views: list[GlobalPurposeManifestView] = []
    for item in items:
        views.append(to_global_purpose_manifest_view(item))
    return views


def sum_global_purpose_manifest_view(view: GlobalPurposeManifestView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_schema_version = int(view.schema_version)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_ends_at) + float(parsed_schema_version) + float(parsed_duration_minutes)


@dataclass
class GlobalPurposeManifestReport:
    """Totals of global purpose manifests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_global_purpose_manifest_report(
    title: str,
    items: list[GlobalPurposeManifest],
    clock: Clock,
) -> GlobalPurposeManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalPurposeManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalPurposeManifestService:
    """Moves global purpose manifests through their life cycle and keeps a journal of what it did."""

    store: GlobalPurposeManifestStore
    validator: GlobalPurposeManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global purpose manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalPurposeManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global purpose manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalPurposeManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_purpose_manifest_service(
    store: GlobalPurposeManifestStore,
    clock: Clock,
) -> GlobalPurposeManifestService:
    return GlobalPurposeManifestService(
        store=store,
        validator=default_global_purpose_manifest_validator(),
        clock=clock,
        journal=[],
    )


def global_purpose_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_purpose_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_purpose_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_global_purpose_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_masking_rule_milestones_for_manifest(items: list[MaskingRuleMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_purpose_manifests_from_milestone(
    items: list[MaskingRuleMilestone],
) -> list[GlobalPurposeManifest]:
    out: list[GlobalPurposeManifest] = []
    for item in items:
        derived = new_global_purpose_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_global_purpose_manifest(item: GlobalPurposeManifest) -> str:
    return classify_tiered_masking_rule_policy(item.adjusted_value())
