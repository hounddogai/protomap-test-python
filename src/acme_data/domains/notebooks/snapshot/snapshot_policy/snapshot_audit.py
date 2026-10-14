"""Snapshot audits: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotAuditStatus(StrEnum):
    """Where a snapshot audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SnapshotAudit:
    """One snapshot audit, with what the planners need to act on it."""

    code: str
    name: str
    null_ratio: float
    notes: str
    accuracy: float
    ratio: float
    weight: float
    margin: float
    quantity: int
    channel: str
    status: SnapshotAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SnapshotAuditStatus) -> bool:
        match self.status:
            case SnapshotAuditStatus.NEW:
                return next_ == SnapshotAuditStatus.QUEUED or next_ == SnapshotAuditStatus.RUNNING
            case SnapshotAuditStatus.QUEUED:
                return next_ == SnapshotAuditStatus.RUNNING or next_ == SnapshotAuditStatus.FAILED
            case SnapshotAuditStatus.RUNNING:
                return next_ == SnapshotAuditStatus.DONE or next_ == SnapshotAuditStatus.FAILED
            case SnapshotAuditStatus.DONE:
                return next_ == SnapshotAuditStatus.FAILED
        return False

    def move_to(self, next_: SnapshotAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(float(self.quantity) * self.null_ratio, 2)

    def copy(self) -> SnapshotAudit:
        return SnapshotAudit(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            notes=self.notes,
            accuracy=self.accuracy,
            ratio=self.ratio,
            weight=self.weight,
            margin=self.margin,
            quantity=self.quantity,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_snapshot_audit(code: str, name: str) -> SnapshotAudit:
    """Starts a snapshot audit in status new."""
    return SnapshotAudit(
        code=code,
        name=name,
        null_ratio=0.0,
        notes="",
        accuracy=0.0,
        ratio=0.0,
        weight=0.0,
        margin=0.0,
        quantity=0,
        channel="",
        status=SnapshotAuditStatus.NEW,
    )


class SnapshotAuditRule(Protocol):
    """A rule a snapshot audit must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotAudit) -> list[str]: ...


@dataclass
class SnapshotAuditAllowedChannelRule:
    allowed: list[str]

    def check(self, item: SnapshotAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is expired"]
        return []


@dataclass
class SnapshotAuditWeightRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotAudit) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class SnapshotAuditNameLengthRule:
    max_length: int

    def check(self, item: SnapshotAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotAuditNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotAudit) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotAuditRequiredNotesRule:
    message: str

    def check(self, item: SnapshotAudit) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotAuditAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotAudit) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class SnapshotAuditValidator:
    """Runs every rule of a snapshot audit."""

    rules: list[SnapshotAuditRule]

    def validate(self, item: SnapshotAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_audit_validator() -> SnapshotAuditValidator:
    return SnapshotAuditValidator(
        rules=[SnapshotAuditAllowedChannelRule(allowed=[]), SnapshotAuditWeightRangeRule(min=4.6, max=4724.7), SnapshotAuditNameLengthRule(max_length=32), SnapshotAuditNullRatioRangeRule(min=3.7, max=1047.3), SnapshotAuditRequiredNotesRule(message="snapshot audit needs this field"), SnapshotAuditAccuracyRangeRule(min=7.0, max=1791.5)],
    )


class SnapshotAuditStore(Protocol):
    """Keeps snapshot audits by code."""

    def find(self, code: str) -> SnapshotAudit | None: ...

    def save(self, item: SnapshotAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotAudit]: ...


@dataclass
class MemorySnapshotAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotAudit]
    order: list[str]

    def find(self, code: str) -> SnapshotAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotAudit) -> None:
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

    def list(self) -> list[SnapshotAudit]:
        out: list[SnapshotAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_audit_store() -> SnapshotAuditStore:
    return MemorySnapshotAuditStore(items={}, order=[])


@dataclass
class CachedSnapshotAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotAuditStore
    entries: dict[str, SnapshotAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotAudit]:
        return self.inner.list()


def new_cached_snapshot_audit_store(inner: MemorySnapshotAuditStore, ttl: int, clock: Clock) -> SnapshotAuditStore:
    return CachedSnapshotAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotAuditQuery:
    """Selects snapshot audits. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotAudit]) -> list[SnapshotAudit]:
        matched: list[SnapshotAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_audits(store: SnapshotAuditStore, query: SnapshotAuditQuery) -> list[SnapshotAudit]:
    return query.apply(store.list())


@dataclass
class SnapshotAuditReport:
    """Totals of snapshot audits by channel."""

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


def build_snapshot_audit_report(title: str, items: list[SnapshotAudit], clock: Clock) -> SnapshotAuditReport:
    groups: dict[str, list[SnapshotAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return SnapshotAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotAuditDesk:
    """Moves snapshot audits through their life cycle and keeps a journal of what it did."""

    store: SnapshotAuditStore
    validator: SnapshotAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotAuditStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotAuditStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_snapshot_audit_desk(store: SnapshotAuditStore, clock: Clock) -> SnapshotAuditDesk:
    return SnapshotAuditDesk(store=store, validator=default_snapshot_audit_validator(), clock=clock, journal=[])


def classify_snapshot_audit(score: float) -> str:
    """Names the band a snapshot audit score falls in."""
    if score < 20.4:
        return "medium"
    if score < 51.8:
        return "minimal"
    if score < 94.4:
        return "watch"
    return "low"


def probe_snapshot_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
