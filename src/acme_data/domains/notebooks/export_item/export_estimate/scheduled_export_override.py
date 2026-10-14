"""Scheduled export overrides: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.rollup.weighted_parameter_rollup import (
    WeightedParameterRollup,
    normalize_weighted_parameter_rollup_code,
)
from acme_data.domains.notebooks.schedule.record_item.legacy_schedule_record import LegacyScheduleRecord
from acme_data.domains.notebooks.schedule.record_item.legacy_schedule_rollup import legacy_schedule_rollup_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledExportOverrideStatus(StrEnum):
    """Where a scheduled export override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledExportOverride:
    """The record of a scheduled export override and its current status."""

    code: str
    label: str
    contact_email: str
    region: str
    bytes_scanned: int
    version: int
    batch_size: int
    retries: int
    status: ScheduledExportOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExportOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExportOverrideStatus) -> bool:
        match self.status:
            case ScheduledExportOverrideStatus.OPEN:
                match next_:
                    case ScheduledExportOverrideStatus.IN_REVIEW | ScheduledExportOverrideStatus.ARCHIVED:
                        return True
                return False
            case ScheduledExportOverrideStatus.IN_REVIEW:
                match next_:
                    case ScheduledExportOverrideStatus.ARCHIVED:
                        return True
                return False
            case ScheduledExportOverrideStatus.RESOLVED:
                match next_:
                    case ScheduledExportOverrideStatus.REOPENED | ScheduledExportOverrideStatus.ARCHIVED:
                        return True
                return False
            case ScheduledExportOverrideStatus.REOPENED:
                return next_ == ScheduledExportOverrideStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledExportOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled export override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.batch_size), 2)

    def copy(self) -> ScheduledExportOverride:
        return ScheduledExportOverride(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            batch_size=self.batch_size,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_export_override(code: str, label: str) -> ScheduledExportOverride:
    """Starts a scheduled export override in status open."""
    return ScheduledExportOverride(
        code=code,
        label=label,
        contact_email="",
        region="",
        bytes_scanned=0,
        version=0,
        batch_size=0,
        retries=0,
        status=ScheduledExportOverrideStatus.OPEN,
    )


class ScheduledExportOverrideRule(Protocol):
    """A rule a scheduled export override must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExportOverride) -> list[str]: ...


@dataclass
class ScheduledExportOverrideAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledExportOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ScheduledExportOverrideContactEmailLengthRule:
    max_length: int

    def check(self, item: ScheduledExportOverride) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExportOverrideCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExportOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExportOverrideValidator:
    """Runs every rule of a scheduled export override."""

    rules: list[ScheduledExportOverrideRule]

    def validate(self, item: ScheduledExportOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExportOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExportOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_export_override_validator() -> ScheduledExportOverrideValidator:
    return ScheduledExportOverrideValidator(
        rules=[ScheduledExportOverrideAllowedLabelRule(allowed=["adaptive", "primary"]), ScheduledExportOverrideContactEmailLengthRule(max_length=32), ScheduledExportOverrideCodePrefixRule(prefix="ACM")],
    )


class ScheduledExportOverrideStore(Protocol):
    """Keeps scheduled export overrides by code."""

    def find(self, code: str) -> ScheduledExportOverride | None: ...

    def save(self, item: ScheduledExportOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExportOverride]: ...


@dataclass
class MemoryScheduledExportOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExportOverride]
    order: list[str]

    def find(self, code: str) -> ScheduledExportOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExportOverride) -> None:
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

    def list(self) -> list[ScheduledExportOverride]:
        out: list[ScheduledExportOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_export_override_store() -> ScheduledExportOverrideStore:
    return MemoryScheduledExportOverrideStore(items={}, order=[])


@dataclass
class CachedScheduledExportOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExportOverrideStore
    entries: dict[str, ScheduledExportOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExportOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExportOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExportOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExportOverride]:
        return self.inner.list()


def new_cached_scheduled_export_override_store(
    inner: MemoryScheduledExportOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExportOverrideStore:
    return CachedScheduledExportOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExportOverrideQuery:
    """Selects scheduled export overrides. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExportOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExportOverride]) -> list[ScheduledExportOverride]:
        matched: list[ScheduledExportOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_export_overrides(
    store: ScheduledExportOverrideStore,
    query: ScheduledExportOverrideQuery,
) -> list[ScheduledExportOverride]:
    return query.apply(store.list())


@dataclass
class ScheduledExportOverrideView:
    """How screens and exports show a scheduled export override."""

    code: str
    label: str
    contact_email: str
    region: str
    bytes_scanned: str
    version_text: str
    batch_size: str
    retries: str
    status_label: str


def to_scheduled_export_override_view(item: ScheduledExportOverride) -> ScheduledExportOverrideView:
    return ScheduledExportOverrideView(
        code=truncate(item.code, 40),
        label=item.label,
        contact_email=item.contact_email,
        region=item.region,
        bytes_scanned=str(item.bytes_scanned),
        version_text=str(item.version),
        batch_size=str(item.batch_size),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_export_override_views(items: list[ScheduledExportOverride]) -> list[ScheduledExportOverrideView]:
    views: list[ScheduledExportOverrideView] = []
    for item in items:
        views.append(to_scheduled_export_override_view(item))
    return views


def sum_scheduled_export_override_view(view: ScheduledExportOverrideView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_version = int(view.version_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_bytes_scanned) + float(parsed_version) + float(parsed_batch_size)


@dataclass
class ScheduledExportOverrideManager:
    """Moves scheduled export overrides through their life cycle and keeps a journal of what it did."""

    store: ScheduledExportOverrideStore
    validator: ScheduledExportOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled export override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExportOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled export override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExportOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_scheduled_export_override_manager(
    store: ScheduledExportOverrideStore,
    clock: Clock,
) -> ScheduledExportOverrideManager:
    return ScheduledExportOverrideManager(
        store=store,
        validator=default_scheduled_export_override_validator(),
        clock=clock,
        journal=[],
    )


def probe_scheduled_export_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-export-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_export_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_schedule_records_for_override(items: list[LegacyScheduleRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_scheduled_export_overrides_from_record(
    items: list[LegacyScheduleRecord],
) -> list[ScheduledExportOverride]:
    out: list[ScheduledExportOverride] = []
    for item in items:
        derived = new_scheduled_export_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_scheduled_export_override(item: ScheduledExportOverride) -> str:
    return legacy_schedule_rollup_bucket(item.net_load())


def summarize_weighted_parameter_rollups_for_override(items: list[WeightedParameterRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_export_overrides_from_rollup(
    items: list[WeightedParameterRollup],
) -> list[ScheduledExportOverride]:
    out: list[ScheduledExportOverride] = []
    for item in items:
        derived = new_scheduled_export_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_scheduled_export_override(item: ScheduledExportOverride) -> str:
    return normalize_weighted_parameter_rollup_code(item.code)
