"""Legacy cell run baselines: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.preference.parameter_proposal import parameter_proposal_bucket
from acme_data.domains.notebooks.parameter.preference.tiered_parameter_group import TieredParameterGroup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyCellRunBaselineStatus(StrEnum):
    """Where a legacy cell run baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyCellRunBaseline:
    """One legacy cell run baseline, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    region: str
    visible: bool
    cost: float
    locale: str
    pinned: bool
    country: str
    summary: str
    null_ratio: float
    status: LegacyCellRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCellRunBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyCellRunBaselineStatus) -> bool:
        match self.status:
            case LegacyCellRunBaselineStatus.REQUESTED:
                match next_:
                    case LegacyCellRunBaselineStatus.REVOKED:
                        return True
                return False
            case LegacyCellRunBaselineStatus.GRANTED:
                match next_:
                    case LegacyCellRunBaselineStatus.REVOKED | LegacyCellRunBaselineStatus.EXPIRED:
                        return True
                return False
            case LegacyCellRunBaselineStatus.REVOKED:
                return next_ == LegacyCellRunBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyCellRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cell run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(self.null_ratio - self.cost, 2)

    def copy(self) -> LegacyCellRunBaseline:
        return LegacyCellRunBaseline(
            code=self.code,
            label=self.label,
            name=self.name,
            region=self.region,
            visible=self.visible,
            cost=self.cost,
            locale=self.locale,
            pinned=self.pinned,
            country=self.country,
            summary=self.summary,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_cell_run_baseline(code: str, label: str) -> LegacyCellRunBaseline:
    """Starts a legacy cell run baseline in status requested."""
    return LegacyCellRunBaseline(
        code=code,
        label=label,
        name="",
        region="",
        visible=False,
        cost=0.0,
        locale="",
        pinned=False,
        country="",
        summary="",
        null_ratio=0.0,
        status=LegacyCellRunBaselineStatus.REQUESTED,
    )


class LegacyCellRunBaselineStore(Protocol):
    """Keeps legacy cell run baselines by code."""

    def find(self, code: str) -> LegacyCellRunBaseline | None: ...

    def save(self, item: LegacyCellRunBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCellRunBaseline]: ...


@dataclass
class MemoryLegacyCellRunBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCellRunBaseline]
    order: list[str]

    def find(self, code: str) -> LegacyCellRunBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCellRunBaseline) -> None:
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

    def list(self) -> list[LegacyCellRunBaseline]:
        out: list[LegacyCellRunBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cell_run_baseline_store() -> LegacyCellRunBaselineStore:
    return MemoryLegacyCellRunBaselineStore(items={}, order=[])


@dataclass
class CachedLegacyCellRunBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCellRunBaselineStore
    entries: dict[str, LegacyCellRunBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCellRunBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCellRunBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCellRunBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCellRunBaseline]:
        return self.inner.list()


def new_cached_legacy_cell_run_baseline_store(
    inner: MemoryLegacyCellRunBaselineStore,
    ttl: int,
    clock: Clock,
) -> LegacyCellRunBaselineStore:
    return CachedLegacyCellRunBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCellRunBaselineQuery:
    """Selects legacy cell run baselines. Empty fields match all."""

    region: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCellRunBaseline) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCellRunBaseline]) -> list[LegacyCellRunBaseline]:
        matched: list[LegacyCellRunBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cell_run_baselines(
    store: LegacyCellRunBaselineStore,
    query: LegacyCellRunBaselineQuery,
) -> list[LegacyCellRunBaseline]:
    return query.apply(store.list())


@dataclass
class LegacyCellRunBaselineView:
    """How screens and exports show a legacy cell run baseline."""

    code: str
    label_text: str
    name: str
    region: str
    visible: str
    cost_text: str
    locale_text: str
    pinned: str
    country: str
    summary: str
    null_ratio_text: str
    status_label: str


def to_legacy_cell_run_baseline_view(item: LegacyCellRunBaseline) -> LegacyCellRunBaselineView:
    return LegacyCellRunBaselineView(
        code=item.code,
        label_text=item.label,
        name=item.name,
        region=item.region,
        visible=f"{item.visible}",
        cost_text=format(item.cost, ".2f"),
        locale_text=truncate(item.locale, 64),
        pinned=f"{item.pinned}",
        country=item.country,
        summary=item.summary,
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cell_run_baseline_views(items: list[LegacyCellRunBaseline]) -> list[LegacyCellRunBaselineView]:
    views: list[LegacyCellRunBaselineView] = []
    for item in items:
        views.append(to_legacy_cell_run_baseline_view(item))
    return views


def sum_legacy_cell_run_baseline_view(view: LegacyCellRunBaselineView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_cost + parsed_null_ratio


def classify_legacy_cell_run_baseline(score: float) -> str:
    """Names the band a legacy cell run baseline score falls in."""
    if score < 4.0:
        return "minimal"
    if score < 18.6:
        return "ok"
    if score < 70.0:
        return "low"
    return "watch"


def merge_legacy_cell_run_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_cell_run_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-cell-run-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_parameter_groups_for_baseline(items: list[TieredParameterGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_cell_run_baselines_from_group(items: list[TieredParameterGroup]) -> list[LegacyCellRunBaseline]:
    out: list[LegacyCellRunBaseline] = []
    for item in items:
        derived = new_legacy_cell_run_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_legacy_cell_run_baseline(item: LegacyCellRunBaseline) -> str:
    return parameter_proposal_bucket(item.adjusted_load())
