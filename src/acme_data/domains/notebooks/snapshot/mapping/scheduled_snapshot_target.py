"""Scheduled snapshot targets: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.assignment.snapshot_record import SnapshotRecord, classify_snapshot_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledSnapshotTargetStatus(StrEnum):
    """Where a scheduled snapshot target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledSnapshotTarget:
    """A scheduled snapshot target. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    version: int
    rate: float
    margin: float
    feature_name: str
    checksum: str
    maximum: float
    duration_minutes: int
    locale: str
    status: ScheduledSnapshotTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotTargetStatus) -> bool:
        match self.status:
            case ScheduledSnapshotTargetStatus.NEW:
                match next_:
                    case ScheduledSnapshotTargetStatus.DONE | ScheduledSnapshotTargetStatus.FAILED:
                        return True
                return False
            case ScheduledSnapshotTargetStatus.QUEUED:
                match next_:
                    case ScheduledSnapshotTargetStatus.FAILED:
                        return True
                return False
            case ScheduledSnapshotTargetStatus.RUNNING:
                return next_ == ScheduledSnapshotTargetStatus.FAILED
            case ScheduledSnapshotTargetStatus.DONE:
                return next_ == ScheduledSnapshotTargetStatus.FAILED
        return False

    def move_to(self, next_: ScheduledSnapshotTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_total(self) -> float:
        return round(float(self.version) + self.rate, 2)

    def copy(self) -> ScheduledSnapshotTarget:
        return ScheduledSnapshotTarget(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            version=self.version,
            rate=self.rate,
            margin=self.margin,
            feature_name=self.feature_name,
            checksum=self.checksum,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_snapshot_target(code: str, name: str) -> ScheduledSnapshotTarget:
    """Starts a scheduled snapshot target in status new."""
    return ScheduledSnapshotTarget(
        code=code,
        name=name,
        model_id="",
        version=0,
        rate=0.0,
        margin=0.0,
        feature_name="",
        checksum="",
        maximum=0.0,
        duration_minutes=0,
        locale="",
        status=ScheduledSnapshotTargetStatus.NEW,
    )


class ScheduledSnapshotTargetRule(Protocol):
    """A rule a scheduled snapshot target must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotTarget) -> list[str]: ...


@dataclass
class ScheduledSnapshotTargetNameLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotTargetRequiredNameRule:
    message: str

    def check(self, item: ScheduledSnapshotTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotTargetRequiredFeatureNameRule:
    message: str

    def check(self, item: ScheduledSnapshotTarget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotTargetMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSnapshotTarget) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSnapshotTargetValidator:
    """Runs every rule of a scheduled snapshot target."""

    rules: list[ScheduledSnapshotTargetRule]

    def validate(self, item: ScheduledSnapshotTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledSnapshotTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_target_validator() -> ScheduledSnapshotTargetValidator:
    return ScheduledSnapshotTargetValidator(
        rules=[ScheduledSnapshotTargetNameLengthRule(max_length=64), ScheduledSnapshotTargetRequiredNameRule(message="scheduled snapshot target needs a value"), ScheduledSnapshotTargetRequiredFeatureNameRule(message="scheduled snapshot target needs an entry"), ScheduledSnapshotTargetMaximumRangeRule(min=1.0, max=1369.4)],
    )


class ScheduledSnapshotTargetStore(Protocol):
    """Keeps scheduled snapshot targets by code."""

    def find(self, code: str) -> ScheduledSnapshotTarget | None: ...

    def save(self, item: ScheduledSnapshotTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSnapshotTarget]: ...


@dataclass
class MemoryScheduledSnapshotTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSnapshotTarget]
    order: list[str]

    def find(self, code: str) -> ScheduledSnapshotTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSnapshotTarget) -> None:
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

    def list(self) -> list[ScheduledSnapshotTarget]:
        out: list[ScheduledSnapshotTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_snapshot_target_store() -> ScheduledSnapshotTargetStore:
    return MemoryScheduledSnapshotTargetStore(items={}, order=[])


@dataclass
class CachedScheduledSnapshotTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSnapshotTargetStore
    entries: dict[str, ScheduledSnapshotTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSnapshotTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSnapshotTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSnapshotTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSnapshotTarget]:
        return self.inner.list()


def new_cached_scheduled_snapshot_target_store(
    inner: MemoryScheduledSnapshotTargetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSnapshotTargetStore:
    return CachedScheduledSnapshotTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSnapshotTargetQuery:
    """Selects scheduled snapshot targets. Empty fields match all."""

    locale: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSnapshotTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSnapshotTarget]) -> list[ScheduledSnapshotTarget]:
        matched: list[ScheduledSnapshotTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_snapshot_targets(
    store: ScheduledSnapshotTargetStore,
    query: ScheduledSnapshotTargetQuery,
) -> list[ScheduledSnapshotTarget]:
    return query.apply(store.list())


@dataclass
class ScheduledSnapshotTargetView:
    """How screens and exports show a scheduled snapshot target."""

    code: str
    name: str
    model_id_text: str
    version_text: str
    rate_text: str
    margin: str
    feature_name_text: str
    checksum: str
    maximum: str
    duration_minutes_text: str
    locale: str
    status_label: str


def to_scheduled_snapshot_target_view(item: ScheduledSnapshotTarget) -> ScheduledSnapshotTargetView:
    return ScheduledSnapshotTargetView(
        code=item.code,
        name=item.name,
        model_id_text=truncate(item.model_id, 80),
        version_text=str(item.version),
        rate_text=format(item.rate, ".2f"),
        margin=format(item.margin, ".2f"),
        feature_name_text=truncate(item.feature_name, 64),
        checksum=truncate(item.checksum, 40),
        maximum=format(item.maximum, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_snapshot_target_views(items: list[ScheduledSnapshotTarget]) -> list[ScheduledSnapshotTargetView]:
    views: list[ScheduledSnapshotTargetView] = []
    for item in items:
        views.append(to_scheduled_snapshot_target_view(item))
    return views


def sum_scheduled_snapshot_target_view(view: ScheduledSnapshotTargetView) -> float:
    parsed_version = int(view.version_text)
    parsed_rate = float(view.rate_text)
    parsed_margin = float(view.margin)
    return float(parsed_version) + parsed_rate + parsed_margin


def scheduled_snapshot_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_scheduled_snapshot_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_snapshot_records_for_target(items: list[SnapshotRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_scheduled_snapshot_targets_from_record(items: list[SnapshotRecord]) -> list[ScheduledSnapshotTarget]:
    out: list[ScheduledSnapshotTarget] = []
    for item in items:
        derived = new_scheduled_snapshot_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_scheduled_snapshot_target(item: ScheduledSnapshotTarget) -> str:
    return classify_snapshot_record(item.projected_total())
