"""Seasonal storage tier drafts: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.bundle.legacy_warehouse_credit_bundle import (
    LegacyWarehouseCreditBundle,
)
from acme_data.domains.costops.warehouse_credit.bundle.warehouse_credit_template import (
    warehouse_credit_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalStorageTierDraftStatus(StrEnum):
    """Where a seasonal storage tier draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalStorageTierDraft:
    """The record of a seasonal storage tier draft and its current status."""

    code: str
    name: str
    unit: str
    notes: str
    version: int
    feature_name: str
    status: SeasonalStorageTierDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStorageTierDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalStorageTierDraftStatus) -> bool:
        match self.status:
            case SeasonalStorageTierDraftStatus.PROPOSED:
                match next_:
                    case SeasonalStorageTierDraftStatus.REJECTED | SeasonalStorageTierDraftStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalStorageTierDraftStatus.APPROVED:
                return next_ == SeasonalStorageTierDraftStatus.WITHDRAWN
            case SeasonalStorageTierDraftStatus.REJECTED:
                match next_:
                    case SeasonalStorageTierDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalStorageTierDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal storage tier draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> SeasonalStorageTierDraft:
        return SeasonalStorageTierDraft(
            code=self.code,
            name=self.name,
            unit=self.unit,
            notes=self.notes,
            version=self.version,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_storage_tier_draft(code: str, name: str) -> SeasonalStorageTierDraft:
    """Starts a seasonal storage tier draft in status proposed."""
    return SeasonalStorageTierDraft(
        code=code,
        name=name,
        unit="",
        notes="",
        version=0,
        feature_name="",
        status=SeasonalStorageTierDraftStatus.PROPOSED,
    )


class SeasonalStorageTierDraftRule(Protocol):
    """A rule a seasonal storage tier draft must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStorageTierDraft) -> list[str]: ...


@dataclass
class SeasonalStorageTierDraftCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalStorageTierDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalStorageTierDraftUnitLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierDraft) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierDraftAllowedUnitRule:
    allowed: list[str]

    def check(self, item: SeasonalStorageTierDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is unknown"]
        return []


@dataclass
class SeasonalStorageTierDraftCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierDraftRequiredNotesRule:
    message: str

    def check(self, item: SeasonalStorageTierDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStorageTierDraftNotesLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierDraftValidator:
    """Runs every rule of a seasonal storage tier draft."""

    rules: list[SeasonalStorageTierDraftRule]

    def validate(self, item: SeasonalStorageTierDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalStorageTierDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStorageTierDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_storage_tier_draft_validator() -> SeasonalStorageTierDraftValidator:
    return SeasonalStorageTierDraftValidator(
        rules=[SeasonalStorageTierDraftCodePrefixRule(prefix="X"), SeasonalStorageTierDraftUnitLengthRule(max_length=80), SeasonalStorageTierDraftAllowedUnitRule(allowed=["legacy", "capped"]), SeasonalStorageTierDraftCodeLengthRule(max_length=86400), SeasonalStorageTierDraftRequiredNotesRule(message="seasonal storage tier draft needs a value"), SeasonalStorageTierDraftNotesLengthRule(max_length=64)],
    )


class SeasonalStorageTierDraftStore(Protocol):
    """Keeps seasonal storage tier drafts by code."""

    def find(self, code: str) -> SeasonalStorageTierDraft | None: ...

    def save(self, item: SeasonalStorageTierDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStorageTierDraft]: ...


@dataclass
class MemorySeasonalStorageTierDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStorageTierDraft]
    order: list[str]

    def find(self, code: str) -> SeasonalStorageTierDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStorageTierDraft) -> None:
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

    def list(self) -> list[SeasonalStorageTierDraft]:
        out: list[SeasonalStorageTierDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_storage_tier_draft_store() -> SeasonalStorageTierDraftStore:
    return MemorySeasonalStorageTierDraftStore(items={}, order=[])


@dataclass
class CachedSeasonalStorageTierDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStorageTierDraftStore
    entries: dict[str, SeasonalStorageTierDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStorageTierDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStorageTierDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStorageTierDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStorageTierDraft]:
        return self.inner.list()


def new_cached_seasonal_storage_tier_draft_store(
    inner: MemorySeasonalStorageTierDraftStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStorageTierDraftStore:
    return CachedSeasonalStorageTierDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStorageTierDraftQuery:
    """Selects seasonal storage tier drafts. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStorageTierDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStorageTierDraft]) -> list[SeasonalStorageTierDraft]:
        matched: list[SeasonalStorageTierDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_storage_tier_drafts(
    store: SeasonalStorageTierDraftStore,
    query: SeasonalStorageTierDraftQuery,
) -> list[SeasonalStorageTierDraft]:
    return query.apply(store.list())


@dataclass
class SeasonalStorageTierDraftView:
    """How screens and exports show a seasonal storage tier draft."""

    code: str
    name: str
    unit: str
    notes: str
    version: str
    feature_name: str
    status_label: str


def to_seasonal_storage_tier_draft_view(item: SeasonalStorageTierDraft) -> SeasonalStorageTierDraftView:
    return SeasonalStorageTierDraftView(
        code=item.code,
        name=item.name,
        unit=truncate(item.unit, 64),
        notes=truncate(item.notes, 80),
        version=str(item.version),
        feature_name=truncate(item.feature_name, 40),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_storage_tier_draft_views(
    items: list[SeasonalStorageTierDraft],
) -> list[SeasonalStorageTierDraftView]:
    views: list[SeasonalStorageTierDraftView] = []
    for item in items:
        views.append(to_seasonal_storage_tier_draft_view(item))
    return views


def sum_seasonal_storage_tier_draft_view(view: SeasonalStorageTierDraftView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


@dataclass
class SeasonalStorageTierDraftReport:
    """Totals of seasonal storage tier drafts by unit."""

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


def build_seasonal_storage_tier_draft_report(
    title: str,
    items: list[SeasonalStorageTierDraft],
    clock: Clock,
) -> SeasonalStorageTierDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalStorageTierDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_storage_tier_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def seasonal_storage_tier_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_storage_tier_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-storage-tier-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_warehouse_credit_bundles_for_draft(
    items: list[LegacyWarehouseCreditBundle],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_storage_tier_drafts_from_bundle(
    items: list[LegacyWarehouseCreditBundle],
) -> list[SeasonalStorageTierDraft]:
    out: list[SeasonalStorageTierDraft] = []
    for item in items:
        derived = new_seasonal_storage_tier_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_seasonal_storage_tier_draft(item: SeasonalStorageTierDraft) -> str:
    return warehouse_credit_template_bucket(item.measured_value())
