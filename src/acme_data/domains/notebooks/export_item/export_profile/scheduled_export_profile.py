"""Scheduled export profiles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExportProfileStatus(StrEnum):
    """Where a scheduled export profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledExportProfile:
    """The record of a scheduled export profile and its current status."""

    code: str
    label: str
    partition: str
    segment: str
    ends_at: int
    drift: float
    batch_size: int
    cost: float
    feature_name: str
    status: ScheduledExportProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExportProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExportProfileStatus) -> bool:
        match self.status:
            case ScheduledExportProfileStatus.CREATED:
                return next_ == ScheduledExportProfileStatus.VALIDATED or next_ == ScheduledExportProfileStatus.PUBLISHED
            case ScheduledExportProfileStatus.VALIDATED:
                return next_ == ScheduledExportProfileStatus.PUBLISHED
            case ScheduledExportProfileStatus.PUBLISHED:
                return next_ == ScheduledExportProfileStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledExportProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled export profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(self.drift * self.cost, 2)

    def copy(self) -> ScheduledExportProfile:
        return ScheduledExportProfile(
            code=self.code,
            label=self.label,
            partition=self.partition,
            segment=self.segment,
            ends_at=self.ends_at,
            drift=self.drift,
            batch_size=self.batch_size,
            cost=self.cost,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_export_profile(code: str, label: str) -> ScheduledExportProfile:
    """Starts a scheduled export profile in status created."""
    return ScheduledExportProfile(
        code=code,
        label=label,
        partition="",
        segment="",
        ends_at=0,
        drift=0.0,
        batch_size=0,
        cost=0.0,
        feature_name="",
        status=ScheduledExportProfileStatus.CREATED,
    )


class ScheduledExportProfileRule(Protocol):
    """A rule a scheduled export profile must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExportProfile) -> list[str]: ...


@dataclass
class ScheduledExportProfileRequiredCodeRule:
    message: str

    def check(self, item: ScheduledExportProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExportProfilePartitionLengthRule:
    max_length: int

    def check(self, item: ScheduledExportProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExportProfileEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExportProfile) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledExportProfileCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExportProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExportProfileLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledExportProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExportProfileValidator:
    """Runs every rule of a scheduled export profile."""

    rules: list[ScheduledExportProfileRule]

    def validate(self, item: ScheduledExportProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExportProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExportProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_export_profile_validator() -> ScheduledExportProfileValidator:
    return ScheduledExportProfileValidator(
        rules=[ScheduledExportProfileRequiredCodeRule(message="scheduled export profile needs this field"), ScheduledExportProfilePartitionLengthRule(max_length=86400), ScheduledExportProfileEndsAtRangeRule(min=64, max=1000), ScheduledExportProfileCodePrefixRule(prefix="ACM"), ScheduledExportProfileLabelLengthRule(max_length=80)],
    )


class ScheduledExportProfileStore(Protocol):
    """Keeps scheduled export profiles by code."""

    def find(self, code: str) -> ScheduledExportProfile | None: ...

    def save(self, item: ScheduledExportProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExportProfile]: ...


@dataclass
class MemoryScheduledExportProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExportProfile]
    order: list[str]

    def find(self, code: str) -> ScheduledExportProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExportProfile) -> None:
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

    def list(self) -> list[ScheduledExportProfile]:
        out: list[ScheduledExportProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_export_profile_store() -> ScheduledExportProfileStore:
    return MemoryScheduledExportProfileStore(items={}, order=[])


@dataclass
class CachedScheduledExportProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExportProfileStore
    entries: dict[str, ScheduledExportProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExportProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExportProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExportProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExportProfile]:
        return self.inner.list()


def new_cached_scheduled_export_profile_store(
    inner: MemoryScheduledExportProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExportProfileStore:
    return CachedScheduledExportProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExportProfileQuery:
    """Selects scheduled export profiles. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExportProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExportProfile]) -> list[ScheduledExportProfile]:
        matched: list[ScheduledExportProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_export_profiles(
    store: ScheduledExportProfileStore,
    query: ScheduledExportProfileQuery,
) -> list[ScheduledExportProfile]:
    return query.apply(store.list())


@dataclass
class ScheduledExportProfileView:
    """How screens and exports show a scheduled export profile."""

    code: str
    label: str
    partition_text: str
    segment: str
    ends_at_text: str
    drift: str
    batch_size: str
    cost: str
    feature_name: str
    status_label: str


def to_scheduled_export_profile_view(item: ScheduledExportProfile) -> ScheduledExportProfileView:
    return ScheduledExportProfileView(
        code=item.code,
        label=item.label,
        partition_text=item.partition,
        segment=truncate(item.segment, 64),
        ends_at_text=str(item.ends_at),
        drift=format(item.drift, ".2f"),
        batch_size=str(item.batch_size),
        cost=format(item.cost, ".2f"),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_export_profile_views(items: list[ScheduledExportProfile]) -> list[ScheduledExportProfileView]:
    views: list[ScheduledExportProfileView] = []
    for item in items:
        views.append(to_scheduled_export_profile_view(item))
    return views


def sum_scheduled_export_profile_view(view: ScheduledExportProfileView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_drift = float(view.drift)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_ends_at) + parsed_drift + float(parsed_batch_size)


@dataclass
class ScheduledExportProfileReport:
    """Totals of scheduled export profiles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_export_profile_report(
    title: str,
    items: list[ScheduledExportProfile],
    clock: Clock,
) -> ScheduledExportProfileReport:
    groups: dict[str, list[ScheduledExportProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledExportProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ScheduledExportProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledExportProfileService:
    """Moves scheduled export profiles through their life cycle and keeps a journal of what it did."""

    store: ScheduledExportProfileStore
    validator: ScheduledExportProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled export profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExportProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled export profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExportProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_export_profile_service(
    store: ScheduledExportProfileStore,
    clock: Clock,
) -> ScheduledExportProfileService:
    return ScheduledExportProfileService(
        store=store,
        validator=default_scheduled_export_profile_validator(),
        clock=clock,
        journal=[],
    )


def probe_scheduled_export_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-export-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_export_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87524.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87524.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_export_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_scheduled_export_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
