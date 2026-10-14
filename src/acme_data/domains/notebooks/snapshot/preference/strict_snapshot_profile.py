"""Strict snapshot profiles: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.quota.export_adjustment import ExportAdjustment
from acme_data.domains.notebooks.export_item.quota.export_preference import export_preference_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictSnapshotProfileStatus(StrEnum):
    """Where a strict snapshot profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictSnapshotProfile:
    """The record of a strict snapshot profile and its current status."""

    code: str
    label: str
    limit: int
    notes: str
    dataset_id: str
    column: str
    status: StrictSnapshotProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotProfileStatus) -> bool:
        match self.status:
            case StrictSnapshotProfileStatus.PROPOSED:
                match next_:
                    case StrictSnapshotProfileStatus.REJECTED | StrictSnapshotProfileStatus.WITHDRAWN:
                        return True
                return False
            case StrictSnapshotProfileStatus.APPROVED:
                return next_ == StrictSnapshotProfileStatus.REJECTED
            case StrictSnapshotProfileStatus.REJECTED:
                match next_:
                    case StrictSnapshotProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictSnapshotProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict snapshot profile'} {self.code}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> StrictSnapshotProfile:
        return StrictSnapshotProfile(
            code=self.code,
            label=self.label,
            limit=self.limit,
            notes=self.notes,
            dataset_id=self.dataset_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_snapshot_profile(code: str, label: str) -> StrictSnapshotProfile:
    """Starts a strict snapshot profile in status proposed."""
    return StrictSnapshotProfile(
        code=code,
        label=label,
        limit=0,
        notes="",
        dataset_id="",
        column="",
        status=StrictSnapshotProfileStatus.PROPOSED,
    )


class StrictSnapshotProfileStore(Protocol):
    """Keeps strict snapshot profiles by code."""

    def find(self, code: str) -> StrictSnapshotProfile | None: ...

    def save(self, item: StrictSnapshotProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSnapshotProfile]: ...


@dataclass
class MemoryStrictSnapshotProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSnapshotProfile]
    order: list[str]

    def find(self, code: str) -> StrictSnapshotProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSnapshotProfile) -> None:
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

    def list(self) -> list[StrictSnapshotProfile]:
        out: list[StrictSnapshotProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_snapshot_profile_store() -> StrictSnapshotProfileStore:
    return MemoryStrictSnapshotProfileStore(items={}, order=[])


@dataclass
class CachedStrictSnapshotProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSnapshotProfileStore
    entries: dict[str, StrictSnapshotProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSnapshotProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSnapshotProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSnapshotProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSnapshotProfile]:
        return self.inner.list()


def new_cached_strict_snapshot_profile_store(
    inner: MemoryStrictSnapshotProfileStore,
    ttl: int,
    clock: Clock,
) -> StrictSnapshotProfileStore:
    return CachedStrictSnapshotProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSnapshotProfileQuery:
    """Selects strict snapshot profiles. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSnapshotProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSnapshotProfile]) -> list[StrictSnapshotProfile]:
        matched: list[StrictSnapshotProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_snapshot_profiles(
    store: StrictSnapshotProfileStore,
    query: StrictSnapshotProfileQuery,
) -> list[StrictSnapshotProfile]:
    return query.apply(store.list())


class StrictSnapshotProfileFactor(Protocol):
    """One step of the strict snapshot profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictSnapshotProfile, value: float) -> float: ...


@dataclass
class LabelStrictSnapshotProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictSnapshotProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictSnapshotProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictSnapshotProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictSnapshotProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictSnapshotProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictSnapshotProfileEngine:
    """Runs the strict snapshot profile steps in order and keeps a trace of each."""

    steps: list[StrictSnapshotProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictSnapshotProfile) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictSnapshotProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_snapshot_profile_engine() -> StrictSnapshotProfileEngine:
    return StrictSnapshotProfileEngine(
        steps=[LabelStrictSnapshotProfileAdjuster(factors={"south": 0.94, "west": 1.09}), PercentStrictSnapshotProfileAdjuster(percent=18.6), RoundingStrictSnapshotProfileAdjuster(step=0.5)],
        trace=[],
        floor=4.1,
        ceiling=95417.7,
    )


@dataclass
class StrictSnapshotProfileView:
    """How screens and exports show a strict snapshot profile."""

    code: str
    label_text: str
    limit: str
    notes: str
    dataset_id: str
    column_text: str
    status_label: str


def to_strict_snapshot_profile_view(item: StrictSnapshotProfile) -> StrictSnapshotProfileView:
    return StrictSnapshotProfileView(
        code=item.code,
        label_text=truncate(item.label, 64),
        limit=str(item.limit),
        notes=truncate(item.notes, 64),
        dataset_id=item.dataset_id,
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_strict_snapshot_profile_views(items: list[StrictSnapshotProfile]) -> list[StrictSnapshotProfileView]:
    views: list[StrictSnapshotProfileView] = []
    for item in items:
        views.append(to_strict_snapshot_profile_view(item))
    return views


def sum_strict_snapshot_profile_view(view: StrictSnapshotProfileView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class StrictSnapshotProfileReport:
    """Totals of strict snapshot profiles by label."""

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


def build_strict_snapshot_profile_report(
    title: str,
    items: list[StrictSnapshotProfile],
    clock: Clock,
) -> StrictSnapshotProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictSnapshotProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_snapshot_profile_code(code: str) -> str:
    """Puts a strict snapshot profile code in its canonical SSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSP-"):
        return clean
    return f"SSP-{clean.replace(' ', '-')}"


def probe_strict_snapshot_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-snapshot-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_snapshot_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24160.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_export_adjustments_for_profile(items: list[ExportAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_strict_snapshot_profiles_from_adjustment(items: list[ExportAdjustment]) -> list[StrictSnapshotProfile]:
    out: list[StrictSnapshotProfile] = []
    for item in items:
        derived = new_strict_snapshot_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_strict_snapshot_profile(item: StrictSnapshotProfile) -> float:
    return export_preference_weight(2, True)
