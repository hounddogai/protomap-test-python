"""Regional analysis targets: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.audit.primary_variant_entry import PrimaryVariantEntry
from acme_data.domains.experimentation.variant.audit.variant_audit import classify_variant_audit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalAnalysisTargetStatus(StrEnum):
    """Where a regional analysis target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalAnalysisTarget:
    """A regional analysis target as the analysis team keeps it."""

    code: str
    label: str
    title: str
    country: str
    job_id: str
    owner_id: str
    locale: str
    capacity: int
    null_ratio: float
    status: RegionalAnalysisTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAnalysisTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalAnalysisTargetStatus) -> bool:
        match self.status:
            case RegionalAnalysisTargetStatus.CREATED:
                return next_ == RegionalAnalysisTargetStatus.PUBLISHED
            case RegionalAnalysisTargetStatus.VALIDATED:
                match next_:
                    case RegionalAnalysisTargetStatus.RETIRED:
                        return True
                return False
            case RegionalAnalysisTargetStatus.PUBLISHED:
                return next_ == RegionalAnalysisTargetStatus.RETIRED
        return False

    def move_to(self, next_: RegionalAnalysisTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional analysis target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(float(self.capacity) * self.null_ratio, 2)

    def copy(self) -> RegionalAnalysisTarget:
        return RegionalAnalysisTarget(
            code=self.code,
            label=self.label,
            title=self.title,
            country=self.country,
            job_id=self.job_id,
            owner_id=self.owner_id,
            locale=self.locale,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_analysis_target(code: str, label: str) -> RegionalAnalysisTarget:
    """Starts a regional analysis target in status created."""
    return RegionalAnalysisTarget(
        code=code,
        label=label,
        title="",
        country="",
        job_id="",
        owner_id="",
        locale="",
        capacity=0,
        null_ratio=0.0,
        status=RegionalAnalysisTargetStatus.CREATED,
    )


class RegionalAnalysisTargetStore(Protocol):
    """Keeps regional analysis targets by code."""

    def find(self, code: str) -> RegionalAnalysisTarget | None: ...

    def save(self, item: RegionalAnalysisTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAnalysisTarget]: ...


@dataclass
class MemoryRegionalAnalysisTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAnalysisTarget]
    order: list[str]

    def find(self, code: str) -> RegionalAnalysisTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAnalysisTarget) -> None:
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

    def list(self) -> list[RegionalAnalysisTarget]:
        out: list[RegionalAnalysisTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_analysis_target_store() -> RegionalAnalysisTargetStore:
    return MemoryRegionalAnalysisTargetStore(items={}, order=[])


@dataclass
class CachedRegionalAnalysisTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAnalysisTargetStore
    entries: dict[str, RegionalAnalysisTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAnalysisTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAnalysisTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAnalysisTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAnalysisTarget]:
        return self.inner.list()


def new_cached_regional_analysis_target_store(
    inner: MemoryRegionalAnalysisTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalAnalysisTargetStore:
    return CachedRegionalAnalysisTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAnalysisTargetQuery:
    """Selects regional analysis targets. Empty fields match all."""

    country: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAnalysisTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAnalysisTarget]) -> list[RegionalAnalysisTarget]:
        matched: list[RegionalAnalysisTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_analysis_targets(
    store: RegionalAnalysisTargetStore,
    query: RegionalAnalysisTargetQuery,
) -> list[RegionalAnalysisTarget]:
    return query.apply(store.list())


@dataclass
class RegionalAnalysisTargetView:
    """How screens and exports show a regional analysis target."""

    code: str
    label_text: str
    title_text: str
    country: str
    job_id: str
    owner_id: str
    locale: str
    capacity: str
    null_ratio_text: str
    status_label: str


def to_regional_analysis_target_view(item: RegionalAnalysisTarget) -> RegionalAnalysisTargetView:
    return RegionalAnalysisTargetView(
        code=truncate(item.code, 40),
        label_text=truncate(item.label, 64),
        title_text=item.title,
        country=item.country,
        job_id=truncate(item.job_id, 64),
        owner_id=truncate(item.owner_id, 80),
        locale=item.locale,
        capacity=str(item.capacity),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_analysis_target_views(items: list[RegionalAnalysisTarget]) -> list[RegionalAnalysisTargetView]:
    views: list[RegionalAnalysisTargetView] = []
    for item in items:
        views.append(to_regional_analysis_target_view(item))
    return views


def sum_regional_analysis_target_view(view: RegionalAnalysisTargetView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_capacity) + parsed_null_ratio


def regional_analysis_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87030.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87030.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_analysis_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_analysis_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-analysis-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_analysis_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_variant_entries_for_target(items: list[PrimaryVariantEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_regional_analysis_targets_from_entry(items: list[PrimaryVariantEntry]) -> list[RegionalAnalysisTarget]:
    out: list[RegionalAnalysisTarget] = []
    for item in items:
        derived = new_regional_analysis_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_regional_analysis_target(item: RegionalAnalysisTarget) -> str:
    return classify_variant_audit(item.effective_total())
