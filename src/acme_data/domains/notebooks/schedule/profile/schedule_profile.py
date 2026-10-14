"""Schedule profiles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleProfileStatus(StrEnum):
    """Where a schedule profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduleProfile:
    """The record of a schedule profile and its current status."""

    code: str
    title: str
    summary: str
    region: str
    unit: str
    expires_at: int
    status: ScheduleProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduleProfileStatus) -> bool:
        match self.status:
            case ScheduleProfileStatus.IDLE:
                match next_:
                    case ScheduleProfileStatus.READY:
                        return True
                return False
            case ScheduleProfileStatus.WARMING:
                match next_:
                    case ScheduleProfileStatus.READY | ScheduleProfileStatus.DRAINING:
                        return True
                return False
            case ScheduleProfileStatus.READY:
                return next_ == ScheduleProfileStatus.DRAINING or next_ == ScheduleProfileStatus.STOPPED
            case ScheduleProfileStatus.DRAINING:
                return next_ == ScheduleProfileStatus.STOPPED
        return False

    def move_to(self, next_: ScheduleProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'schedule profile'} {self.code}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> ScheduleProfile:
        return ScheduleProfile(
            code=self.code,
            title=self.title,
            summary=self.summary,
            region=self.region,
            unit=self.unit,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_schedule_profile(code: str, title: str) -> ScheduleProfile:
    """Starts a schedule profile in status idle."""
    return ScheduleProfile(
        code=code,
        title=title,
        summary="",
        region="",
        unit="",
        expires_at=0,
        status=ScheduleProfileStatus.IDLE,
    )


class ScheduleProfileRule(Protocol):
    """A rule a schedule profile must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleProfile) -> list[str]: ...


@dataclass
class ScheduleProfileRequiredCodeRule:
    message: str

    def check(self, item: ScheduleProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleProfileSummaryLengthRule:
    max_length: int

    def check(self, item: ScheduleProfile) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleProfileRegionLengthRule:
    max_length: int

    def check(self, item: ScheduleProfile) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleProfileCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleProfileTitleLengthRule:
    max_length: int

    def check(self, item: ScheduleProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleProfileValidator:
    """Runs every rule of a schedule profile."""

    rules: list[ScheduleProfileRule]

    def validate(self, item: ScheduleProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_profile_validator() -> ScheduleProfileValidator:
    return ScheduleProfileValidator(
        rules=[ScheduleProfileRequiredCodeRule(message="schedule profile needs an entry"), ScheduleProfileSummaryLengthRule(max_length=32), ScheduleProfileRegionLengthRule(max_length=32), ScheduleProfileCodePrefixRule(prefix="ACM"), ScheduleProfileTitleLengthRule(max_length=120)],
    )


class ScheduleProfileStore(Protocol):
    """Keeps schedule profiles by code."""

    def find(self, code: str) -> ScheduleProfile | None: ...

    def save(self, item: ScheduleProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleProfile]: ...


@dataclass
class MemoryScheduleProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleProfile]
    order: list[str]

    def find(self, code: str) -> ScheduleProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleProfile) -> None:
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

    def list(self) -> list[ScheduleProfile]:
        out: list[ScheduleProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_profile_store() -> ScheduleProfileStore:
    return MemoryScheduleProfileStore(items={}, order=[])


@dataclass
class CachedScheduleProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleProfileStore
    entries: dict[str, ScheduleProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleProfile]:
        return self.inner.list()


def new_cached_schedule_profile_store(
    inner: MemoryScheduleProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduleProfileStore:
    return CachedScheduleProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleProfileQuery:
    """Selects schedule profiles. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleProfile]) -> list[ScheduleProfile]:
        matched: list[ScheduleProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_profiles(store: ScheduleProfileStore, query: ScheduleProfileQuery) -> list[ScheduleProfile]:
    return query.apply(store.list())


@dataclass
class ScheduleProfileView:
    """How screens and exports show a schedule profile."""

    code: str
    title: str
    summary: str
    region_text: str
    unit: str
    expires_at: str
    status_label: str


def to_schedule_profile_view(item: ScheduleProfile) -> ScheduleProfileView:
    return ScheduleProfileView(
        code=item.code,
        title=item.title,
        summary=item.summary,
        region_text=item.region,
        unit=item.unit,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_profile_views(items: list[ScheduleProfile]) -> list[ScheduleProfileView]:
    views: list[ScheduleProfileView] = []
    for item in items:
        views.append(to_schedule_profile_view(item))
    return views


def sum_schedule_profile_view(view: ScheduleProfileView) -> float:
    parsed_expires_at = int(view.expires_at)
    return float(parsed_expires_at)


@dataclass
class ScheduleProfileReport:
    """Totals of schedule profiles by region."""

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


def build_schedule_profile_report(title: str, items: list[ScheduleProfile], clock: Clock) -> ScheduleProfileReport:
    groups: dict[str, list[ScheduleProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduleProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleProfileManager:
    """Moves schedule profiles through their life cycle and keeps a journal of what it did."""

    store: ScheduleProfileStore
    validator: ScheduleProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schedule_profile_manager(store: ScheduleProfileStore, clock: Clock) -> ScheduleProfileManager:
    return ScheduleProfileManager(
        store=store,
        validator=default_schedule_profile_validator(),
        clock=clock,
        journal=[],
    )


def normalize_schedule_profile_code(code: str) -> str:
    """Puts a schedule profile code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def schedule_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_schedule_profile(score: float) -> str:
    """Names the band a schedule profile score falls in."""
    if score < 39.8:
        return "medium"
    if score < 70.4:
        return "ok"
    if score < 96.9:
        return "elevated"
    return "low"
