"""Regional topic checkpoints: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.digest.default_partition_plan_draft import (
    default_partition_plan_draft_weight,
)
from acme_data.domains.streaming.partition_plan.digest.weighted_partition_plan_snapshot import (
    WeightedPartitionPlanSnapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalTopicCheckpointStatus(StrEnum):
    """Where a regional topic checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalTopicCheckpoint:
    """One regional topic checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    null_ratio: float
    active: bool
    region: str
    version: int
    channel: str
    threshold: float
    status: RegionalTopicCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTopicCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalTopicCheckpointStatus) -> bool:
        match self.status:
            case RegionalTopicCheckpointStatus.NEW:
                match next_:
                    case RegionalTopicCheckpointStatus.DONE:
                        return True
                return False
            case RegionalTopicCheckpointStatus.QUEUED:
                match next_:
                    case RegionalTopicCheckpointStatus.RUNNING | RegionalTopicCheckpointStatus.DONE:
                        return True
                return False
            case RegionalTopicCheckpointStatus.RUNNING:
                return next_ == RegionalTopicCheckpointStatus.DONE
            case RegionalTopicCheckpointStatus.DONE:
                match next_:
                    case RegionalTopicCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalTopicCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional topic checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.version) - self.null_ratio, 2)

    def copy(self) -> RegionalTopicCheckpoint:
        return RegionalTopicCheckpoint(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            active=self.active,
            region=self.region,
            version=self.version,
            channel=self.channel,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_topic_checkpoint(code: str, name: str) -> RegionalTopicCheckpoint:
    """Starts a regional topic checkpoint in status new."""
    return RegionalTopicCheckpoint(
        code=code,
        name=name,
        null_ratio=0.0,
        active=False,
        region="",
        version=0,
        channel="",
        threshold=0.0,
        status=RegionalTopicCheckpointStatus.NEW,
    )


class RegionalTopicCheckpointRule(Protocol):
    """A rule a regional topic checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTopicCheckpoint) -> list[str]: ...


@dataclass
class RegionalTopicCheckpointRegionLengthRule:
    max_length: int

    def check(self, item: RegionalTopicCheckpoint) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTopicCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalTopicCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class RegionalTopicCheckpointThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTopicCheckpoint) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class RegionalTopicCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTopicCheckpoint) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTopicCheckpointRequiredNameRule:
    message: str

    def check(self, item: RegionalTopicCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTopicCheckpointValidator:
    """Runs every rule of a regional topic checkpoint."""

    rules: list[RegionalTopicCheckpointRule]

    def validate(self, item: RegionalTopicCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTopicCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTopicCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_topic_checkpoint_validator() -> RegionalTopicCheckpointValidator:
    return RegionalTopicCheckpointValidator(
        rules=[RegionalTopicCheckpointRegionLengthRule(max_length=80), RegionalTopicCheckpointAllowedNameRule(allowed=["strict", "scheduled", "scheduled"]), RegionalTopicCheckpointThresholdRangeRule(min=6.0, max=3402.3), RegionalTopicCheckpointVersionRangeRule(min=64, max=1000), RegionalTopicCheckpointRequiredNameRule(message="regional topic checkpoint needs an entry")],
    )


class RegionalTopicCheckpointStore(Protocol):
    """Keeps regional topic checkpoints by code."""

    def find(self, code: str) -> RegionalTopicCheckpoint | None: ...

    def save(self, item: RegionalTopicCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTopicCheckpoint]: ...


@dataclass
class MemoryRegionalTopicCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTopicCheckpoint]
    order: list[str]

    def find(self, code: str) -> RegionalTopicCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTopicCheckpoint) -> None:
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

    def list(self) -> list[RegionalTopicCheckpoint]:
        out: list[RegionalTopicCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_topic_checkpoint_store() -> RegionalTopicCheckpointStore:
    return MemoryRegionalTopicCheckpointStore(items={}, order=[])


@dataclass
class CachedRegionalTopicCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTopicCheckpointStore
    entries: dict[str, RegionalTopicCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTopicCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTopicCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTopicCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTopicCheckpoint]:
        return self.inner.list()


def new_cached_regional_topic_checkpoint_store(
    inner: MemoryRegionalTopicCheckpointStore,
    ttl: int,
    clock: Clock,
) -> RegionalTopicCheckpointStore:
    return CachedRegionalTopicCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTopicCheckpointQuery:
    """Selects regional topic checkpoints. Empty fields match all."""

    region: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTopicCheckpoint) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTopicCheckpoint]) -> list[RegionalTopicCheckpoint]:
        matched: list[RegionalTopicCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_topic_checkpoints(
    store: RegionalTopicCheckpointStore,
    query: RegionalTopicCheckpointQuery,
) -> list[RegionalTopicCheckpoint]:
    return query.apply(store.list())


@dataclass
class RegionalTopicCheckpointView:
    """How screens and exports show a regional topic checkpoint."""

    code: str
    name: str
    null_ratio: str
    active: str
    region_text: str
    version: str
    channel_text: str
    threshold: str
    status_label: str


def to_regional_topic_checkpoint_view(item: RegionalTopicCheckpoint) -> RegionalTopicCheckpointView:
    return RegionalTopicCheckpointView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        active=f"{item.active}",
        region_text=item.region,
        version=str(item.version),
        channel_text=item.channel,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_topic_checkpoint_views(items: list[RegionalTopicCheckpoint]) -> list[RegionalTopicCheckpointView]:
    views: list[RegionalTopicCheckpointView] = []
    for item in items:
        views.append(to_regional_topic_checkpoint_view(item))
    return views


def sum_regional_topic_checkpoint_view(view: RegionalTopicCheckpointView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_version = int(view.version)
    parsed_threshold = float(view.threshold)
    return parsed_null_ratio + float(parsed_version) + parsed_threshold


@dataclass
class RegionalTopicCheckpointReport:
    """Totals of regional topic checkpoints by region."""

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


def build_regional_topic_checkpoint_report(
    title: str,
    items: list[RegionalTopicCheckpoint],
    clock: Clock,
) -> RegionalTopicCheckpointReport:
    groups: dict[str, list[RegionalTopicCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalTopicCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return RegionalTopicCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalTopicCheckpointDesk:
    """Moves regional topic checkpoints through their life cycle and keeps a journal of what it did."""

    store: RegionalTopicCheckpointStore
    validator: RegionalTopicCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional topic checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTopicCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional topic checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTopicCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_regional_topic_checkpoint_desk(
    store: RegionalTopicCheckpointStore,
    clock: Clock,
) -> RegionalTopicCheckpointDesk:
    return RegionalTopicCheckpointDesk(
        store=store,
        validator=default_regional_topic_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def regional_topic_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_regional_topic_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_weighted_partition_plan_snapshots_for_checkpoint(
    items: list[WeightedPartitionPlanSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_regional_topic_checkpoints_from_snapshot(
    items: list[WeightedPartitionPlanSnapshot],
) -> list[RegionalTopicCheckpoint]:
    out: list[RegionalTopicCheckpoint] = []
    for item in items:
        derived = new_regional_topic_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_regional_topic_checkpoint(item: RegionalTopicCheckpoint) -> float:
    return default_partition_plan_draft_weight(2, True)
