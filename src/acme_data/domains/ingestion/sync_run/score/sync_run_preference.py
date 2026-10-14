"""Sync run preferences: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.allocation.mapping_allocation import (
    MappingAllocation,
    classify_mapping_allocation,
)
from acme_data.domains.ingestion.sync_run.entry.sync_run_entry import classify_sync_run_entry
from acme_data.domains.ingestion.sync_run.entry.sync_run_slot import SyncRunSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunPreferenceStatus(StrEnum):
    """Where a sync run preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunPreference:
    """The record of a sync run preference and its current status."""

    code: str
    name: str
    created_at: int
    sample_rate: float
    duration_minutes: int
    null_ratio: float
    maximum: float
    rate: float
    timezone: str
    external_ref: str
    amount: float
    status: SyncRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunPreferenceStatus) -> bool:
        match self.status:
            case SyncRunPreferenceStatus.IDLE:
                return next_ == SyncRunPreferenceStatus.WARMING or next_ == SyncRunPreferenceStatus.DRAINING
            case SyncRunPreferenceStatus.WARMING:
                match next_:
                    case SyncRunPreferenceStatus.DRAINING | SyncRunPreferenceStatus.STOPPED:
                        return True
                return False
            case SyncRunPreferenceStatus.READY:
                match next_:
                    case SyncRunPreferenceStatus.DRAINING | SyncRunPreferenceStatus.STOPPED:
                        return True
                return False
            case SyncRunPreferenceStatus.DRAINING:
                match next_:
                    case SyncRunPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(self.amount * float(self.duration_minutes), 2)

    def copy(self) -> SyncRunPreference:
        return SyncRunPreference(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            sample_rate=self.sample_rate,
            duration_minutes=self.duration_minutes,
            null_ratio=self.null_ratio,
            maximum=self.maximum,
            rate=self.rate,
            timezone=self.timezone,
            external_ref=self.external_ref,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_preference(code: str, name: str) -> SyncRunPreference:
    """Starts a sync run preference in status idle."""
    return SyncRunPreference(
        code=code,
        name=name,
        created_at=0,
        sample_rate=0.0,
        duration_minutes=0,
        null_ratio=0.0,
        maximum=0.0,
        rate=0.0,
        timezone="",
        external_ref="",
        amount=0.0,
        status=SyncRunPreferenceStatus.IDLE,
    )


class SyncRunPreferenceRule(Protocol):
    """A rule a sync run preference must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunPreference) -> list[str]: ...


@dataclass
class SyncRunPreferenceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunPreference) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class SyncRunPreferenceRequiredExternalRefRule:
    message: str

    def check(self, item: SyncRunPreference) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunPreferenceDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunPreference) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunPreferenceValidator:
    """Runs every rule of a sync run preference."""

    rules: list[SyncRunPreferenceRule]

    def validate(self, item: SyncRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_preference_validator() -> SyncRunPreferenceValidator:
    return SyncRunPreferenceValidator(
        rules=[SyncRunPreferenceNullRatioRangeRule(min=6.4, max=1301.8), SyncRunPreferenceRequiredExternalRefRule(message="sync run preference needs a value"), SyncRunPreferenceDurationMinutesRangeRule(min=64, max=80)],
    )


@dataclass
class SyncRunPreferenceReport:
    """Totals of sync run preferences by name."""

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


def build_sync_run_preference_report(
    title: str,
    items: list[SyncRunPreference],
    clock: Clock,
) -> SyncRunPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_sync_run_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_sync_run_preference_code(code: str) -> str:
    """Puts a sync run preference code in its canonical SRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRP-"):
        return clean
    return f"SRP-{clean.replace(' ', '-')}"


def summarize_mapping_allocations_for_preference(items: list[MappingAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_sync_run_preferences_from_allocation(items: list[MappingAllocation]) -> list[SyncRunPreference]:
    out: list[SyncRunPreference] = []
    for item in items:
        derived = new_sync_run_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_sync_run_preference(item: SyncRunPreference) -> str:
    return classify_mapping_allocation(item.weighted_value())


def summarize_sync_run_slots_for_preference(items: list[SyncRunSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_sync_run_preferences_from_slot(items: list[SyncRunSlot]) -> list[SyncRunPreference]:
    out: list[SyncRunPreference] = []
    for item in items:
        derived = new_sync_run_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_sync_run_preference(item: SyncRunPreference) -> str:
    return classify_sync_run_entry(item.weighted_value())
