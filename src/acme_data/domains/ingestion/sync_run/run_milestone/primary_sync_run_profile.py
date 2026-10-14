"""Primary sync run profiles: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimarySyncRunProfileStatus(StrEnum):
    """Where a primary sync run profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimarySyncRunProfile:
    """The record of a primary sync run profile and its current status."""

    code: str
    label: str
    drift: float
    row_count: int
    checksum: str
    attempts: int
    rate: float
    notes: str
    null_ratio: float
    status: PrimarySyncRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySyncRunProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimarySyncRunProfileStatus) -> bool:
        match self.status:
            case PrimarySyncRunProfileStatus.IDLE:
                return next_ == PrimarySyncRunProfileStatus.DRAINING or next_ == PrimarySyncRunProfileStatus.STOPPED
            case PrimarySyncRunProfileStatus.WARMING:
                return next_ == PrimarySyncRunProfileStatus.DRAINING or next_ == PrimarySyncRunProfileStatus.STOPPED
            case PrimarySyncRunProfileStatus.READY:
                return next_ == PrimarySyncRunProfileStatus.DRAINING
            case PrimarySyncRunProfileStatus.DRAINING:
                match next_:
                    case PrimarySyncRunProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySyncRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary sync run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary sync run profile'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.drift * self.null_ratio, 2)

    def copy(self) -> PrimarySyncRunProfile:
        return PrimarySyncRunProfile(
            code=self.code,
            label=self.label,
            drift=self.drift,
            row_count=self.row_count,
            checksum=self.checksum,
            attempts=self.attempts,
            rate=self.rate,
            notes=self.notes,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_sync_run_profile(code: str, label: str) -> PrimarySyncRunProfile:
    """Starts a primary sync run profile in status idle."""
    return PrimarySyncRunProfile(
        code=code,
        label=label,
        drift=0.0,
        row_count=0,
        checksum="",
        attempts=0,
        rate=0.0,
        notes="",
        null_ratio=0.0,
        status=PrimarySyncRunProfileStatus.IDLE,
    )


class PrimarySyncRunProfileRule(Protocol):
    """A rule a primary sync run profile must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySyncRunProfile) -> list[str]: ...


@dataclass
class PrimarySyncRunProfileRequiredNotesRule:
    message: str

    def check(self, item: PrimarySyncRunProfile) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySyncRunProfileNotesLengthRule:
    max_length: int

    def check(self, item: PrimarySyncRunProfile) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySyncRunProfileChecksumLengthRule:
    max_length: int

    def check(self, item: PrimarySyncRunProfile) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySyncRunProfileValidator:
    """Runs every rule of a primary sync run profile."""

    rules: list[PrimarySyncRunProfileRule]

    def validate(self, item: PrimarySyncRunProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimarySyncRunProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySyncRunProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_sync_run_profile_validator() -> PrimarySyncRunProfileValidator:
    return PrimarySyncRunProfileValidator(
        rules=[PrimarySyncRunProfileRequiredNotesRule(message="primary sync run profile needs an entry"), PrimarySyncRunProfileNotesLengthRule(max_length=3600), PrimarySyncRunProfileChecksumLengthRule(max_length=16)],
    )


class PrimarySyncRunProfileStore(Protocol):
    """Keeps primary sync run profiles by code."""

    def find(self, code: str) -> PrimarySyncRunProfile | None: ...

    def save(self, item: PrimarySyncRunProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySyncRunProfile]: ...


@dataclass
class MemoryPrimarySyncRunProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySyncRunProfile]
    order: list[str]

    def find(self, code: str) -> PrimarySyncRunProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySyncRunProfile) -> None:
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

    def list(self) -> list[PrimarySyncRunProfile]:
        out: list[PrimarySyncRunProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_sync_run_profile_store() -> PrimarySyncRunProfileStore:
    return MemoryPrimarySyncRunProfileStore(items={}, order=[])


@dataclass
class CachedPrimarySyncRunProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySyncRunProfileStore
    entries: dict[str, PrimarySyncRunProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySyncRunProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySyncRunProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySyncRunProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySyncRunProfile]:
        return self.inner.list()


def new_cached_primary_sync_run_profile_store(
    inner: MemoryPrimarySyncRunProfileStore,
    ttl: int,
    clock: Clock,
) -> PrimarySyncRunProfileStore:
    return CachedPrimarySyncRunProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySyncRunProfileQuery:
    """Selects primary sync run profiles. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySyncRunProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySyncRunProfile]) -> list[PrimarySyncRunProfile]:
        matched: list[PrimarySyncRunProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_sync_run_profiles(
    store: PrimarySyncRunProfileStore,
    query: PrimarySyncRunProfileQuery,
) -> list[PrimarySyncRunProfile]:
    return query.apply(store.list())


@dataclass
class PrimarySyncRunProfileView:
    """How screens and exports show a primary sync run profile."""

    code_text: str
    label: str
    drift: str
    row_count_text: str
    checksum: str
    attempts: str
    rate: str
    notes_text: str
    null_ratio_text: str
    status_label: str


def to_primary_sync_run_profile_view(item: PrimarySyncRunProfile) -> PrimarySyncRunProfileView:
    return PrimarySyncRunProfileView(
        code_text=item.code,
        label=truncate(item.label, 80),
        drift=format(item.drift, ".2f"),
        row_count_text=str(item.row_count),
        checksum=truncate(item.checksum, 80),
        attempts=str(item.attempts),
        rate=format(item.rate, ".2f"),
        notes_text=item.notes,
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_sync_run_profile_views(items: list[PrimarySyncRunProfile]) -> list[PrimarySyncRunProfileView]:
    views: list[PrimarySyncRunProfileView] = []
    for item in items:
        views.append(to_primary_sync_run_profile_view(item))
    return views


def sum_primary_sync_run_profile_view(view: PrimarySyncRunProfileView) -> float:
    parsed_drift = float(view.drift)
    parsed_row_count = int(view.row_count_text)
    parsed_attempts = int(view.attempts)
    return parsed_drift + float(parsed_row_count) + float(parsed_attempts)


@dataclass
class PrimarySyncRunProfileReport:
    """Totals of primary sync run profiles by label."""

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


def build_primary_sync_run_profile_report(
    title: str,
    items: list[PrimarySyncRunProfile],
    clock: Clock,
) -> PrimarySyncRunProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimarySyncRunProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_sync_run_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_sync_run_profile(score: float) -> str:
    """Names the band a primary sync run profile score falls in."""
    if score < 36.1:
        return "watch"
    if score < 65.7:
        return "low"
    if score < 93.4:
        return "critical"
    return "minimal"
