"""Global steward windows: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.draft.classification_draft import ClassificationDraft
from acme_data.domains.catalogops.classification.draft.classification_record import (
    normalize_classification_record_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalStewardWindowStatus(StrEnum):
    """Where a global steward window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalStewardWindow:
    """A global steward window as the steward team keeps it."""

    code: str
    title: str
    pinned: bool
    expires_at: int
    checksum: str
    schema_version: int
    name: str
    owner_team: str
    maximum: float
    summary: str
    ratio: float
    status: GlobalStewardWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalStewardWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalStewardWindowStatus) -> bool:
        match self.status:
            case GlobalStewardWindowStatus.CREATED:
                match next_:
                    case GlobalStewardWindowStatus.VALIDATED | GlobalStewardWindowStatus.RETIRED:
                        return True
                return False
            case GlobalStewardWindowStatus.VALIDATED:
                return next_ == GlobalStewardWindowStatus.PUBLISHED
            case GlobalStewardWindowStatus.PUBLISHED:
                return next_ == GlobalStewardWindowStatus.RETIRED
        return False

    def move_to(self, next_: GlobalStewardWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global steward window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.maximum - float(self.schema_version), 2)

    def copy(self) -> GlobalStewardWindow:
        return GlobalStewardWindow(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            expires_at=self.expires_at,
            checksum=self.checksum,
            schema_version=self.schema_version,
            name=self.name,
            owner_team=self.owner_team,
            maximum=self.maximum,
            summary=self.summary,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_steward_window(code: str, title: str) -> GlobalStewardWindow:
    """Starts a global steward window in status created."""
    return GlobalStewardWindow(
        code=code,
        title=title,
        pinned=False,
        expires_at=0,
        checksum="",
        schema_version=0,
        name="",
        owner_team="",
        maximum=0.0,
        summary="",
        ratio=0.0,
        status=GlobalStewardWindowStatus.CREATED,
    )


class GlobalStewardWindowStore(Protocol):
    """Keeps global steward windows by code."""

    def find(self, code: str) -> GlobalStewardWindow | None: ...

    def save(self, item: GlobalStewardWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalStewardWindow]: ...


@dataclass
class MemoryGlobalStewardWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalStewardWindow]
    order: list[str]

    def find(self, code: str) -> GlobalStewardWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalStewardWindow) -> None:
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

    def list(self) -> list[GlobalStewardWindow]:
        out: list[GlobalStewardWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_steward_window_store() -> GlobalStewardWindowStore:
    return MemoryGlobalStewardWindowStore(items={}, order=[])


@dataclass
class CachedGlobalStewardWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalStewardWindowStore
    entries: dict[str, GlobalStewardWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalStewardWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalStewardWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalStewardWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalStewardWindow]:
        return self.inner.list()


def new_cached_global_steward_window_store(
    inner: MemoryGlobalStewardWindowStore,
    ttl: int,
    clock: Clock,
) -> GlobalStewardWindowStore:
    return CachedGlobalStewardWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalStewardWindowQuery:
    """Selects global steward windows. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalStewardWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalStewardWindow]) -> list[GlobalStewardWindow]:
        matched: list[GlobalStewardWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_steward_windows(
    store: GlobalStewardWindowStore,
    query: GlobalStewardWindowQuery,
) -> list[GlobalStewardWindow]:
    return query.apply(store.list())


class GlobalStewardWindowFactor(Protocol):
    """One step of the global steward window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalStewardWindow, value: float) -> float: ...


@dataclass
class CapGlobalStewardWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalStewardWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalStewardWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalStewardWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalStewardWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalStewardWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalStewardWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalStewardWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamGlobalStewardWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: GlobalStewardWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalStewardWindowEngine:
    """Runs the global steward window steps in order and keeps a trace of each."""

    steps: list[GlobalStewardWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalStewardWindow) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[GlobalStewardWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_steward_window_engine(flags: Registry) -> GlobalStewardWindowEngine:
    return GlobalStewardWindowEngine(
        steps=[CapGlobalStewardWindowAdjuster(cap=43358.0), MinimumGlobalStewardWindowAdjuster(minimum=35.7), PercentGlobalStewardWindowAdjuster(percent=6.6), FlaggedGlobalStewardWindowAdjuster(flags=flags, flag="global-steward-window-strict", percent=-9.2), OwnerTeamGlobalStewardWindowAdjuster(factors={"east": 1.2})],
        trace=[],
        floor=3.0,
        ceiling=93697.2,
    )


@dataclass
class GlobalStewardWindowView:
    """How screens and exports show a global steward window."""

    code: str
    title: str
    pinned_text: str
    expires_at: str
    checksum_text: str
    schema_version: str
    name_text: str
    owner_team: str
    maximum: str
    summary: str
    ratio: str
    status_label: str


def to_global_steward_window_view(item: GlobalStewardWindow) -> GlobalStewardWindowView:
    return GlobalStewardWindowView(
        code=item.code,
        title=item.title,
        pinned_text=f"{item.pinned}",
        expires_at=str(item.expires_at),
        checksum_text=item.checksum,
        schema_version=str(item.schema_version),
        name_text=item.name,
        owner_team=item.owner_team,
        maximum=format(item.maximum, ".2f"),
        summary=item.summary,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_steward_window_views(items: list[GlobalStewardWindow]) -> list[GlobalStewardWindowView]:
    views: list[GlobalStewardWindowView] = []
    for item in items:
        views.append(to_global_steward_window_view(item))
    return views


def sum_global_steward_window_view(view: GlobalStewardWindowView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_schema_version = int(view.schema_version)
    parsed_maximum = float(view.maximum)
    return float(parsed_expires_at) + float(parsed_schema_version) + parsed_maximum


@dataclass
class GlobalStewardWindowReport:
    """Totals of global steward windows by owner team."""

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


def build_global_steward_window_report(
    title: str,
    items: list[GlobalStewardWindow],
    clock: Clock,
) -> GlobalStewardWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalStewardWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_global_steward_window_code(code: str) -> str:
    """Puts a global steward window code in its canonical GSW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GSW-"):
        return clean
    return f"GSW-{clean.replace(' ', '-')}"


def merge_global_steward_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_global_steward_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-steward-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_classification_drafts_for_window(items: list[ClassificationDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_global_steward_windows_from_draft(items: list[ClassificationDraft]) -> list[GlobalStewardWindow]:
    out: list[GlobalStewardWindow] = []
    for item in items:
        derived = new_global_steward_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_global_steward_window(item: GlobalStewardWindow) -> str:
    return normalize_classification_record_code(item.code)
