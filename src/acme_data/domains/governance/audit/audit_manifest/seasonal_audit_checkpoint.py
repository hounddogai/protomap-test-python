"""Seasonal audit checkpoints: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalAuditCheckpointStatus(StrEnum):
    """Where a seasonal audit checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalAuditCheckpoint:
    """A seasonal audit checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    model_id: str
    column: str
    retries: int
    revision: int
    segment: str
    status: SeasonalAuditCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAuditCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAuditCheckpointStatus) -> bool:
        match self.status:
            case SeasonalAuditCheckpointStatus.NEW:
                return next_ == SeasonalAuditCheckpointStatus.RUNNING or next_ == SeasonalAuditCheckpointStatus.DONE
            case SeasonalAuditCheckpointStatus.QUEUED:
                return next_ == SeasonalAuditCheckpointStatus.DONE
            case SeasonalAuditCheckpointStatus.RUNNING:
                return next_ == SeasonalAuditCheckpointStatus.DONE or next_ == SeasonalAuditCheckpointStatus.FAILED
            case SeasonalAuditCheckpointStatus.DONE:
                match next_:
                    case SeasonalAuditCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalAuditCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal audit checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(float(self.retries) + float(self.revision), 2)

    def copy(self) -> SeasonalAuditCheckpoint:
        return SeasonalAuditCheckpoint(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            column=self.column,
            retries=self.retries,
            revision=self.revision,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_audit_checkpoint(code: str, label: str) -> SeasonalAuditCheckpoint:
    """Starts a seasonal audit checkpoint in status new."""
    return SeasonalAuditCheckpoint(
        code=code,
        label=label,
        model_id="",
        column="",
        retries=0,
        revision=0,
        segment="",
        status=SeasonalAuditCheckpointStatus.NEW,
    )


class SeasonalAuditCheckpointRule(Protocol):
    """A rule a seasonal audit checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAuditCheckpoint) -> list[str]: ...


@dataclass
class SeasonalAuditCheckpointAllowedColumnRule:
    allowed: list[str]

    def check(self, item: SeasonalAuditCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is not allowed"]
        return []


@dataclass
class SeasonalAuditCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditCheckpointRequiredColumnRule:
    message: str

    def check(self, item: SeasonalAuditCheckpoint) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAuditCheckpointRequiredModelIdRule:
    message: str

    def check(self, item: SeasonalAuditCheckpoint) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAuditCheckpointValidator:
    """Runs every rule of a seasonal audit checkpoint."""

    rules: list[SeasonalAuditCheckpointRule]

    def validate(self, item: SeasonalAuditCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAuditCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAuditCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_audit_checkpoint_validator() -> SeasonalAuditCheckpointValidator:
    return SeasonalAuditCheckpointValidator(
        rules=[SeasonalAuditCheckpointAllowedColumnRule(allowed=["primary"]), SeasonalAuditCheckpointLabelLengthRule(max_length=80), SeasonalAuditCheckpointCodeLengthRule(max_length=1000), SeasonalAuditCheckpointRequiredColumnRule(message="seasonal audit checkpoint needs a value"), SeasonalAuditCheckpointRequiredModelIdRule(message="seasonal audit checkpoint needs this field")],
    )


class SeasonalAuditCheckpointStore(Protocol):
    """Keeps seasonal audit checkpoints by code."""

    def find(self, code: str) -> SeasonalAuditCheckpoint | None: ...

    def save(self, item: SeasonalAuditCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalAuditCheckpoint]: ...


@dataclass
class MemorySeasonalAuditCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalAuditCheckpoint]
    order: list[str]

    def find(self, code: str) -> SeasonalAuditCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalAuditCheckpoint) -> None:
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

    def list(self) -> list[SeasonalAuditCheckpoint]:
        out: list[SeasonalAuditCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_audit_checkpoint_store() -> SeasonalAuditCheckpointStore:
    return MemorySeasonalAuditCheckpointStore(items={}, order=[])


@dataclass
class CachedSeasonalAuditCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalAuditCheckpointStore
    entries: dict[str, SeasonalAuditCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalAuditCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalAuditCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalAuditCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalAuditCheckpoint]:
        return self.inner.list()


def new_cached_seasonal_audit_checkpoint_store(
    inner: MemorySeasonalAuditCheckpointStore,
    ttl: int,
    clock: Clock,
) -> SeasonalAuditCheckpointStore:
    return CachedSeasonalAuditCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalAuditCheckpointQuery:
    """Selects seasonal audit checkpoints. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalAuditCheckpoint) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalAuditCheckpoint]) -> list[SeasonalAuditCheckpoint]:
        matched: list[SeasonalAuditCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_audit_checkpoints(
    store: SeasonalAuditCheckpointStore,
    query: SeasonalAuditCheckpointQuery,
) -> list[SeasonalAuditCheckpoint]:
    return query.apply(store.list())


@dataclass
class SeasonalAuditCheckpointReport:
    """Totals of seasonal audit checkpoints by segment."""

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


def build_seasonal_audit_checkpoint_report(
    title: str,
    items: list[SeasonalAuditCheckpoint],
    clock: Clock,
) -> SeasonalAuditCheckpointReport:
    groups: dict[str, list[SeasonalAuditCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalAuditCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return SeasonalAuditCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_audit_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def seasonal_audit_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26817.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26817.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_audit_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
