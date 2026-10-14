"""Scheduled analysis profiles: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_checkpoint.analysis_reservation import (
    AnalysisReservation,
    normalize_analysis_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledAnalysisProfileStatus(StrEnum):
    """Where a scheduled analysis profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledAnalysisProfile:
    """A scheduled analysis profile. Its code is unique within a tenant."""

    code: str
    title: str
    dataset_id: str
    margin: float
    region: str
    owner_team: str
    currency: str
    partition: str
    name: str
    status: ScheduledAnalysisProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAnalysisProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAnalysisProfileStatus) -> bool:
        match self.status:
            case ScheduledAnalysisProfileStatus.DRAFT:
                return next_ == ScheduledAnalysisProfileStatus.SUSPENDED
            case ScheduledAnalysisProfileStatus.PENDING:
                match next_:
                    case ScheduledAnalysisProfileStatus.CLOSED:
                        return True
                return False
            case ScheduledAnalysisProfileStatus.ACTIVE:
                match next_:
                    case ScheduledAnalysisProfileStatus.CLOSED:
                        return True
                return False
            case ScheduledAnalysisProfileStatus.SUSPENDED:
                return next_ == ScheduledAnalysisProfileStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledAnalysisProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled analysis profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled analysis profile'} {self.code}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> ScheduledAnalysisProfile:
        return ScheduledAnalysisProfile(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            margin=self.margin,
            region=self.region,
            owner_team=self.owner_team,
            currency=self.currency,
            partition=self.partition,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_analysis_profile(code: str, title: str) -> ScheduledAnalysisProfile:
    """Starts a scheduled analysis profile in status draft."""
    return ScheduledAnalysisProfile(
        code=code,
        title=title,
        dataset_id="",
        margin=0.0,
        region="",
        owner_team="",
        currency="",
        partition="",
        name="",
        status=ScheduledAnalysisProfileStatus.DRAFT,
    )


class ScheduledAnalysisProfileRule(Protocol):
    """A rule a scheduled analysis profile must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAnalysisProfile) -> list[str]: ...


@dataclass
class ScheduledAnalysisProfileRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduledAnalysisProfile) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisProfileRegionLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisProfile) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisProfileMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledAnalysisProfile) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledAnalysisProfileCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisProfileValidator:
    """Runs every rule of a scheduled analysis profile."""

    rules: list[ScheduledAnalysisProfileRule]

    def validate(self, item: ScheduledAnalysisProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledAnalysisProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAnalysisProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_analysis_profile_validator() -> ScheduledAnalysisProfileValidator:
    return ScheduledAnalysisProfileValidator(
        rules=[ScheduledAnalysisProfileRequiredDatasetIdRule(message="scheduled analysis profile needs an entry"), ScheduledAnalysisProfileRegionLengthRule(max_length=32), ScheduledAnalysisProfileMarginRangeRule(min=7.1, max=2675.8), ScheduledAnalysisProfileCodeLengthRule(max_length=16)],
    )


class ScheduledAnalysisProfileStore(Protocol):
    """Keeps scheduled analysis profiles by code."""

    def find(self, code: str) -> ScheduledAnalysisProfile | None: ...

    def save(self, item: ScheduledAnalysisProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAnalysisProfile]: ...


@dataclass
class MemoryScheduledAnalysisProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAnalysisProfile]
    order: list[str]

    def find(self, code: str) -> ScheduledAnalysisProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAnalysisProfile) -> None:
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

    def list(self) -> list[ScheduledAnalysisProfile]:
        out: list[ScheduledAnalysisProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_analysis_profile_store() -> ScheduledAnalysisProfileStore:
    return MemoryScheduledAnalysisProfileStore(items={}, order=[])


@dataclass
class CachedScheduledAnalysisProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAnalysisProfileStore
    entries: dict[str, ScheduledAnalysisProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAnalysisProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAnalysisProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAnalysisProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAnalysisProfile]:
        return self.inner.list()


def new_cached_scheduled_analysis_profile_store(
    inner: MemoryScheduledAnalysisProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAnalysisProfileStore:
    return CachedScheduledAnalysisProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAnalysisProfileQuery:
    """Selects scheduled analysis profiles. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAnalysisProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAnalysisProfile]) -> list[ScheduledAnalysisProfile]:
        matched: list[ScheduledAnalysisProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_analysis_profiles(
    store: ScheduledAnalysisProfileStore,
    query: ScheduledAnalysisProfileQuery,
) -> list[ScheduledAnalysisProfile]:
    return query.apply(store.list())


@dataclass
class ScheduledAnalysisProfileView:
    """How screens and exports show a scheduled analysis profile."""

    code_text: str
    title_text: str
    dataset_id: str
    margin_text: str
    region_text: str
    owner_team_text: str
    currency: str
    partition_text: str
    name: str
    status_label: str


def to_scheduled_analysis_profile_view(item: ScheduledAnalysisProfile) -> ScheduledAnalysisProfileView:
    return ScheduledAnalysisProfileView(
        code_text=item.code,
        title_text=item.title,
        dataset_id=item.dataset_id,
        margin_text=format(item.margin, ".2f"),
        region_text=item.region,
        owner_team_text=item.owner_team,
        currency=item.currency,
        partition_text=truncate(item.partition, 120),
        name=truncate(item.name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_analysis_profile_views(
    items: list[ScheduledAnalysisProfile],
) -> list[ScheduledAnalysisProfileView]:
    views: list[ScheduledAnalysisProfileView] = []
    for item in items:
        views.append(to_scheduled_analysis_profile_view(item))
    return views


def sum_scheduled_analysis_profile_view(view: ScheduledAnalysisProfileView) -> float:
    parsed_margin = float(view.margin_text)
    return parsed_margin


@dataclass
class ScheduledAnalysisProfileReport:
    """Totals of scheduled analysis profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_scheduled_analysis_profile_report(
    title: str,
    items: list[ScheduledAnalysisProfile],
    clock: Clock,
) -> ScheduledAnalysisProfileReport:
    groups: dict[str, list[ScheduledAnalysisProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledAnalysisProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduledAnalysisProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledAnalysisProfileCoordinator:
    """Moves scheduled analysis profiles through their life cycle and keeps a journal of what it did."""

    store: ScheduledAnalysisProfileStore
    validator: ScheduledAnalysisProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled analysis profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledAnalysisProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled analysis profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledAnalysisProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_analysis_profile_coordinator(
    store: ScheduledAnalysisProfileStore,
    clock: Clock,
) -> ScheduledAnalysisProfileCoordinator:
    return ScheduledAnalysisProfileCoordinator(
        store=store,
        validator=default_scheduled_analysis_profile_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_analysis_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_scheduled_analysis_profile_code(code: str) -> str:
    """Puts a scheduled analysis profile code in its canonical SAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAP-"):
        return clean
    return f"SAP-{clean.replace(' ', '-')}"


def scheduled_analysis_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_scheduled_analysis_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_analysis_reservations_for_profile(items: list[AnalysisReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_scheduled_analysis_profiles_from_reservation(
    items: list[AnalysisReservation],
) -> list[ScheduledAnalysisProfile]:
    out: list[ScheduledAnalysisProfile] = []
    for item in items:
        derived = new_scheduled_analysis_profile(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_scheduled_analysis_profile(item: ScheduledAnalysisProfile) -> str:
    return normalize_analysis_reservation_code(item.code)
