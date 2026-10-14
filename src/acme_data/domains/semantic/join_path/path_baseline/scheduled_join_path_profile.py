"""Scheduled join path profiles: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.proposal.strict_view_checkpoint import StrictViewCheckpoint
from acme_data.domains.semantic.view.proposal.view_proposal import normalize_view_proposal_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledJoinPathProfileStatus(StrEnum):
    """Where a scheduled join path profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledJoinPathProfile:
    """A scheduled join path profile as the join path team keeps it."""

    code: str
    name: str
    expires_at: int
    label: str
    discount: float
    version: int
    margin: float
    rate: float
    reviewer: str
    status: ScheduledJoinPathProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledJoinPathProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledJoinPathProfileStatus) -> bool:
        match self.status:
            case ScheduledJoinPathProfileStatus.OPEN:
                return next_ == ScheduledJoinPathProfileStatus.REOPENED or next_ == ScheduledJoinPathProfileStatus.ARCHIVED
            case ScheduledJoinPathProfileStatus.IN_REVIEW:
                match next_:
                    case ScheduledJoinPathProfileStatus.RESOLVED | ScheduledJoinPathProfileStatus.ARCHIVED:
                        return True
                return False
            case ScheduledJoinPathProfileStatus.RESOLVED:
                match next_:
                    case ScheduledJoinPathProfileStatus.REOPENED | ScheduledJoinPathProfileStatus.ARCHIVED:
                        return True
                return False
            case ScheduledJoinPathProfileStatus.REOPENED:
                match next_:
                    case ScheduledJoinPathProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledJoinPathProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled join path profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(self.rate * float(self.version), 2)

    def copy(self) -> ScheduledJoinPathProfile:
        return ScheduledJoinPathProfile(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            label=self.label,
            discount=self.discount,
            version=self.version,
            margin=self.margin,
            rate=self.rate,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_join_path_profile(code: str, name: str) -> ScheduledJoinPathProfile:
    """Starts a scheduled join path profile in status open."""
    return ScheduledJoinPathProfile(
        code=code,
        name=name,
        expires_at=0,
        label="",
        discount=0.0,
        version=0,
        margin=0.0,
        rate=0.0,
        reviewer="",
        status=ScheduledJoinPathProfileStatus.OPEN,
    )


class ScheduledJoinPathProfileStore(Protocol):
    """Keeps scheduled join path profiles by code."""

    def find(self, code: str) -> ScheduledJoinPathProfile | None: ...

    def save(self, item: ScheduledJoinPathProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledJoinPathProfile]: ...


@dataclass
class MemoryScheduledJoinPathProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledJoinPathProfile]
    order: list[str]

    def find(self, code: str) -> ScheduledJoinPathProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledJoinPathProfile) -> None:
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

    def list(self) -> list[ScheduledJoinPathProfile]:
        out: list[ScheduledJoinPathProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_join_path_profile_store() -> ScheduledJoinPathProfileStore:
    return MemoryScheduledJoinPathProfileStore(items={}, order=[])


@dataclass
class CachedScheduledJoinPathProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledJoinPathProfileStore
    entries: dict[str, ScheduledJoinPathProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledJoinPathProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledJoinPathProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledJoinPathProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledJoinPathProfile]:
        return self.inner.list()


def new_cached_scheduled_join_path_profile_store(
    inner: MemoryScheduledJoinPathProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduledJoinPathProfileStore:
    return CachedScheduledJoinPathProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledJoinPathProfileQuery:
    """Selects scheduled join path profiles. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledJoinPathProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledJoinPathProfile]) -> list[ScheduledJoinPathProfile]:
        matched: list[ScheduledJoinPathProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_join_path_profiles(
    store: ScheduledJoinPathProfileStore,
    query: ScheduledJoinPathProfileQuery,
) -> list[ScheduledJoinPathProfile]:
    return query.apply(store.list())


class ScheduledJoinPathProfileModifier(Protocol):
    """One step of the scheduled join path profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledJoinPathProfile, value: float) -> float: ...


@dataclass
class MinimumScheduledJoinPathProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledJoinPathProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledJoinPathProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledJoinPathProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledJoinPathProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledJoinPathProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledJoinPathProfileEngine:
    """Runs the scheduled join path profile steps in order and keeps a trace of each."""

    steps: list[ScheduledJoinPathProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledJoinPathProfile) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ScheduledJoinPathProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_join_path_profile_engine(flags: Registry) -> ScheduledJoinPathProfileEngine:
    return ScheduledJoinPathProfileEngine(
        steps=[MinimumScheduledJoinPathProfileAdjuster(minimum=6.3), RoundingScheduledJoinPathProfileAdjuster(step=0.1), FlaggedScheduledJoinPathProfileAdjuster(flags=flags, flag="scheduled-join-path-profile-global", percent=4.9)],
        trace=[],
        floor=2.0,
        ceiling=33958.4,
    )


@dataclass
class ScheduledJoinPathProfileView:
    """How screens and exports show a scheduled join path profile."""

    code: str
    name_text: str
    expires_at: str
    label: str
    discount: str
    version_text: str
    margin: str
    rate: str
    reviewer: str
    status_label: str


def to_scheduled_join_path_profile_view(item: ScheduledJoinPathProfile) -> ScheduledJoinPathProfileView:
    return ScheduledJoinPathProfileView(
        code=truncate(item.code, 80),
        name_text=item.name,
        expires_at=str(item.expires_at),
        label=item.label,
        discount=format(item.discount, ".2f"),
        version_text=str(item.version),
        margin=format(item.margin, ".2f"),
        rate=format(item.rate, ".2f"),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_join_path_profile_views(
    items: list[ScheduledJoinPathProfile],
) -> list[ScheduledJoinPathProfileView]:
    views: list[ScheduledJoinPathProfileView] = []
    for item in items:
        views.append(to_scheduled_join_path_profile_view(item))
    return views


def sum_scheduled_join_path_profile_view(view: ScheduledJoinPathProfileView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_discount = float(view.discount)
    parsed_version = int(view.version_text)
    return float(parsed_expires_at) + parsed_discount + float(parsed_version)


@dataclass
class ScheduledJoinPathProfileReport:
    """Totals of scheduled join path profiles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_scheduled_join_path_profile_report(
    title: str,
    items: list[ScheduledJoinPathProfile],
    clock: Clock,
) -> ScheduledJoinPathProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledJoinPathProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_join_path_profile(score: float) -> str:
    """Names the band a scheduled join path profile score falls in."""
    if score < 77.0:
        return "elevated"
    if score < 80.6:
        return "medium"
    return "high"


def scheduled_join_path_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98212.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98212.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_join_path_profile_code(code: str) -> str:
    """Puts a scheduled join path profile code in its canonical SJPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SJPP-"):
        return clean
    return f"SJPP-{clean.replace(' ', '-')}"


def summarize_strict_view_checkpoints_for_profile(items: list[StrictViewCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_scheduled_join_path_profiles_from_checkpoint(
    items: list[StrictViewCheckpoint],
) -> list[ScheduledJoinPathProfile]:
    out: list[ScheduledJoinPathProfile] = []
    for item in items:
        derived = new_scheduled_join_path_profile(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_scheduled_join_path_profile(item: ScheduledJoinPathProfile) -> str:
    return normalize_view_proposal_code(item.code)
