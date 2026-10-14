"""Glossary term checkpoints: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermCheckpointStatus(StrEnum):
    """Where a glossary term checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlossaryTermCheckpoint:
    """One glossary term checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    checksum: str
    archived: bool
    schema_version: int
    pinned: bool
    status: GlossaryTermCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermCheckpointStatus) -> bool:
        match self.status:
            case GlossaryTermCheckpointStatus.PLANNED:
                match next_:
                    case GlossaryTermCheckpointStatus.COMPLETED:
                        return True
                return False
            case GlossaryTermCheckpointStatus.SCHEDULED:
                return next_ == GlossaryTermCheckpointStatus.IN_PROGRESS
            case GlossaryTermCheckpointStatus.IN_PROGRESS:
                match next_:
                    case GlossaryTermCheckpointStatus.CANCELLED:
                        return True
                return False
            case GlossaryTermCheckpointStatus.COMPLETED:
                return next_ == GlossaryTermCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: GlossaryTermCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> GlossaryTermCheckpoint:
        return GlossaryTermCheckpoint(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            archived=self.archived,
            schema_version=self.schema_version,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_glossary_term_checkpoint(code: str, label: str) -> GlossaryTermCheckpoint:
    """Starts a glossary term checkpoint in status planned."""
    return GlossaryTermCheckpoint(
        code=code,
        label=label,
        checksum="",
        archived=False,
        schema_version=0,
        pinned=False,
        status=GlossaryTermCheckpointStatus.PLANNED,
    )


class GlossaryTermCheckpointRule(Protocol):
    """A rule a glossary term checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermCheckpoint) -> list[str]: ...


@dataclass
class GlossaryTermCheckpointSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermCheckpoint) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermCheckpointArchivedGuardRule:
    limit: int

    def check(self, item: GlossaryTermCheckpoint) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlossaryTermCheckpointRequiredChecksumRule:
    message: str

    def check(self, item: GlossaryTermCheckpoint) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermCheckpointValidator:
    """Runs every rule of a glossary term checkpoint."""

    rules: list[GlossaryTermCheckpointRule]

    def validate(self, item: GlossaryTermCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_checkpoint_validator() -> GlossaryTermCheckpointValidator:
    return GlossaryTermCheckpointValidator(
        rules=[GlossaryTermCheckpointSchemaVersionRangeRule(min=64, max=3600), GlossaryTermCheckpointArchivedGuardRule(limit=1000), GlossaryTermCheckpointRequiredChecksumRule(message="glossary term checkpoint needs a value")],
    )


class GlossaryTermCheckpointStore(Protocol):
    """Keeps glossary term checkpoints by code."""

    def find(self, code: str) -> GlossaryTermCheckpoint | None: ...

    def save(self, item: GlossaryTermCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermCheckpoint]: ...


@dataclass
class MemoryGlossaryTermCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermCheckpoint]
    order: list[str]

    def find(self, code: str) -> GlossaryTermCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermCheckpoint) -> None:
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

    def list(self) -> list[GlossaryTermCheckpoint]:
        out: list[GlossaryTermCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_checkpoint_store() -> GlossaryTermCheckpointStore:
    return MemoryGlossaryTermCheckpointStore(items={}, order=[])


@dataclass
class CachedGlossaryTermCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermCheckpointStore
    entries: dict[str, GlossaryTermCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermCheckpoint]:
        return self.inner.list()


def new_cached_glossary_term_checkpoint_store(
    inner: MemoryGlossaryTermCheckpointStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermCheckpointStore:
    return CachedGlossaryTermCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermCheckpointQuery:
    """Selects glossary term checkpoints. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermCheckpoint]) -> list[GlossaryTermCheckpoint]:
        matched: list[GlossaryTermCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_checkpoints(
    store: GlossaryTermCheckpointStore,
    query: GlossaryTermCheckpointQuery,
) -> list[GlossaryTermCheckpoint]:
    return query.apply(store.list())


class GlossaryTermCheckpointAdjuster(Protocol):
    """One step of the glossary term checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermCheckpoint, value: float) -> float: ...


@dataclass
class PercentGlossaryTermCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermCheckpointSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: GlossaryTermCheckpoint, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class CapGlossaryTermCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlossaryTermCheckpointEngine:
    """Runs the glossary term checkpoint steps in order and keeps a trace of each."""

    steps: list[GlossaryTermCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlossaryTermCheckpoint) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlossaryTermCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_glossary_term_checkpoint_engine(flags: Registry) -> GlossaryTermCheckpointEngine:
    return GlossaryTermCheckpointEngine(
        steps=[PercentGlossaryTermCheckpointAdjuster(percent=3.8), GlossaryTermCheckpointSchemaVersionOffsetAdjuster(weight=0.71), CapGlossaryTermCheckpointAdjuster(cap=46626.0), FlaggedGlossaryTermCheckpointAdjuster(flags=flags, flag="glossary-term-checkpoint-scheduled", percent=1.6), MinimumGlossaryTermCheckpointAdjuster(minimum=31.9)],
        trace=[],
        floor=0.4,
        ceiling=77732.7,
    )


@dataclass
class GlossaryTermCheckpointView:
    """How screens and exports show a glossary term checkpoint."""

    code: str
    label: str
    checksum_text: str
    archived_text: str
    schema_version: str
    pinned: str
    status_label: str


def to_glossary_term_checkpoint_view(item: GlossaryTermCheckpoint) -> GlossaryTermCheckpointView:
    return GlossaryTermCheckpointView(
        code=item.code,
        label=truncate(item.label, 64),
        checksum_text=item.checksum,
        archived_text=f"{item.archived}",
        schema_version=str(item.schema_version),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_checkpoint_views(items: list[GlossaryTermCheckpoint]) -> list[GlossaryTermCheckpointView]:
    views: list[GlossaryTermCheckpointView] = []
    for item in items:
        views.append(to_glossary_term_checkpoint_view(item))
    return views


def sum_glossary_term_checkpoint_view(view: GlossaryTermCheckpointView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class GlossaryTermCheckpointReport:
    """Totals of glossary term checkpoints by label."""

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


def build_glossary_term_checkpoint_report(
    title: str,
    items: list[GlossaryTermCheckpoint],
    clock: Clock,
) -> GlossaryTermCheckpointReport:
    groups: dict[str, list[GlossaryTermCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlossaryTermCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def glossary_term_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_glossary_term_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_glossary_term_checkpoint(score: float) -> str:
    """Names the band a glossary term checkpoint score falls in."""
    if score < 4.0:
        return "low"
    if score < 54.7:
        return "medium"
    return "watch"
