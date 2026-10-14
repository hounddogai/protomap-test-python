"""Cell run checkpoints: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunCheckpointStatus(StrEnum):
    """Where a cell run checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CellRunCheckpoint:
    """One cell run checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    grace_days: int
    channel: str
    name: str
    country: str
    status: CellRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CellRunCheckpointStatus) -> bool:
        match self.status:
            case CellRunCheckpointStatus.PROPOSED:
                match next_:
                    case CellRunCheckpointStatus.REJECTED:
                        return True
                return False
            case CellRunCheckpointStatus.APPROVED:
                return next_ == CellRunCheckpointStatus.WITHDRAWN
            case CellRunCheckpointStatus.REJECTED:
                match next_:
                    case CellRunCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cell run checkpoint'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> CellRunCheckpoint:
        return CellRunCheckpoint(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            grace_days=self.grace_days,
            channel=self.channel,
            name=self.name,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_checkpoint(code: str, title: str) -> CellRunCheckpoint:
    """Starts a cell run checkpoint in status proposed."""
    return CellRunCheckpoint(
        code=code,
        title=title,
        model_id="",
        grace_days=0,
        channel="",
        name="",
        country="",
        status=CellRunCheckpointStatus.PROPOSED,
    )


class CellRunCheckpointRule(Protocol):
    """A rule a cell run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CellRunCheckpoint) -> list[str]: ...


@dataclass
class CellRunCheckpointModelIdLengthRule:
    max_length: int

    def check(self, item: CellRunCheckpoint) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunCheckpointRequiredCodeRule:
    message: str

    def check(self, item: CellRunCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunCheckpointGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CellRunCheckpoint) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: CellRunCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunCheckpointChannelLengthRule:
    max_length: int

    def check(self, item: CellRunCheckpoint) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunCheckpointRequiredChannelRule:
    message: str

    def check(self, item: CellRunCheckpoint) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunCheckpointValidator:
    """Runs every rule of a cell run checkpoint."""

    rules: list[CellRunCheckpointRule]

    def validate(self, item: CellRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_checkpoint_validator() -> CellRunCheckpointValidator:
    return CellRunCheckpointValidator(
        rules=[CellRunCheckpointModelIdLengthRule(max_length=16), CellRunCheckpointRequiredCodeRule(message="cell run checkpoint needs an entry"), CellRunCheckpointGraceDaysRangeRule(min=120, max=255), CellRunCheckpointCodePrefixRule(prefix="ACM"), CellRunCheckpointChannelLengthRule(max_length=32), CellRunCheckpointRequiredChannelRule(message="cell run checkpoint needs this field")],
    )


class CellRunCheckpointStore(Protocol):
    """Keeps cell run checkpoints by code."""

    def find(self, code: str) -> CellRunCheckpoint | None: ...

    def save(self, item: CellRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunCheckpoint]: ...


@dataclass
class MemoryCellRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> CellRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunCheckpoint) -> None:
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

    def list(self) -> list[CellRunCheckpoint]:
        out: list[CellRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_checkpoint_store() -> CellRunCheckpointStore:
    return MemoryCellRunCheckpointStore(items={}, order=[])


@dataclass
class CachedCellRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunCheckpointStore
    entries: dict[str, CellRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunCheckpoint]:
        return self.inner.list()


def new_cached_cell_run_checkpoint_store(
    inner: MemoryCellRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CellRunCheckpointStore:
    return CachedCellRunCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunCheckpointQuery:
    """Selects cell run checkpoints. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunCheckpoint) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunCheckpoint]) -> list[CellRunCheckpoint]:
        matched: list[CellRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_checkpoints(
    store: CellRunCheckpointStore,
    query: CellRunCheckpointQuery,
) -> list[CellRunCheckpoint]:
    return query.apply(store.list())


@dataclass
class CellRunCheckpointReport:
    """Totals of cell run checkpoints by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_cell_run_checkpoint_report(
    title: str,
    items: list[CellRunCheckpoint],
    clock: Clock,
) -> CellRunCheckpointReport:
    groups: dict[str, list[CellRunCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CellRunCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunCheckpointCoordinator:
    """Moves cell run checkpoints through their life cycle and keeps a journal of what it did."""

    store: CellRunCheckpointStore
    validator: CellRunCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_cell_run_checkpoint_coordinator(
    store: CellRunCheckpointStore,
    clock: Clock,
) -> CellRunCheckpointCoordinator:
    return CellRunCheckpointCoordinator(
        store=store,
        validator=default_cell_run_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def cell_run_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def cell_run_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_cell_run_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def cell_run_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
